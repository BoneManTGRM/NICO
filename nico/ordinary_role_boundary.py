"""Preprovisioned Ordinary only. Read-only admission on each new direct connection.

A pin constrains use of previously authenticated records. Catalog state alone
cannot attest provider isolation, restore history, outstanding work or closure.
"""
from datetime import timezone
from hashlib import sha256
import json
import os
import re

from nico.storage_schema_contract_v1 import storage_schema_contract

_SCOPE = "05d41bf69342b2494ce15298fad483acdbf6b8bca9114091a6ca9120e137cd2b"
_ROLES = {"RUNTIME_ROLE": "nico_runtime_1953", "MIGRATION_ROLE": "nico_migrate_1953",
          "FUNCTION_OWNER": "nico_lock_1953", "DRAIN_ROLE": "nico_drain_1953"}
# Sorted [grantee, table, column (empty for whole relation), privilege].
# Derived from the reviewed stage, core and function-owner grant statements.
_GRANTS = "5278701fde4c4ffa97fbcf16cd6f0405f6ad013f1d5b3d4ee5812bca2de68142"


def _require(value):
    if value is not True:
        raise ValueError("role boundary")


def _digest(name):
    value = os.environ[name]
    _require(bool(re.fullmatch("[0-9a-f]{64}", value)) and value != "0" * 64)
    return value


def _hash(data):
    return sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


# No role switching. Reject both incoming and outgoing memberships (including
# SET-only edges), ownership outside the core and PUBLIC/default escalation.
_BOUND = """
WITH principals AS (
 SELECT * FROM pg_catalog.pg_roles WHERE rolname=ANY(%(roles)s)
), objects AS (
 SELECT c.*, n.nspname FROM pg_catalog.pg_class c
 JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname !~ '^pg_' AND n.nspname<>'information_schema'
 AND c.relkind IN ('r','p','v','m','f','S')
)
SELECT current_database(), current_schema(), session_user, current_user,
 pg_catalog.pg_postmaster_start_time(), r.rolname, r.oid,
 (current_user=session_user AND current_user='nico_runtime_1953'
 AND current_schema()=%(ns)s AND current_schemas(false)=ARRAY[n.nspname]
 AND current_setting('server_version_num')::int/10000=18
 AND NOT pg_is_in_recovery()
 AND encode(sha256(convert_to('nico-scope-v1/'||d.oid::text||'/'||n.oid::text,'UTF8')),'hex')=%(scope)s
 AND r.rolcanlogin=(r.rolname IN ('nico_runtime_1953','nico_drain_1953'))
 AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication
          OR r.rolbypassrls OR r.rolinherit)
 AND (r.rolvaliduntil IS NULL OR r.rolvaliduntil>clock_timestamp())
 AND (r.rolname<>'nico_drain_1953' OR 'default_transaction_read_only=on'=ANY(r.rolconfig))
 AND NOT EXISTS (SELECT FROM pg_auth_members m WHERE m.member=r.oid OR m.roleid=r.oid)
 AND r.oid<>d.datdba AND NOT has_database_privilege(r.oid,d.oid,'TEMP,CREATE')
 AND (r.rolname='nico_lock_1953' OR has_database_privilege(r.oid,d.oid,'CONNECT'))
 AND NOT has_database_privilege(r.oid,d.oid,'CONNECT WITH GRANT OPTION')
 AND has_schema_privilege(r.oid,n.oid,'USAGE')
 AND NOT EXISTS (SELECT FROM pg_namespace s WHERE s.nspowner=r.oid
     OR has_schema_privilege(r.oid,s.oid,'CREATE,USAGE WITH GRANT OPTION'))
 AND NOT EXISTS (SELECT FROM objects o WHERE o.relowner=r.oid AND NOT
     (r.rolname='nico_migrate_1953' AND o.relnamespace=n.oid AND o.relkind='r'
      AND o.relname IN ('nico_requester_activity','approved_delivery_rate_limits')))
 AND (SELECT count(*)=2 FROM objects o WHERE o.relnamespace=n.oid AND o.relkind='r'
      AND o.relowner='nico_migrate_1953'::regrole
      AND o.relname IN ('nico_requester_activity','approved_delivery_rate_limits'))
 AND NOT EXISTS (SELECT FROM pg_proc p JOIN pg_namespace s ON s.oid=p.pronamespace
     WHERE s.nspname !~ '^pg_' AND s.nspname<>'information_schema'
      AND (p.proowner=r.oid OR has_function_privilege(r.oid,p.oid,'EXECUTE'))
      AND p.oid<>%(fn)s::regprocedure)
 AND EXISTS (SELECT FROM pg_proc p WHERE p.oid=%(fn)s::regprocedure
     AND p.proowner='nico_lock_1953'::regrole AND p.prosecdef AND p.prokind='f'
     AND p.prolang=(SELECT oid FROM pg_language WHERE lanname='plpgsql')
     AND p.provolatile='v' AND p.provariadic=0 AND NOT p.proretset AND NOT p.proleakproof
     AND p.prorettype='bool'::regtype AND p.proconfig=ARRAY['search_path=pg_catalog, pg_temp']
     AND encode(sha256(convert_to(p.prosrc,'UTF8')),'hex')=%(body)s
     AND has_function_privilege('nico_runtime_1953',p.oid,'EXECUTE')
     AND NOT EXISTS (SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
         WHERE a.grantee<>p.proowner AND (a.grantee<>'nico_runtime_1953'::regrole OR a.is_grantable))))
FROM principals r, pg_database d, pg_namespace n
WHERE d.datname=current_database() AND n.nspname=%(ns)s
"""

