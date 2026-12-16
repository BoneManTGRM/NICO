"""One advisory verdict inside the authenticated operator. No CLI or HTTP mount."""
from contextlib import closing
from datetime import UTC, datetime
from hmac import compare_digest
import os
import re

from nico import admin_security
from nico import declared_python_comparison_v2 as c
from nico import declared_python_release_v2 as release
from nico.ordinary_review_sessions_v1 import require
from scripts import ordinary_natural_custody_v2 as custody
from scripts import ordinary_natural_passkey_v2 as keys
from scripts import ordinary_reviewer_sessions_v1 as review
from scripts.ordinary_reviewer_identity_v1 import _REDIRECT


_OWNER = "github:235159333"
_CAPTURE = "d865284a92700df449d518b9d4fd07e746d33ba92a73ee228d56dbed73a906a1"
_ROOT = "f953264521de6ed563313af210ee36b90ac238bfc5dadd553655525a21a03679"
_RESULTS = frozenset({
    ("UNVERIFIED", "Verify the protected release pin and reader."),
    ("ABSENT", "Refer the vacant owner slot to the release owner."),
    ("ABSENT", "Confirm separate passkey enrollment."),
    ("CONFLICT", "Reconcile the private owner binding."),
    ("CONFLICT", "Reconcile the private countersigner."),
    ("CONFLICT", "Check signing authority and validity."),
    ("CONFLICT", "Reconcile the enrolled signing candidate."),
    ("MATCH", "Require the locked signing precheck."),
})


def _check_release_pin(trusted, reader, profile):
    """Reproduce the privately attested installation, never query or send its contents."""
    require(keys._private_signing(profile) and profile.host_release is trusted
            and profile.principal == _OWNER and profile.purpose == "natural_source_only"
            and c.digest(profile.packet.inputs.capture) == _CAPTURE)
    # A signed profile can still omit the withdrawal writer. The live archive
    # requires a non-owner INSERT grant that the verdict reader cannot hold.
    writer = profile.withdrawal_role_oid
    require(type(writer) is int and 0 < writer < 2**32
            and writer not in (reader.reader_oid, reader.owner_oid))
    facts = custody._facts(profile)
    require(facts["claims"]["capture_sha256"] == _CAPTURE
            and c.digest(c.encode(facts)) == custody._CUSTODIAN_SCOPE)
    grant = keys._signed_grant(profile)
    # Same fixed-order, whitespace-free ASCII projection as read_status().
    # _signed_grant has required canonical UTC times and both signatures.
    pin = [reader.reader_oid, _OWNER, profile.purpose, _CAPTURE, _ROOT, custody._CUSTODIAN_SCOPE,
           review._binding(trusted, "owner"), review._binding(trusted, "reviewer"),
           profile.candidate_sha256, grant, c.digest(keys._user(profile)),
           profile.valid_from.isoformat(timespec="microseconds").replace("+00:00", "Z"),
           profile.expires_at.isoformat(timespec="microseconds").replace("+00:00", "Z")]
    require(compare_digest(c.digest(c.encode(pin)), reader.pin_sha256))


