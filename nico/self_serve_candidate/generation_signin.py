"""Uncommissioned requester sign-in boundary. No DDL, secret resolver or fallback.

Only the independently enrolled session opener may supply an already authenticated,
direct, fresh psycopg session. Neither the environment nor the caller supplies a
trust root. A catalog digest cannot establish custody or provider isolation.
"""
from datetime import timezone
from hashlib import sha256
import json
import os
import time

from nico import ordinary_role_boundary as core
from nico import requester_lifecycle as lifecycle
from nico.postgres_schema_authority import preprovisioned_postgres
from . import requester_origin as origin

# A separate enrollment decision is required. No service can enable this by flag.
_OBSERVER_KEY: bytes | None = None
_OPEN_SESSION = None
_MODE = "NICO_REQUESTER_STORAGE_MODE"
from .signin_authority import (
    _SCHEMA, _ROLE, _OWNER, _COLUMNS, _ACL, _ROLES, _SHAPE, _EFFECTIVE,
    _need, _Transaction,
)
from . import receiver_runtime as rx

_SIGNIN_INSTANCE = None  # schema, client, owner OIDs
_SIGNIN_ENDPOINT = None


def _binding():
    _need(rx.enabled() and type(_SIGNIN_INSTANCE) is tuple and len(_SIGNIN_INSTANCE)==3
          and all(type(i) is int and i>0 for i in _SIGNIN_INSTANCE)
          and rx.root._hex(_SIGNIN_ENDPOINT))
    boot, db, schema, runtime = rx.a._INSTANCE[:4]
    _need(os.environ["NICO_DB_SCHEMA"] == "nico_g_" + rx.root._GENERATION_SHA256[:56]
          and os.environ["NICO_DB_SCOPE_SHA256"] == lifecycle.fingerprint(f"nico-scope-v1/{db}/{schema}")
          and len(set([runtime,*rx.a._INSTANCE[4:],*_SIGNIN_INSTANCE[1:]]))==5)
    return dict(scope=rx.a._scope(), signin=list(_SIGNIN_INSTANCE), endpoint=_SIGNIN_ENDPOINT)


def _catalog(conn, *, observer):
    from psycopg.rows import tuple_row
    _need(conn.autocommit is False and conn.info.transaction_status.name == "IDLE")
    if not observer:
        import psycopg
        _need(type(conn) is psycopg.Connection and conn.row_factory is tuple_row
              and getattr(conn,"_pool",None) is None and not conn.pgconn.pipeline_status)
    params = {"client": _ROLE, "owner": _OWNER, "schema": _SCHEMA}
    with conn.cursor(row_factory=tuple_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY" if observer
                    else "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ WRITE")
        cur.execute("SET LOCAL search_path = pg_catalog")
        if not observer:
            cur.execute("SET LOCAL synchronous_commit = on")
        cur.execute("SET LOCAL statement_timeout = '3s'")
        cur.execute("SELECT pg_backend_pid()")
        _need(cur.fetchone()==(conn.info.backend_pid,))
        cur.execute(_ROLES, params)
        roles = cur.fetchall()
        _need(len(roles) == 2 and {r[6] for r in roles} == {_ROLE, _OWNER})
        login, effective, database, db_oid, ns_oid, boot = roles[0][:6]
        _need(login == effective and all(r[8] is True for r in roles))
        if observer:
            _need(login not in {_ROLE, _OWNER, *core._ROLES.values()})
        else:
            _need(login == _ROLE)
        cur.execute(_SHAPE, params)
        shape = cur.fetchall()
        _need([(table, col, typ, nn) for table, _, col, typ, nn, ok in shape] ==
              [(table, *column) for table in sorted(_COLUMNS) for column in _COLUMNS[table]])
        _need(all(row[-1] is True for row in shape))
        cur.execute(core._ACLS, ([_ROLE, _OWNER],))
        grants = []
        for who, table, column, op, ns, grantable in cur:
            _need(ns == _SCHEMA and who == _ROLE and grantable is False)
            grants.append([who, table, column, op])
        _need(sorted(grants) == _ACL)
        cur.execute(_EFFECTIVE, params)
        effective_rows = cur.fetchall()
        _need(len(effective_rows) == 40)
        for table, column, op, allowed, exact in effective_rows:
            _need(exact)
            _need(allowed is ([_ROLE, table, column, op] in _ACL))
        if not observer:
            cur.execute("SET LOCAL search_path = nico_signin_1953, pg_temp")
            cur.execute("""SELECT current_schema()=%s AND pg_my_temp_schema()=0
                AND to_regclass('nico_self_serve_oauth_pending')=
                    'nico_signin_1953.nico_self_serve_oauth_pending'::regclass
                AND to_regclass('nico_self_serve_requester_prefill')=
                    'nico_signin_1953.nico_self_serve_requester_prefill'::regclass""", (_SCHEMA,))
            _need(cur.fetchone() == (True,))
        cur.execute("SELECT oid FROM pg_catalog.pg_namespace WHERE nspname=%s",
                    (os.environ["NICO_DB_SCHEMA"],))
        ((core_ns,),) = cur.fetchall()
        enrolled = _binding()
        ids = {r[6]:r[7] for r in roles}
        _need(core_ns != ns_oid and [ns_oid,ids[_ROLE],ids[_OWNER]] == enrolled["signin"]
              and [db_oid,core_ns]==enrolled["scope"][4:6]
              and boot.tzinfo is not None)
        cur.execute("SELECT (extract(epoch FROM pg_postmaster_start_time())*1000000)::bigint")
        _need(cur.fetchone()==(enrolled["scope"][3],))
        if not observer:
            _need(not conn.pgconn.pipeline_status and rx.a._digest(rx.root._canonical(
                [conn.info.host,conn.info.port,conn.info.dbname,conn.info.user])) == _SIGNIN_ENDPOINT)
        runtime = lifecycle.fingerprint(core._ROLES["RUNTIME_ROLE"])
        binding = {"scope_sha256": core._digest("NICO_LIFECYCLE_SCOPE_SHA256"),
                   "postgres_started_at": boot.astimezone(timezone.utc).isoformat(),
                   "database": lifecycle.fingerprint(database),
                   "schema": lifecycle.fingerprint(os.environ["NICO_DB_SCHEMA"]),
                   "runtime": runtime, "login": runtime}
        _need(core._hash(binding) == core._digest("NICO_LIFECYCLE_DATABASE_SHA256"))
    return core._hash([database, db_oid, ns_oid, boot.astimezone(timezone.utc).isoformat(),
                       sorted((r[6], r[7]) for r in roles), shape, sorted(grants)])


