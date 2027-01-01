"""Fresh generation only. No signing primitive, fallback issuer or credential opener.

The observer, issuer and witness are independent. A port is only a transport
for signed originals. A local hash, NOTICE or application assertion cannot
authorize a database write.
"""
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
import json
import os
import re
from secrets import token_hex
import time

from . import receiver_admission as a
from . import partition_root as root

# All six pins require separately reviewed enrollment. No env-selected authority.
_PORT = None
_READBACK = None
_ENDPOINT = None
_LOCK_BODY = None
_RUNTIME_CATALOG = None
_MODE = False
# Independently pinned G profile only. Never infer it from a schema or env.
_G_PROFILE = None
_G_CORE = "b9b6037d41657c3b259bcc265906bf4c70da238316c35dc45e5acead794c1a60"


def core_roles():
    from nico import ordinary_role_boundary as core
    if _G_PROFILE is None:
        return core._ROLES
    a._need(root._hex(_G_PROFILE) and _MODE is True and
            "NICO_DB_DRAIN_ROLE" not in os.environ)
    return {k:core._ROLES[k] for k in ("RUNTIME_ROLE","MIGRATION_ROLE","FUNCTION_OWNER")}

_first = ContextVar("g_first_intake", default=None)
_pair = ContextVar("g_pair", default=None)


def pair_hash(fields):
    return a._digest(root._canonical(fields))


_current = ContextVar("ordinary_receiver", default=None)


def enabled():
    if _G_PROFILE is not None:
        a._need(_MODE is True and root._hex(_G_PROFILE)
                and os.getenv("NICO_DB_SCHEMA")=="nico_g_"+root._GENERATION_SHA256[:56]
                and "NICO_DB_DRAIN_ROLE" not in os.environ)
    if _MODE is False:
        if os.getenv("NICO_DB_SCHEMA", "").startswith("nico_g_"):
            raise RuntimeError("generation_not_enrolled")
        return False
    from nico.postgres_schema_authority import preprovisioned_postgres
    a._enrolled()
    a._need(_MODE is True and preprovisioned_postgres() and _PORT is not None
            and all(callable(getattr(_PORT,n,None)) for n in
                    ("readback","proposal","consume_or_resolve","register_plan","action"))
            and type(_READBACK) is bytes and len(_READBACK) == 32
            and _READBACK not in (a._PLAN_AUTHORITY, a._WITNESS_KEY, root._ROOT_AUTHORITY)
            and all(root._hex(v) for v in (_ENDPOINT, _LOCK_BODY, _RUNTIME_CATALOG)))
    return True


def _observe(kind, **binding):
    # Fresh authenticated observer must read actual committed records + external
    # head. Never re-sign a runtime supplied digest or retry a lost reply.
    challenge = token_hex(32)
    req = dict(kind=kind, challenge=challenge, scope=a._scope(), **binding)
    raw, sig = _PORT.readback(root._canonical(req))
    doc = a._verify(_READBACK, b"nico.receiver.observed.v1", raw, sig)
    start, end = doc["issued"], doc["expires"]
    a._need(type(start) is type(end) is int and start <= time.time() < end <= start+30
            and root._canonical(dict(req, issued=start, expires=end, confirmed=True)) == raw)


def _session(key, handoff):
    return a._digest(b"nico.receiver.session.v1\0" + key + handoff.encode("ascii"))


def _context(key, record):
    from .github_requester_standing import Standing
    target, intake = record["target"], record["intake"]
    return dict(standing=Standing(**target["standing"]), commit=target["commit"],
                full_name=intake["full_name"], consent=intake["permission_attested"],
                terms_revision=intake["terms_shown"], automatic=intake.get("launch_id") is not None,
                locale=record["locale"], session_commitment=_session(key, record["handoff_id"]),
                challenge=a._digest(b"nico.rx.challenge.v1\0" + record["handoff_id"].encode("ascii")))


