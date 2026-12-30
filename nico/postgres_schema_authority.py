"""Opt-in, fail-closed runtime boundary for independently provisioned Postgres.

The runtime checks an externally pinned current database/schema identity and
required relations. It cannot establish migration provenance, grant completeness,
or release eligibility. DDL and migration-ledger writes belong to the operator.
"""
from __future__ import annotations

import os
import re
from collections.abc import Mapping


def preprovisioned_postgres() -> bool:
    mode = os.getenv("NICO_POSTGRES_SCHEMA_MODE", "legacy")
    if mode not in {"legacy", "preprovisioned"}:
        raise RuntimeError("postgres_schema_authority_mode_invalid")
    if mode == "legacy" and "NICO_DB_FUNCTION_OWNER" in os.environ:
        raise RuntimeError("postgres_role_mode_incomplete")
    return mode == "preprovisioned"


def runtime_connect(driver, url, **kwargs):
    if not preprovisioned_postgres():
        return driver.connect(url, **kwargs)
    from nico.ordinary_role_boundary import checked_connect
    return checked_connect(driver, url, kwargs)


def _value(row, key: str, position: int = 0):
    if row is None:
        return None
    return row.get(key) if isinstance(row, Mapping) else row[position]


def _identifier(value: str) -> bool:
    return bool(re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", value))


def verify_runtime_schema(cursor, tables: dict[str, tuple[str, ...]],
                          indexes: tuple[tuple[str, str], ...] = ()) -> None:
    """Read only catalog shape and the effective login. No DDL, no fallback.

    Deliberately does not infer complete privileges from relation existence.
    Full schema, grant and generation evidence must be qualified externally.
    """
    role = os.getenv("NICO_DB_RUNTIME_ROLE", "")
    schema = os.getenv("NICO_DB_SCHEMA", "")
    scope = os.getenv("NICO_DB_SCOPE_SHA256", "")
    if not (_identifier(role) and _identifier(schema)
            and re.fullmatch(r"[0-9a-f]{64}", scope)):
        raise RuntimeError("postgres_runtime_binding_missing")
    if not tables or any(not _identifier(name) or not cols or any(
        not _identifier(col) for col in cols) for name, cols in tables.items()):
        raise RuntimeError("postgres_runtime_schema_contract_invalid")
    if any(not _identifier(name) or table not in tables for name, table in indexes):
        raise RuntimeError("postgres_runtime_index_contract_invalid")
    cursor.execute("""
        SELECT (
          current_user = session_user AND current_user = %s
          AND current_schema() = %s AND NOT pg_catalog.pg_is_in_recovery()
          AND pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
              'nico-scope-v1/' || d.oid::text || '/' || n.oid::text,
              'UTF8')), 'hex') = %s
          AND r.rolcanlogin AND NOT (r.rolsuper OR r.rolcreaterole OR
              r.rolcreatedb OR r.rolreplication OR r.rolbypassrls)
          AND r.oid <> d.datdba AND r.oid <> n.nspowner
          AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members m
                          WHERE m.member = r.oid OR m.roleid = r.oid)
          AND NOT pg_catalog.has_database_privilege(r.oid, d.oid, 'CREATE')
          AND pg_catalog.has_schema_privilege(r.oid, n.oid, 'USAGE')
          AND NOT pg_catalog.has_schema_privilege(r.oid, n.oid, 'CREATE')
        ) AS ok
        FROM pg_catalog.pg_roles r
        JOIN pg_catalog.pg_database d ON d.datname = current_database()
        JOIN pg_catalog.pg_namespace n ON n.nspname = current_schema()
        WHERE r.rolname = session_user
    """, (role, schema, scope))
    if _value(cursor.fetchone(), "ok") is not True:
        raise RuntimeError("postgres_runtime_role_or_scope_unverified")
    cursor.execute("""
       SELECT c.relname AS table_name, a.attname AS column_name
       FROM pg_catalog.pg_class c
       JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
       JOIN pg_catalog.pg_attribute a ON a.attrelid=c.oid
       WHERE n.nspname=%s AND c.relname=ANY(%s)
         AND c.relkind='r' AND c.relpersistence='p'
         AND pg_catalog.to_regclass(c.relname::text)=c.oid
         AND c.relowner<>((SELECT r.oid FROM pg_catalog.pg_roles r
                           WHERE r.rolname=session_user))
         AND a.attnum>0 AND NOT a.attisdropped
    """, (schema, list(tables)))
    observed: dict[str, set[str]] = {}
    for row in cursor.fetchall():
        observed.setdefault(_value(row, "table_name", 0), set()).add(
            _value(row, "column_name", 1))
    if any(not set(cols).issubset(observed.get(name, set()))
           for name, cols in tables.items()):
        raise RuntimeError("postgres_preprovisioned_tables_missing")
    if indexes:
        cursor.execute("""
          SELECT i.relname AS index_name, c.relname AS table_name
          FROM pg_catalog.pg_index x
          JOIN pg_catalog.pg_class i ON i.oid=x.indexrelid
          JOIN pg_catalog.pg_class c ON c.oid=x.indrelid
          JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
          WHERE n.nspname=%s AND c.relname=ANY(%s)
            AND i.relnamespace=n.oid AND x.indisvalid AND x.indisready
        """, (schema, list(tables)))
        available = {(_value(row, "index_name", 0),
                      _value(row, "table_name", 1)) for row in cursor.fetchall()}
        if not set(indexes).issubset(available):
            raise RuntimeError("postgres_preprovisioned_indexes_missing")


def lock_requester_attempt(connection, attempt: str) -> bool:
    """Acquire the same row-level key-share lock, without UPDATE for runtime.

    Only the owner-provisioned, independently pinned SECURITY DEFINER function
    is permitted. Its deployment is deliberately a separate migration decision.
    The lock stays held by this same transaction, as in the legacy query.
    Key-share protects the existence of the immutable, single-column attempt;
    it is not a fence for mutable worker state or any external effect.
    """
    role = os.getenv("NICO_DB_RUNTIME_ROLE", "")
    schema = os.getenv("NICO_DB_SCHEMA", "")
    owner = os.getenv("NICO_DB_FUNCTION_OWNER", "")
    if connection.autocommit or connection.info.transaction_status.name != "INTRANS":
        raise RuntimeError("postgres_activity_transaction_required")
    body_sha = os.getenv("NICO_ACTIVITY_LOCK_FN_SHA256", "")
    scope = os.getenv("NICO_DB_SCOPE_SHA256", "")
    if not (_identifier(role) and _identifier(schema) and role == "nico_runtime_1953"
            and owner == "nico_lock_1953" and re.fullmatch(r"[0-9a-f]{64}", body_sha)
            and re.fullmatch(r"[0-9a-f]{64}", scope)):
        raise RuntimeError("postgres_activity_lock_binding_missing")
    row = connection.execute("""
      SELECT EXISTS (
        SELECT 1 FROM pg_catalog.pg_proc p
        JOIN pg_catalog.pg_namespace n ON n.oid=p.pronamespace
        JOIN pg_catalog.pg_roles r ON r.oid=p.proowner
        JOIN pg_catalog.pg_roles u ON u.rolname=session_user
        JOIN pg_catalog.pg_database d ON d.datname=current_database()
        JOIN pg_catalog.pg_class c ON c.relnamespace=n.oid
          AND c.relname='nico_requester_activity'
        WHERE n.nspname=%s AND current_schema()=n.nspname
          AND current_user=session_user AND session_user=%s
          AND NOT pg_catalog.pg_is_in_recovery()
          AND pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(
             'nico-scope-v1/'||d.oid::text||'/'||n.oid::text,'UTF8')), 'hex')=%s
          AND u.rolcanlogin AND NOT (u.rolsuper OR u.rolcreaterole OR
                u.rolcreatedb OR u.rolreplication OR u.rolbypassrls)
          AND NOT EXISTS (SELECT 1 FROM pg_catalog.pg_auth_members m
                          WHERE m.member=u.oid OR m.roleid=u.oid)
          AND u.oid<>c.relowner
          AND NOT pg_catalog.has_column_privilege(u.oid,c.oid,'attempt','UPDATE')
          AND p.proname='nico_lock_requester_activity'
          AND p.pronargs=1 AND p.proargtypes[0]='pg_catalog.uuid'::regtype
          AND p.prorettype='pg_catalog.bool'::regtype
          AND p.prosecdef AND p.provolatile='v' AND NOT p.proretset
          AND p.proconfig=ARRAY['search_path=pg_catalog, pg_temp']::text[]
          AND r.rolname=%s AND r.oid<>c.relowner AND NOT r.rolcanlogin
          AND c.relowner='nico_migrate_1953'::pg_catalog.regrole
          AND p.prolang=(SELECT oid FROM pg_catalog.pg_language WHERE lanname='plpgsql')
          AND p.prokind='f' AND p.provariadic=0 AND NOT p.proleakproof
          AND NOT EXISTS (SELECT FROM pg_catalog.pg_auth_members m
                          WHERE m.member=r.oid OR m.roleid=r.oid)
          AND pg_catalog.has_column_privilege(r.oid,c.oid,'attempt','SELECT')
          AND pg_catalog.has_column_privilege(r.oid,c.oid,'attempt','UPDATE')
          AND NOT pg_catalog.has_table_privilege(r.oid,c.oid,'UPDATE,INSERT,DELETE,MAINTAIN')
          AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb
                   OR r.rolreplication OR r.rolbypassrls)
          AND pg_catalog.encode(pg_catalog.sha256(
              pg_catalog.convert_to(p.prosrc,'UTF8')), 'hex')=%s
          AND pg_catalog.has_function_privilege(current_user,p.oid,'EXECUTE')
          AND NOT EXISTS (
             SELECT 1 FROM pg_catalog.aclexplode(
               coalesce(p.proacl, pg_catalog.acldefault('f',p.proowner))
             ) a WHERE a.grantee<>p.proowner AND
                  (a.grantee<>(SELECT oid FROM pg_catalog.pg_roles WHERE rolname=current_user)
                   OR a.is_grantable)
          )
      ) AS ok
    """, (schema, role, scope, owner, body_sha)).fetchone()
    if _value(row, "ok") is not True:
        raise RuntimeError("postgres_activity_lock_unqualified")
    # Both schema and fixed identifier are restricted to plain SQL identifiers.
    # Double quoting preserves the exact configured schema.
    locked = connection.execute(
        f'SELECT "{schema}".nico_lock_requester_activity(%s::pg_catalog.uuid) AS locked',
        (attempt,),
    ).fetchone()
    return _value(locked, "locked") is True
