"""Advisory owner readback inside the private operator process. No CLI or HTTP mount."""
from contextlib import closing
from datetime import UTC, datetime
from hashlib import sha256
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


def _tag(digest):
    require(c.identifier(digest))
    return sha256(digest.encode("ascii")).digest()


def _check_reader(cur, reader):
    # Resolve the fixed view in this snapshot before checking its reviewed definition.
    cur.execute("SELECT kind, tag, withdrawn FROM public.nico_review_owner_status_v2 LIMIT 0")
    cur.execute("""SELECT current_database() = %s AND current_user = %s AND current_user = session_user
                   AND NOT pg_is_in_recovery() AND current_setting('transaction_read_only') = 'on'
                   AND current_setting('transaction_isolation') = 'repeatable read'
                   AND NOT (r.rolsuper OR r.rolcreaterole OR r.rolcreatedb OR r.rolbypassrls OR r.rolreplication)
                   AND NOT has_database_privilege(current_database(),'CREATE')
                   AND NOT has_schema_privilege('public', 'CREATE')
                   AND v.relkind='v' AND v.relpersistence='p' AND 'security_barrier=true'=ANY(v.reloptions)
                   AND NOT EXISTS (SELECT FROM aclexplode(v.relacl) a
                                   WHERE a.grantee<>v.relowner AND
                                     (a.grantee<>r.oid OR a.privilege_type<>'SELECT' OR a.is_grantable))
                   AND NOT EXISTS (SELECT FROM pg_attribute a WHERE a.attrelid=v.oid AND a.attacl IS NOT NULL)
                   AND encode(sha256(convert_to(pg_get_viewdef(v.oid,false),'UTF8')),'hex') = %s
                   AND (SELECT count(*) = 4 FROM pg_class b
                        WHERE b.relnamespace=v.relnamespace AND b.relkind='r'
                          AND b.relpersistence='p' AND NOT b.relrowsecurity
                          AND NOT EXISTS (SELECT FROM pg_inherits i WHERE i.inhparent=b.oid)
                          AND b.relname IN ('nico_review_roles','nico_review_natural_candidate',
                                           'nico_review_natural_enrollment','nico_review_natural_withdrawals'))
                   AND NOT EXISTS (
                       SELECT FROM pg_class t WHERE t.relnamespace=v.relnamespace
                       AND t.relkind IN ('r','p','v','m','f') AND (
                           pg_has_role(t.relowner,'MEMBER')
                           OR has_table_privilege(t.oid,'INSERT,UPDATE,DELETE,TRUNCATE,TRIGGER,REFERENCES')
                           OR has_any_column_privilege(t.oid,'INSERT,UPDATE,REFERENCES')
                           OR (t.oid<>v.oid AND starts_with(t.relname,'nico_review_')
                               AND has_any_column_privilege(t.oid,'SELECT'))))
                   FROM pg_roles r, pg_class v WHERE r.rolname=current_user
                     AND v.oid='public.nico_review_owner_status_v2'::regclass""",
                (reader.database, reader.role, reader.view_sha256))
    require(cur.fetchone() == (True,))


def _snapshot(cur, trusted, profile):
    cur.execute("""SELECT count(*) FILTER (WHERE kind='owner'),
                          count(*) FILTER (WHERE kind='owner' AND tag=%s AND withdrawn IS FALSE),
                          count(*) FILTER (WHERE kind='reviewer'),
                          count(*) FILTER (WHERE kind='reviewer' AND tag=%s AND withdrawn IS FALSE)
                   FROM public.nico_review_owner_status_v2 WHERE kind IN ('owner','reviewer')""",
                tuple(_tag(review._binding(trusted, slot)) for slot in ("owner", "reviewer")))
    owners, owner_ok, reviewers, reviewer_ok = cur.fetchone()
    if owners == 0:
        return "ABSENT", "Refer the vacant private owner slot to the release owner."
    if owners != 1 or owner_ok != 1:
        return "CONFLICT", "Reconcile the owner binding or withdrawal with the store administrator."
    if reviewers != 1 or reviewer_ok != 1:
        return "CONFLICT", "Confirm one current private countersigner for this release."

    # The signing grant is a detached profile. Session grants authorize later recording.
    if profile is None or profile.purpose == keys.ENROLL:
        return "UNVERIFIED", "Supply the separate approved natural-source signing profile."
    if (not keys._private_signing(profile) or profile.host_release is not trusted
            or profile.principal != _OWNER or profile.purpose != "natural_source_only"):
        return "CONFLICT", "Reconcile the signing profile with this owner, release and purpose."
    try:
        if c.digest(profile.packet.inputs.capture) != _CAPTURE:
            return "CONFLICT", "Restore the exact original natural-source capture."
        facts = custody._facts(profile)
        require(facts["claims"]["capture_sha256"] == _CAPTURE
                and c.digest(c.encode(facts)) == custody._CUSTODIAN_SCOPE)
        gid = keys._signed_grant(profile)
    except Exception:
        return "UNVERIFIED", "Authenticate the historical capture and both detached signing approvals."
    cur.execute("""SELECT count(*) FILTER (WHERE kind='candidate'),
                          count(*) FILTER (WHERE kind='candidate' AND tag=%s AND withdrawn IS FALSE),
                          count(*) FILTER (WHERE kind='withdrawal' AND tag IN (%s, %s)),
                          clock_timestamp()
                   FROM public.nico_review_owner_status_v2 WHERE kind IN ('candidate','withdrawal')""",
                (_tag(profile.candidate_sha256), _tag(gid), _tag(c.digest(keys._user(profile)))))
    candidates, eligible, denials, now = cur.fetchone()
    if denials:
        return "CONFLICT", "Refer the withdrawn signer or grant to the custody authority."
    if not profile.valid_from <= now < profile.expires_at:
        return "CONFLICT", "Obtain a signing grant valid at the protected store time."
    if candidates == 0:
        return "ABSENT", "Confirm the separately authorized first enrollment with the custodian."
    if candidates != 1 or eligible != 1:
        return "CONFLICT", "Reconcile the pinned candidate, enrollment and withdrawals."
    return "MATCH", "Use the separate locked signing precheck before consent."


def owner_status(*, admin_credential: str | None = None) -> tuple[str, str]:
    """Only a real private administrator can request this fixed, uncached comparison."""
    missing = "Use the existing authenticated private NICO administrator boundary."
    try:
        require(os.getenv(review.enrollment._ENABLED) == "1"
                and os.getenv("NICO_REQUESTER_PILOT_ONLY", "0") == "0"
                and os.getenv("NICO_FINAL_REPORT_ISOLATED_CHILD") != "1"
                and type(admin_credential) is str
                and admin_security.admin_write_status(admin_credential)["enabled"] is True)
        missing = "Bind the approved private release and its SELECT-only service."
        trusted = review._RELEASE
        require(type(trusted) is review.Release and trusted.controlled_release_root == release.ROOT == _ROOT)
        reader = trusted.owner_status_reader
        require(type(reader) is review.OwnerStatusReader and c.identifier(reader.view_sha256)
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
        missing = "Verify SELECT-only access to the approved unfiltered primary-store view."
        import psycopg

        profile = keys._PROFILE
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
                result = _snapshot(cur, trusted, profile)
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