def propose(key, record, intent):
    # Independently precommitted issuer fixes admission per consent episode. Same
    # generation continuations must reuse it. Never send customer data.
    ctx = _context(key, record)
    raw, sig = _PORT.proposal(root._canonical(dict(scope=a._scope(), intent=intent,
        session=ctx["session_commitment"], challenge=ctx["challenge"], locale=ctx["locale"])))
    result = root.inspect_root(raw, sig, **ctx)
    a._need(json.loads(raw)["intent"] == intent)
    return result["candidate_run_id"]


@dataclass
class _Submission:
    run: str
    context: dict
    receipt: str | None = None


@contextmanager
def submitting(key, record):
    if not enabled():
        yield
        return
    a._need(_current.get() is None)
    if _G_PROFILE is not None:
        tx = _first.get()
        a._need(tx is not None and record["accepted"] is False and not tx.get("started")
                and time.time()<tx["expires"])
        tx["started"] = True
    pending = _Submission(record["run_id"], _context(key, record))
    tok = _current.set(pending)
    try:
        yield
        a._need(root._hex(pending.receipt))
    finally:
        _current.reset(tok)


def before_reservation(payload, request_hash):
    if not enabled():
        return
    pending = _current.get()
    a._need(pending is not None and pending.receipt is None and pending.run == payload["run_id"])
    ctx = pending.context
    # The authenticated issuer must independently refresh standing and the
    # normalized reservation. No raw payload or OAuth material on this port.
    request = dict(scope=a._scope(), run=pending.run, request_hash=request_hash,
                   challenge=ctx["challenge"], session=ctx["session_commitment"])
    tx = _first.get()
    if _G_PROFILE is not None:
        a._need(tx is not None and tx.get("started") is True and not tx.get("root")
                and time.time()<tx["expires"])
        request.update(intake_link=tx["link"])
    raw, sig, original, burn, proof = _PORT.consume_or_resolve(root._canonical(request))
    checked = root.inspect_root(raw, sig, **ctx)
    packet = json.loads(raw)
    a._need(checked["candidate_run_id"] == pending.run
            and a._reservation(packet, ctx["standing"], payload, automatic=ctx["automatic"]) == request_hash
            and root._hex(original))
    if _G_PROFILE is not None:
        a._need(original==checked["root_sha256"] and packet["predecessor"]=="first")
    if original == checked["root_sha256"]:
        # Validate the same independent burn as the registrar, without DB access.
        a._root_row(raw, sig, burn, proof, dict(ctx, normalized=payload))
    else:
        # Continuation requires a fresh authorization and a readback of the
        # ORIGINAL consumed root, admission, accepted reservation and deny index.
        a._need(burn is None and proof is None)
    _observe("registered" if original == checked["root_sha256"] else "continuation",
             root=original, episode=packet["episode"], predecessor=packet["predecessor"],
             admission=packet["admission"], authorization=checked["root_sha256"],
             request_hash=request_hash, run=pending.run, deny_index=a._DENY_INDEX,
             session=ctx["session_commitment"], challenge_hash=ctx["challenge"],
             **({"intake_link":tx["link"]} if _G_PROFILE is not None else {}))
    if _G_PROFILE is not None:
        a._need(time.time()<tx["expires"] and json.loads(burn)["counter"]==1)
        tx.update(root=original, tip=original, effects=[[original,a._digest(burn)]])
    pending.receipt = original


