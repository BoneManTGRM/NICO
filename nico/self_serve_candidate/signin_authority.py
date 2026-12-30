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
_SCHEMA = "nico_signin_1953"
_ROLE = "nico_signin_client_1953"
_OWNER = "nico_signin_owner_1953"
_STATE = "nico_self_serve_oauth_pending"
_PREFILL = "nico_self_serve_requester_prefill"
# Name, pg_catalog type name, NOT NULL. First column is the entire primary key.
_COLUMNS = {
    _STATE: (("state_hash", "bytea", True), ("browser_hash", "bytea", True),
             ("redirect_uri", "text", True), ("expires_at", "float8", True),
             ("verifier", "text", True), ("intake_json", "text", False)),
    _PREFILL: (("session_hash", "bytea", True), ("actor_id", "int8", True),
               ("expires_at", "float8", True), ("intake_json", "text", True)),
}
_ACL = sorted(
    [[_ROLE, table, col, op] for table, columns in _COLUMNS.items()
     for col, _, _ in columns for op in ("SELECT", "INSERT")]
    + [[_ROLE, table, "", "DELETE"] for table in _COLUMNS]
    + [[_ROLE, _PREFILL, col, "UPDATE"] for col in ("session_hash", "intake_json")]
)


def _need(ok):
    if ok is not True:
        raise ValueError("sign_in_storage_denied")


# Never rely on a supplied search_path for metadata checks. No application rows.
_ROLES = """
SELECT session_user, current_user, d.datname, d.oid, n.oid, pg_postmaster_start_time(),
       r.rolname,r.oid,
       (NOT pg_is_in_recovery() AND current_setting('server_version_num')::int/10000=18
        AND r.rolcanlogin=(r.rolname=%(client)s::text)
        AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolinherit
                 OR r.rolreplication OR r.rolbypassrls)
        AND (r.rolvaliduntil IS NULL OR r.rolvaliduntil>clock_timestamp())
        AND NOT EXISTS (SELECT FROM pg_auth_members m WHERE m.member=r.oid OR m.roleid=r.oid)
        AND NOT EXISTS (SELECT FROM pg_database x WHERE x.datdba=r.oid)
        AND NOT has_database_privilege(r.oid,d.oid,'CREATE,TEMP,CONNECT WITH GRANT OPTION')
        AND (r.rolname<>%(client)s::text OR has_database_privilege(r.oid,d.oid,'CONNECT'))
        AND NOT EXISTS (SELECT FROM pg_shdepend z WHERE z.refclassid='pg_authid'::regclass
             AND z.refobjid=r.oid AND z.deptype='o' AND r.rolname=%(client)s::text)
        AND n.nspowner=%(owner)s::text::regrole AND has_schema_privilege(r.oid,n.oid,'USAGE')
        AND NOT EXISTS (SELECT FROM pg_namespace s WHERE
             (s.oid<>n.oid OR r.rolname=%(client)s::text) AND
             (s.nspowner=r.oid OR has_schema_privilege(r.oid,s.oid,'CREATE,USAGE WITH GRANT OPTION')))
        AND NOT EXISTS (SELECT FROM aclexplode(coalesce(n.nspacl,acldefault('n',n.nspowner))) a
             WHERE a.grantee<>n.nspowner AND (a.grantee<>%(client)s::text::regrole
                   OR a.privilege_type<>'USAGE' OR a.is_grantable))
        AND NOT EXISTS (SELECT FROM pg_class c WHERE c.relowner=r.oid
             AND c.relnamespace<>n.oid AND NOT EXISTS (
               SELECT FROM pg_class base JOIN pg_class toast ON toast.oid=base.reltoastrelid
               WHERE base.relnamespace=n.oid AND base.relowner=r.oid
                 AND (toast.oid=c.oid OR EXISTS (SELECT FROM pg_index ti
                      WHERE ti.indrelid=toast.oid AND ti.indexrelid=c.oid))))
        AND NOT EXISTS (SELECT FROM pg_proc p WHERE p.pronamespace=n.oid)
        AND NOT EXISTS (SELECT FROM pg_proc p JOIN pg_namespace s ON s.oid=p.pronamespace
             WHERE p.proowner=r.oid OR (s.nspname !~ '^pg_' AND s.nspname<>'information_schema'
             AND has_function_privilege(r.oid,p.oid,'EXECUTE')))
        AND NOT EXISTS (SELECT FROM pg_default_acl a CROSS JOIN LATERAL aclexplode(a.defaclacl) x
             WHERE x.grantee=r.oid OR a.defaclrole=r.oid)
        AND NOT EXISTS (SELECT FROM pg_largeobject_metadata l WHERE l.lomowner=r.oid
             OR EXISTS (SELECT FROM aclexplode(l.lomacl) x WHERE x.grantee IN (r.oid,0)))
        AND NOT EXISTS (SELECT FROM pg_foreign_server s WHERE s.srvowner=r.oid
             OR has_server_privilege(r.oid,s.oid,'USAGE')))
FROM pg_roles r, pg_database d, pg_namespace n
WHERE r.rolname IN (%(owner)s::text,%(client)s::text) AND d.datname=current_database()
AND n.nspname=%(schema)s
"""