def _check_reader(cur, reader):
    # Acquire the view's ordinary relation lock without fetching data. A
    # definition checksum alone cannot establish owner, ACL or helper identity.
    cur.execute("SELECT verdict, reason FROM public.nico_review_owner_status_v2 LIMIT 0")
    cur.execute("""SELECT current_database() = %s AND current_user = %s AND current_user = session_user
                   AND NOT pg_is_in_recovery() AND current_setting('transaction_read_only') = 'on'
                   AND current_setting('transaction_isolation') = 'repeatable read'
                   AND r.oid = %s AND owner.oid = %s AND pub.nspowner = %s AND pin.oid = %s
                   AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolbypassrls OR r.rolreplication)
                   AND NOT EXISTS (SELECT FROM pg_auth_members WHERE member=r.oid OR roleid=r.oid)
                   AND NOT EXISTS (SELECT FROM pg_database WHERE datname=current_database() AND datdba=r.oid)
                   AND has_database_privilege(current_database(),'CONNECT')
                   AND NOT has_database_privilege(current_database(),'CREATE,TEMP,CONNECT WITH GRANT OPTION')
                   AND has_schema_privilege(pub.oid,'USAGE')
                   AND NOT has_schema_privilege(pub.oid,'USAGE WITH GRANT OPTION')
                   AND NOT EXISTS (SELECT FROM pg_namespace WHERE nspowner=r.oid
                                   OR has_schema_privilege(oid,'CREATE'))
                   AND NOT (owner.rolsuper OR owner.rolcanlogin OR owner.rolbypassrls)
                   AND priv.nspowner=owner.oid AND NOT has_schema_privilege(priv.oid,'USAGE')
                   AND NOT EXISTS (SELECT FROM aclexplode(priv.nspacl) WHERE grantee<>owner.oid)
                   AND v.relkind='v' AND v.relpersistence='p' AND 'security_barrier=true'=ANY(v.reloptions)
                   AND v.relowner=owner.oid AND pin.relowner=owner.oid
                   AND pin.relkind='r' AND pin.relpersistence='p' AND NOT pin.relrowsecurity
                   AND NOT has_table_privilege(owner.oid,pin.oid,'INSERT,UPDATE,DELETE,TRUNCATE')
                   AND NOT EXISTS (SELECT FROM aclexplode(pin.relacl) WHERE grantee<>owner.oid)
                   AND has_table_privilege(v.oid,'SELECT')
                   AND NOT EXISTS (SELECT FROM aclexplode(v.relacl) a WHERE a.grantee<>owner.oid
                                   AND (a.grantee<>r.oid OR a.privilege_type<>'SELECT' OR a.is_grantable))
                   AND NOT EXISTS (SELECT FROM pg_attribute WHERE attrelid IN (v.oid,pin.oid)
                                   AND attacl IS NOT NULL)
                   AND (SELECT array_agg(attname::text ORDER BY attnum) FROM pg_attribute
                        WHERE attrelid=v.oid AND attnum>0 AND NOT attisdropped)=ARRAY['verdict','reason']
                   AND encode(sha256(convert_to(pg_get_viewdef(v.oid,false),'UTF8')),'hex') = %s
                   AND f.proowner=owner.oid AND f.prosecdef AND f.provolatile='s'
                   AND has_function_privilege(f.oid,'EXECUTE')
                   AND NOT EXISTS (SELECT FROM aclexplode(coalesce(f.proacl,acldefault('f',owner.oid))) a
                                   WHERE a.grantee<>owner.oid AND (a.grantee<>r.oid OR a.is_grantable))
                   AND encode(sha256(convert_to(pg_get_functiondef(f.oid),'UTF8')),'hex') = %s
                   AND EXISTS (
                       SELECT FROM pg_trigger t JOIN pg_proc guard ON guard.oid=t.tgfoid
                       WHERE t.tgrelid=pin.oid AND t.tgname='keep_pin' AND t.tgenabled='A'
                         AND t.tgtype=58 AND t.tgqual IS NULL AND cardinality(t.tgattr)=0
                         AND guard.pronamespace=priv.oid AND guard.proowner=owner.oid
                         AND guard.proname='keep_pin' AND NOT guard.prosecdef
                         AND NOT EXISTS (SELECT FROM aclexplode(coalesce(guard.proacl,acldefault('f',owner.oid))) a
                                         WHERE a.grantee<>owner.oid)
                         AND encode(sha256(convert_to(pg_get_functiondef(guard.oid),'UTF8')),'hex') = %s)
                   AND (SELECT count(*) = 4 FROM pg_class b
                        WHERE b.relnamespace=pub.oid AND b.relkind='r'
                          AND b.relpersistence='p' AND NOT b.relrowsecurity AND b.relowner=owner.oid
                          AND NOT EXISTS (SELECT FROM pg_inherits i WHERE i.inhparent=b.oid)
                          AND b.relname IN ('nico_review_roles','nico_review_natural_candidate',
                                           'nico_review_natural_enrollment','nico_review_natural_withdrawals'))
                   AND NOT EXISTS (
                       SELECT FROM pg_class t JOIN pg_namespace n ON n.oid=t.relnamespace
                       WHERE n.nspname NOT IN ('pg_catalog','information_schema')
                         AND t.relkind IN ('r','p','v','m','f') AND (
                           t.relowner=r.oid
                           OR has_table_privilege(t.oid,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES')
                           OR EXISTS (SELECT FROM aclexplode(t.relacl) a
                                      WHERE a.grantee IN (0,r.oid) AND a.privilege_type='MAINTAIN')
                           OR has_any_column_privilege(t.oid,'INSERT,UPDATE,REFERENCES')
                           OR (t.oid<>v.oid AND has_any_column_privilege(t.oid,'SELECT'))))
                   AND NOT EXISTS (SELECT FROM pg_class WHERE relkind='S'
                                   AND has_sequence_privilege(oid,'SELECT,USAGE,UPDATE'))
                   AND NOT EXISTS (
                       SELECT FROM pg_proc other JOIN pg_namespace n ON n.oid=other.pronamespace
                       WHERE n.nspname NOT IN ('pg_catalog','information_schema')
                         AND other.oid<>f.oid AND has_schema_privilege(n.oid,'USAGE')
                         AND has_function_privilege(other.oid,'EXECUTE') AND other.prosecdef)
                   FROM pg_roles r, pg_roles owner, pg_namespace pub, pg_namespace priv,
                        pg_class v, pg_class pin, pg_proc f
                   WHERE r.rolname=current_user AND owner.oid=v.relowner AND pub.nspname='public'
                     AND priv.nspname='nico_owner_status_private_v2'
                     AND v.relnamespace=pub.oid AND v.relname='nico_review_owner_status_v2'
                     AND pin.relnamespace=priv.oid AND pin.relname='pin'
                     AND f.pronamespace=priv.oid AND f.proname='read_status' AND f.pronargs=0""",
                (reader.database, reader.role, reader.reader_oid, reader.owner_oid,
                 reader.schema_owner_oid, reader.pin_table_oid, reader.view_sha256, reader.function_sha256,
                 reader.pin_guard_sha256))
    require(cur.fetchmany(2) == [(True,)])