def _commit(conn, steps):
    from psycopg.rows import tuple_row
    with conn.cursor(row_factory=tuple_row) as cur:
        cur.execute("""SELECT pg_current_xact_id()::text,pg_backend_pid(),
           current_setting('transaction_isolation')='read committed'
           AND current_setting('synchronous_commit')='on' AND current_user=session_user
           AND pg_my_temp_schema()=0""")
        xid, pid, safe = cur.fetchone()
        a._need(safe is True and pid == conn.info.backend_pid and 1 <= len(steps) <= 32)
        local = _current.get()
        hint = None if local is None else local.receipt
        a._need(local is None or root._hex(hint))
        # Authority must have its own exact operation plan and authenticated
        # parent evidence. The untrusted proposal alone is never sufficient.
        req = dict(scope=a._scope(), xid=int(xid), backend=pid, steps=steps, root=hint)
        intake = _first.get()
        tx = _pair.get()
        if intake is not None:
            a._need(_G_PROFILE is not None and tx is None and hint is not None and
                    hint==intake["root"] and time.time()<intake["expires"] and
                    not intake.get("pending") and not intake.get("done"))
            intake["pending"]=True
            req.update(intake_link=intake["link"])
        if tx is not None:
            prepare = tx["operation"] == "prepare_pair"
            a._need(_G_PROFILE is not None and time.time()<tx["expires"]
                    and not tx.get("pending") and len(steps)==(3 if prepare else 1)
                    and len(tx["effects"])==(0 if prepare else 1))
            tx["pending"] = True
            req.update(pair_link=tx["link"], approval=None if prepare else tx["effects"][0])
        raw, sig, burn, proof = _PORT.register_plan(root._canonical(req))
        _, args, expires = a._ticket_row(raw, sig, burn, proof)
        p = json.loads(raw)
        a._need(p["steps"] == steps and p["backend"] == pid and p["xid"] == int(xid)
                and (hint is None or hint == p["root"]))
        bound = dict(plan=a._digest(raw), witness=args[-1], root=p["root"],
                     xid=int(xid), backend=pid, head=p["nonce"], previous=p["previous"])
        if tx is not None:
            a._need(p["replaces"]=="first" and time.time()<tx["expires"] and
                    (prepare or (p["root"],p["previous"])==(tx["root"],tx["previous"]))
                    and p["nonce"]==pair_hash(["nico.g.ticket.v1",tx["link"],p["root"],
                         p["previous"],p["xid"],pid,p["replaces"],steps,req["approval"]]))
            bound.update(pair_link=tx["link"])
        if intake is not None:
            a._need(json.loads(burn)["counter"]==len(intake["effects"])+1
                    and p["previous"]==intake["tip"] and p["replaces"]=="first"
                    and p["nonce"]==pair_hash(["nico.g.intake-ticket.v1",intake["link"],
                         hint,p["previous"],int(xid),pid,"first",steps])
                    and time.time()<intake["expires"])
            bound.update(intake_link=intake["link"])
        _observe("ticket", **bound)
        # New READ COMMITTED snapshot sees the separate, already committed
        # ticket. Fire only the row checks. Whole-batch check stays deferred.
        schema = "nico_g_" + root._GENERATION_SHA256[:56]
        cur.execute(f'SET CONSTRAINTS "{schema}".receiver_write IMMEDIATE')
        a._need(time.time() < expires and (tx is None or time.time()<tx["expires"])
                and (intake is None or time.time()<intake["expires"]))
    return bound


def _driver(psycopg):
    class ReceiverConnection(psycopg.Connection):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self._steps = []
            self.add_notice_handler(self._collect)

        def _collect(self, diag):
            if diag.sqlstate == "NR001" and len(self._steps) <= 32:
                self._steps.append(diag.message_primary)

        def rollback(self):
            if self.closed and self._steps:
                raise RuntimeError("receiver_outcome_unknown_quarantine_do_not_retry")
            super().rollback()
            self._steps.clear()

        def commit(self):
            if not self._steps:
                # A missing NOTICE can never authorize a row. PostgreSQL still
                # runs the deferred constraint and requires a full ticket.
                return super().commit()
            try:
                a._need(all(root._hex(s) for s in self._steps))
                bound = _commit(self, self._steps.copy())
                super().commit()
                a._need(self.info.transaction_status.name == "IDLE")
                _observe("committed", **bound)
                intake = _first.get()
                if intake is not None:
                    a._need(intake["pending"] and time.time()<intake["expires"]
                            and bound["previous"]==intake["tip"])
                    intake["effects"].append([bound["plan"],bound["witness"]])
                    intake.update(tip=bound["head"],pending=False)
                tx = _pair.get()
                if tx is not None:
                    a._need(tx["pending"] and time.time()<tx["expires"])
                    tx["effects"].append([bound["plan"],bound["witness"]])
                    tx["committed"] = True
                self._steps.clear()
            except Exception:
                self.close()
                raise RuntimeError("receiver_outcome_unknown_quarantine_do_not_retry") from None

    return ReceiverConnection