_SHAPE = """
SELECT c.relname,c.oid,a.attname,t.typname,a.attnotnull,
 (c.relkind='r' AND c.relpersistence='p' AND c.relowner=%(owner)s::text::regrole
  AND NOT (c.relrowsecurity OR c.relforcerowsecurity OR c.relispartition OR
           c.relhassubclass OR c.relhastriggers OR c.relhasrules OR a.attisdropped
           OR a.atthasdef OR a.atthasmissing)
  AND a.attidentity='' AND a.attgenerated='' AND a.atttypmod=-1
  AND t.typnamespace='pg_catalog'::regnamespace
  AND NOT EXISTS (SELECT FROM pg_inherits i WHERE i.inhrelid=c.oid)
  AND (SELECT count(*)=1 AND bool_and(i.indisprimary AND i.indisvalid AND i.indisready
       AND i.indimmediate AND i.indnatts=1 AND i.indkey[0]=1 AND i.indpred IS NULL
       AND i.indexprs IS NULL) FROM pg_index i WHERE i.indrelid=c.oid)
  AND NOT EXISTS (SELECT FROM pg_constraint x WHERE x.conrelid=c.oid AND x.contype NOT IN ('p','n'))
  AND NOT EXISTS (SELECT FROM aclexplode(c.relacl) g WHERE g.grantee NOT IN
                  (c.relowner,%(client)s::text::regrole))
  AND NOT EXISTS (SELECT FROM aclexplode(a.attacl) g WHERE g.grantee NOT IN
                  (c.relowner,%(client)s::text::regrole)))
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0
LEFT JOIN pg_type t ON t.oid=a.atttypid
WHERE n.nspname=%(schema)s AND c.relkind<>'i'
ORDER BY c.relname COLLATE "C",a.attnum
"""

# Cross-check effective rights, including MAINTAIN and column UPDATE. ACL
# enumeration below additionally rejects relation-wide substitutions, grant
# options, PUBLIC and grants on other non-system objects.
_EFFECTIVE = """
SELECT c.relname,a.attname,op,
 has_column_privilege(%(client)s::text,c.oid,a.attnum,op),
 has_table_privilege(%(client)s::text,c.oid,'DELETE') AND NOT
 has_table_privilege(%(client)s::text,c.oid,'SELECT,INSERT,UPDATE,TRUNCATE,REFERENCES,TRIGGER,MAINTAIN')
FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0
CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE','REFERENCES']) AS ops(op)
WHERE n.nspname=%(schema)s AND c.relkind='r'
"""


def _catalog(conn, *, observer):
    from psycopg.rows import tuple_row
    _need(conn.autocommit is False and conn.info.transaction_status.name == "IDLE")
    if not observer:
        _need(conn.row_factory is tuple_row)
    params = {"client": _ROLE, "owner": _OWNER, "schema": _SCHEMA}
    with conn.cursor(row_factory=tuple_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY" if observer
                    else "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ WRITE")
        cur.execute("SET LOCAL search_path = pg_catalog")
        if not observer:
            cur.execute("SET LOCAL synchronous_commit = on")
        cur.execute("SET LOCAL statement_timeout = '3s'")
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
        _need(core_ns != ns_oid and lifecycle.fingerprint(
            f"nico-scope-v1/{db_oid}/{core_ns}") == core._SCOPE)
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
    _need(_OBSERVER_KEY is not None and _OBSERVER_KEY != origin._VERIFIER_KEY)
    _need(preprovisioned_postgres() and os.getenv(_MODE) == "isolated-v1")
    _need(type(admission) is origin.Admission and admission.current())
    _need(os.getenv("NICO_DB_SCOPE_SHA256") == core._SCOPE and
          all(os.getenv("NICO_DB_" + k) == v for k, v in core._ROLES.items()))
    runtime = lifecycle._runtime()
    _need(runtime is not None and origin._pin(runtime["database_binding_sha256"]))
    with (origin._DIRECTORY / "storage.json").open("rb") as file:
        raw = file.read(4097)
    with (origin._DIRECTORY / "storage.sig").open("rb") as file:
        signature = file.read(65)
    _need(0 < len(raw) <= 4096 and len(signature) == 64)
    Ed25519PublicKey.from_public_bytes(_OBSERVER_KEY).verify(
        signature, b"nico-requester-storage-v1\x00" + raw)
    doc = json.loads(raw, object_pairs_hook=origin._unique)
    issued, expires = doc["issued"], doc["expires"]
    _need(type(issued) is int and type(expires) is int
          and issued <= time.time() < expires <= min(issued + 3600, admission.expires))
    proofs = doc["proofs"]
    _need(type(proofs) is dict and set(proofs) == {"provider_generation", "independent_custody", "historical_exclusion",
                          "dedicated_schema", "effective_catalog", "core_readback", "expiry_scope"}
          and all(origin._pin(v) for v in proofs.values()) and len(set(proofs.values())) == len(proofs))
    _need(doc == {"schema": "nico.requester-storage.v1", "runtime": runtime,
                  "origin_sha256": admission.receipt_hash, "acl_sha256": core._hash(_ACL),
                  "core_grants_sha256": core._GRANTS, "issued": issued,
                  "expires": expires, "proofs": proofs})
    return sha256(raw).digest(), proofs["effective_catalog"]


class _Transaction:
    """One short store transaction. No connection reuse or authority after expiry."""
    autocommit = False

    def __init__(self, conn, current):
        self._conn = conn
        self._current = current

    def cursor(self):
        return self._conn.cursor()

    def commit(self):
        try:
            _need(self._current())
            self._conn.commit()
        except Exception:
            # The calling store rolls back and closes. Never replay a lost reply.
            raise RuntimeError("sign_in_commit_unconfirmed") from None

    def rollback(self):
        self._conn.rollback()

    def close(self):
        self._conn.close()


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