_ACLS = """
WITH relations AS (
 SELECT c.oid,c.relowner,c.relname,c.relacl,n.nspname
 FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
 WHERE n.nspname !~ '^pg_' AND n.nspname<>'information_schema'
 AND c.relkind IN ('r','p','v','m','f','S')
), rights AS (
 SELECT o.*, ''::text AS col, a.* FROM relations o CROSS JOIN LATERAL aclexplode(o.relacl) a
 UNION ALL
 SELECT o.*, x.attname::text, a.* FROM relations o JOIN pg_attribute x ON x.attrelid=o.oid
 CROSS JOIN LATERAL aclexplode(x.attacl) a WHERE x.attnum>0 AND NOT x.attisdropped
)
SELECT r.rolname,a.relname,a.col,a.privilege_type,a.nspname,a.is_grantable
 FROM rights a LEFT JOIN pg_roles r ON r.oid=a.grantee
 WHERE a.grantee<>a.relowner AND (a.grantee=0 OR r.rolname=ANY(%s))
"""


def _verify(conn, schema):
    from psycopg.rows import tuple_row
    _require(conn.autocommit is False and conn.info.transaction_status.name == "IDLE")
    with conn.cursor(row_factory=tuple_row) as cur:
        cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
        cur.execute(_BOUND, {"roles": list(_ROLES.values()), "ns": schema, "scope": _SCOPE,
                             "fn": f'"{schema}".nico_lock_requester_activity(pg_catalog.uuid)',
                             "body": _digest("NICO_ACTIVITY_LOCK_FN_SHA256")})
        rows = cur.fetchall()
        _require(len(rows) == 4 and {row[5] for row in rows} == set(_ROLES.values()))
        for database, ns, login, role, boot, name, oid, valid in rows:
            _require(valid)
            key = next(k for k, v in _ROLES.items() if v == name)
            _require(sha256(f"nico-role-v1/{oid}".encode()).hexdigest() == _digest("NICO_DB_"+key+"_SHA256"))
        binding = {"scope_sha256": _digest("NICO_LIFECYCLE_SCOPE_SHA256"),
                   "postgres_started_at": boot.astimezone(timezone.utc).isoformat()}
        for key, value in (("database", database), ("schema", ns), ("runtime", role), ("login", login)):
            binding[key] = sha256(value.encode()).hexdigest()
        _require(_hash(binding) == _digest("NICO_LIFECYCLE_DATABASE_SHA256"))
        cur.execute(_ACLS, (list(_ROLES.values()),))
        grants = []
        for grantee, relation, column, privilege, namespace, delegable in cur:
            _require(namespace == schema and grantee is not None and delegable is False)
            grants.append([grantee, relation, column, privilege])
        _require(_hash(sorted(grants)) == _GRANTS)
        contract = storage_schema_contract()
        cur.execute(f'SELECT contract_sha256 FROM "{schema}".nico_schema_migrations WHERE version=%s',
                    (contract["version"],))
        _require(cur.fetchall() == [(contract["contract_sha256"],)])
    # Leave no snapshot or read-only transaction around the caller's lock,
    # lease CAS, worker publication or explicit isolation-level statement.
    conn.rollback()
    _require(conn.info.transaction_status.name == "IDLE")


def checked_connect(driver, url, kwargs):
    from psycopg.conninfo import conninfo_to_dict
    conn = None
    try:
        schema = os.environ["NICO_DB_SCHEMA"]
        _require(bool(re.fullmatch("[a-z_][a-z0-9_]{0,62}", schema)) and not schema.startswith("pg_"))
        _require(all(os.getenv("NICO_DB_"+k) == v for k, v in _ROLES.items()))
        _require(os.environ["NICO_DB_SCOPE_SHA256"] == _SCOPE)
        # The comprehensive resolver canonicalizes the scheme; storage retains it.
        configured = os.environ["DATABASE_URL"].strip()
        _require(configured.startswith(("postgres://", "postgresql://")))
        _require(url in (configured, re.sub("^postgres://", "postgresql://", configured)))
        params = conninfo_to_dict(url)
        _require(params.get("user") == _ROLES["RUNTIME_ROLE"] and bool(params.get("dbname"))
                 and bool(params.get("host")) and "," not in params["host"]
                 and not {"service", "options", "hostaddr"} & params.keys())
        _require(not any(os.getenv(k) for k in (
            "PGSERVICE", "PGOPTIONS", "PGHOSTADDR", "PGUSER", "PGPASSWORD", "PGPASSFILE",
            "DATABASE_PRIVATE_URL", "DATABASE_PUBLIC_URL", "POSTGRES_URL", "POSTGRES_PRIVATE_URL",
            "RAILWAY_DATABASE_URL", "RAILWAY_POSTGRES_URL", "POSTGRES_PASSWORD")))
        kwargs["options"] = (kwargs.get("options", "") + f" -c search_path={schema},pg_temp").strip()
        conn = driver.connect(url, **kwargs)
        _verify(conn, schema)
        return conn
    except Exception:
        if conn is not None:
            conn.close()
        raise RuntimeError("ordinary_database_admission_denied") from None