def _admit(conn, schema):
    from psycopg.rows import tuple_row
    from nico import ordinary_role_boundary as core
    from nico.storage_schema_contract_v1 import storage_schema_contract
    roleset=core_roles()
    fresh=_G_PROFILE is not None
    boot, db, ns, login = a._INSTANCE[:4]
    scope = a._digest(f"nico-scope-v1/{db}/{ns}".encode())
    a._need(os.environ["NICO_DB_SCOPE_SHA256"] == scope
            and os.environ["NICO_ACTIVITY_LOCK_FN_SHA256"] == _LOCK_BODY
            and all(os.environ["NICO_DB_"+k] == v for k, v in roleset.items()))
    # Same strict original predicate with the operator sealed and confined
    # to the original namespace. The receiver grants no callable functions.
    sql = core._BOUND.replace("IN ('nico_runtime_1953','nico_drain_1953')",
                              "IN ('nico_runtime_1953')").replace(
        "AND has_schema_privilege(r.oid,n.oid,'USAGE')",
        "AND has_schema_privilege(r.oid,n.oid,'USAGE')=(r.rolname<>'nico_drain_1953')")
    if fresh:
        marker="(r.rolname='nico_lock_1953' OR has_database_privilege(r.oid,d.oid,'CONNECT'))"
        a._need(sql.count(marker)==1 and schema=="nico_g_"+root._GENERATION_SHA256[:56]
                and conn.info.dbname==schema)
        a._need(_G_PROFILE==core._hash(["nico.g.active.v1",root._GENERATION_SHA256,
                 root._CATALOG_SHA256,list(a._INSTANCE),_G_CORE,
                 "5a9533f33366cbd1fe8f51ee8f20ec3bc7bd091b670f7c64e156d8758e013e72"]))
        sql=sql.replace(marker,"(has_database_privilege(r.oid,d.oid,'CONNECT')=(r.rolname='nico_runtime_1953'))")
    with conn.cursor(row_factory=tuple_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        if fresh:
            cur.execute("SELECT ssl AND NOT EXISTS(SELECT FROM pg_roles WHERE rolname='nico_drain_1953') FROM pg_stat_ssl WHERE pid=pg_backend_pid()")
            a._need(cur.fetchall()==[(True,)])
        cur.execute(sql, dict(roles=list(roleset.values()), ns=schema, scope=scope,
                              fn=f'"{schema}".nico_lock_requester_activity(pg_catalog.uuid)',
                              body=_LOCK_BODY))
        roles = cur.fetchall()
        a._need(len(roles) == len(roleset) and all(r[-1] for r in roles)
                and {r[5] for r in roles} == set(roleset.values()))
        cur.execute("""SELECT d.oid,n.oid,current_user::regrole::oid,
             (extract(epoch FROM pg_postmaster_start_time())*1000000)::bigint,
             pg_my_temp_schema()=0 AND current_setting('synchronous_commit')='on'
             AND NOT has_schema_privilege(current_user,'nico_rx','USAGE,CREATE')
             FROM pg_database d,pg_namespace n WHERE d.datname=current_database()
             AND n.nspname=current_schema()""")
        a._need(cur.fetchall() == [(db, ns, login, boot, True)])
        cur.execute("SELECT pg_backend_pid()")
        a._need(cur.fetchone()==(conn.info.backend_pid,))
        cur.execute(core._ACLS, (list(roleset.values()),))
        acl = cur.fetchall()
        grants = []
        for role, table, col, right, space, delegable in acl:
            a._need(role is not None and delegable is False and
                    (space == schema if role != "nico_drain_1953" else space != schema))
            grants.append([role, table, col, right])
        a._need(core._hash(sorted(grants)) == (_G_CORE if fresh else core._GRANTS))
        contract = storage_schema_contract()
        cur.execute("SELECT contract_sha256 FROM nico_schema_migrations WHERE version=%s",
                    (contract["version"],))
        a._need(cur.fetchall() == [(contract["contract_sha256"],)])
        cur.execute("""SELECT c.oid,c.relname::text,c.relowner,g.oid,g.tgname::text,
                     g.tgenabled::text,g.tgtype,g.tgdeferrable,g.tginitdeferred,
                     p.oid,p.proowner,encode(sha256(convert_to(p.prosrc,'UTF8')),'hex')
                     FROM pg_class c LEFT JOIN pg_trigger g ON g.tgrelid=c.oid
                     LEFT JOIN pg_proc p ON p.oid=g.tgfoid WHERE c.relnamespace=%s
                     AND c.relkind='r' ORDER BY c.oid,g.oid""", (ns,))
        topology = cur.fetchall()
        actual = core._hash([sorted((r[5], r[6]) for r in roles), sorted(acl), topology])
        a._need(actual == _RUNTIME_CATALOG)
        binding=dict(projection=actual, backend=conn.info.backend_pid)
        if fresh:
            binding.update(active_profile=_G_PROFILE,core=_G_CORE)
        _observe("live_catalog", **binding)
    conn.rollback()


def runtime_connect(driver, url, **kwargs):
    if not enabled():
        from nico.postgres_schema_authority import runtime_connect as standard
        return standard(driver, url, **kwargs)
    conn = None
    try:
        import psycopg
        from psycopg.conninfo import conninfo_to_dict
        schema = "nico_g_" + root._GENERATION_SHA256[:56]
        params = conninfo_to_dict(url)
        configured = os.environ["DATABASE_URL"].strip()
        a._need(driver is psycopg and os.environ["NICO_DB_SCHEMA"] == schema
                and configured.startswith(("postgres://", "postgresql://"))
                and url in (configured, re.sub("^postgres://", "postgresql://", configured))
                and params["user"] == "nico_runtime_1953"
                and set(params) <= {"user","password","dbname","host","port","sslmode"}
                and params["host"] and "," not in params["host"] and params["dbname"]
                and not any(k.startswith("PG") or k in (
                    "DATABASE_PRIVATE_URL","DATABASE_PUBLIC_URL","POSTGRES_URL",
                    "POSTGRES_PRIVATE_URL","RAILWAY_DATABASE_URL","RAILWAY_POSTGRES_URL",
                    "POSTGRES_PASSWORD") for k,v in os.environ.items() if v)
                and set(kwargs) <= {"options","row_factory","connect_timeout"}
                and re.fullmatch(r"-c statement_timeout=[0-9]+", kwargs["options"]) is not None)
        if _G_PROFILE is not None:
            a._need(params.get("sslmode")=="verify-full" and params["dbname"]==schema)
        kwargs["options"] += f" -c search_path={schema},pg_temp -c synchronous_commit=on -c client_min_messages=notice"
        conn = _driver(driver).connect(url, **kwargs)
        a._need(not conn.autocommit and not conn.pgconn.pipeline_status and
                a._digest(root._canonical([conn.info.host,conn.info.port,conn.info.dbname,
                                          conn.info.user])) == _ENDPOINT)
        _admit(conn, schema)
        return conn
    except Exception:
        if conn is not None:
            conn.close()
        raise RuntimeError("generation_connection_denied") from None