def _snapshot(cur):
    cur.execute("SELECT verdict, reason FROM public.nico_review_owner_status_v2 LIMIT 2")
    rows = cur.fetchmany(2)
    require(len(rows) == 1 and rows[0] in _RESULTS)
    return rows[0]


def owner_status(*, admin_credential: str | None = None) -> tuple[str, str]:
    """Only a real private administrator can request this fixed, uncached comparison."""
    missing = "Use the existing authenticated private NICO administrator boundary."
    try:
        require(os.getenv(review.enrollment._ENABLED) == "1"
                and os.getenv("NICO_REQUESTER_PILOT_ONLY", "0") == "0"
                and os.getenv("NICO_FINAL_REPORT_ISOLATED_CHILD") != "1"
                and type(admin_credential) is str
                and admin_security.admin_write_status(admin_credential)["enabled"] is True)
        missing = "Bind the approved private release and its private read-only service."
        trusted = review._RELEASE
        require(type(trusted) is review.Release and trusted.controlled_release_root == release.ROOT == _ROOT)
        reader = trusted.owner_status_reader
        require(type(reader) is review.OwnerStatusReader
                and all(c.identifier(value) for value in
                        (reader.view_sha256, reader.function_sha256, reader.pin_guard_sha256, reader.pin_sha256))
                and all(type(oid) is int and 0 < oid < 2**32 for oid in
                        (reader.reader_oid, reader.owner_oid, reader.schema_owner_oid, reader.pin_table_oid))
                and reader.reader_oid not in (reader.owner_oid, reader.schema_owner_oid)
                and all(type(name) is str and 0 < len(name.encode()) <= 63
                        for name in (reader.database, reader.role))
                and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,62}", reader.service))
        owner, reviewer = trusted.owner, trusted.reviewer
        require(type(owner) is review.Member and type(reviewer) is review.Member)
        if owner.principal != _OWNER or type(owner.github_id) is not int or owner.github_id != 235159333:
            return "CONFLICT", "Resolve the protected release owner identity before lookup."
        public_keys = (trusted.issuer_key, owner.verification_key, reviewer.verification_key)
        missing = "Verify the distinct owner and reviewer identities on the protected release."
        require(review.enrollment.binding._identifier(trusted.issuer) and _REDIRECT.fullmatch(trusted.redirect)
                and all(m.authority in (*review.enrollment.SPECIALISTS, "nico_admin") for m in (owner, reviewer))
                and type(reviewer.github_id) is int and reviewer.github_id > 0
                and reviewer.github_id != owner.github_id and reviewer.principal == f"github:{reviewer.github_id}"
                and all(type(key) is bytes and len(key) == 32 and any(key) for key in public_keys)
                and len(set(public_keys)) == 3)
        missing = "Verify the historical capture, signed grant and approved private pin."
        profile = keys._PROFILE
        _check_release_pin(trusted, reader, profile)
        missing = "Verify the approved primary, view, helper and reader privileges."
        import psycopg

        options = ("-c default_transaction_read_only=on -c statement_timeout=3000 "
                   "-c lock_timeout=500 -c idle_in_transaction_session_timeout=5000")
        with closing(psycopg.connect(service=reader.service, connect_timeout=4,
                                      autocommit=True, options=options)) as conn:
            require(conn.info.transaction_status == 0)
            with conn.transaction(force_rollback=True), conn.cursor() as cur:
                cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
                cur.execute("SET LOCAL search_path = pg_catalog")
                # PostgreSQL raises on filtered reads in this mode. It gives no bypass.
                cur.execute("SET LOCAL row_security = off")
                _check_reader(cur, reader)
                result = _snapshot(cur)
                missing = "Confirm the private readback transaction rolled back cleanly."
            require(conn.info.transaction_status == 0)
        missing = "Recheck current administrator access and the unchanged private release."
        require(trusted is review._RELEASE and keys._PROFILE is profile
                and admin_security.admin_write_status(admin_credential)["enabled"] is True)
        if result[0] == "MATCH":
            missing = "Reconcile the grant window with the protected store clock."
            require(profile.valid_from <= datetime.now(UTC) < profile.expires_at)
        return result
    except Exception:
        return "UNVERIFIED", missing