def observe_catalog(conn):
    """For a separately authenticated, direct observer only. Always roll back."""
    try:
        _need(conn.info.transaction_status.name == "IDLE")
        try:
            return _catalog(conn, observer=True)
        finally:
            conn.rollback()
    except Exception:
        raise RuntimeError("sign_in_observation_unavailable") from None


def _receipt(admission):
    """Recheck a distinct independent storage readback. Environment is a veto only."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    _need(type(_OBSERVER_KEY) is bytes and len(_OBSERVER_KEY)==32
          and _OBSERVER_KEY not in (origin._VERIFIER_KEY,rx._READBACK,rx.root._ROOT_AUTHORITY,
                                    rx.a._PLAN_AUTHORITY,rx.a._WITNESS_KEY))
    _need(preprovisioned_postgres() and os.getenv(_MODE) == "isolated-v1")
    _need(type(admission) is origin.Admission and admission.current())
    _need(_binding()["scope"] == rx.a._scope() and
          all(os.getenv("NICO_DB_" + k) == v for k, v in rx.core_roles().items()))
    runtime = lifecycle._runtime()
    _need(runtime is not None and origin._pin(runtime["database_binding_sha256"]))
    with (origin._DIRECTORY / "generation-storage.json").open("rb") as file:
        raw = file.read(4097)
    with (origin._DIRECTORY / "generation-storage.sig").open("rb") as file:
        signature = file.read(65)
    _need(0 < len(raw) <= 4096 and len(signature) == 64)
    Ed25519PublicKey.from_public_bytes(_OBSERVER_KEY).verify(
        signature, b"nico-generation-storage-v1\x00" + raw)
    doc = json.loads(raw, object_pairs_hook=origin._unique)
    issued, expires = doc["issued"], doc["expires"]
    _need(type(issued) is int and type(expires) is int
          and issued <= time.time() < expires <= min(issued + 3600, admission.expires))
    proofs = doc["proofs"]
    _need(type(proofs) is dict and set(proofs) == {"provider_generation", "independent_custody", "historical_exclusion",
                          "dedicated_schema", "effective_catalog", "core_readback", "expiry_scope"}
          and all(origin._pin(v) for v in proofs.values()) and len(set(proofs.values())) == len(proofs))
    _need(doc == {"schema": "nico.generation-storage.v1", "generation": _binding(), "runtime": runtime,
                  "origin_sha256": admission.receipt_hash, "acl_sha256": core._hash(_ACL),
                  "core_grants_sha256": core._GRANTS, "issued": issued,
                  "expires": expires, "proofs": proofs})
    return sha256(raw).digest(), proofs["effective_catalog"]


def storage_factory(admission):
    """For a commissioned dedicated listener only. No alternative DSN or role switch."""
    opener = _OPEN_SESSION
    _need(callable(opener))
    pinned = _receipt(admission)

    def current():
        return _receipt(admission) == pinned and _OPEN_SESSION is opener

    def connect():
        conn = None
        try:
            _need(current())
            conn = opener()
            _need(_catalog(conn, observer=False) == pinned[1])
            _need(current())
            # Keep SET LOCAL and the validated snapshot for this one transaction.
            return _Transaction(conn, current)
        except Exception:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass
            raise RuntimeError("sign_in_storage_denied") from None

    return connect
