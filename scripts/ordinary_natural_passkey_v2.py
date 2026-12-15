"""Release-only WebAuthn enrollment and custody. No boot hook or request-selected trust."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import os
import re
import secrets
from urllib.parse import urlsplit

from nico import declared_python_comparison_v2 as c
from nico import declared_python_consent_v2 as page
from nico import declared_python_release_v2 as release
from nico import ordinary_natural_webauthn_v2 as web
from nico import ordinary_review_sessions_v1 as db
from nico.ordinary_review_sessions_v1 import require
from scripts import ordinary_natural_custody_v2 as custody
from scripts import ordinary_reviewer_ingress_v1 as ingress
from scripts import ordinary_reviewer_sessions_v1 as review


VERSION = "nico.natural-source.webauthn-es256.v1"
ENROLL = "enroll_candidate_only"
_COOKIE = "__Host-nico_natural_v2"


@dataclass(frozen=True, slots=True, repr=False)
class Profile:
    """Two distinct, detached approvals. Enrollment has no authorized candidate."""
    host_release: review.Release
    packet: release.Package
    principal: str
    purpose: str
    candidate_sha256: str | None
    valid_from: datetime
    expires_at: datetime
    private_action_sha256: str
    owner_signature: bytes
    reviewer_signature: bytes
    # A new pair of signatures can authorize fingerprint recovery for one
    # prior enrollment. That mode has no browser enrollment or signing action.
    recover_enrollment: str | None = None
    private_only: bool = False
    withdrawal_role_oid: int | None = None
    # Detached pins for this standalone ceremony. Never infer approval from Host.
    permanent_https_origin: str | None = None
    passkey_rp_id: str | None = None


_PROFILE: Profile | None = None


def standalone_profile(app):
    """Structural prerequisite only. Detached signatures are checked before mounting."""
    profile = _PROFILE
    if (type(profile) is Profile and profile.private_only is True
            and type(review._RELEASE) is review.Release
            and profile.host_release is review._RELEASE
            and os.getenv("NICO_REQUESTER_PREFILL_ENABLED", "0") == "0"
            and getattr(app.state, "requester_prefill_enabled", None) is False
            and getattr(app.state, "requester_handoff_enabled", None) is False
            and getattr(app.state, "ordinary_origin_handoff", None) is None):
        return profile
    return None


def _user(profile):
    return bytes.fromhex(c.digest(c.encode([VERSION, profile.principal, release.ROOT])))


def _private_signing(profile):
    return type(profile) is Profile and profile.private_only is True and profile.purpose == custody._PHASE


def _private_origin(profile):
    from scripts.ordinary_reviewer_identity_v1 import _REDIRECT

    trusted = profile.host_release
    origin = profile.permanent_https_origin
    require(type(origin) is str and type(profile.passkey_rp_id) is str
            and _REDIRECT.fullmatch(trusted.redirect)
            and trusted.redirect == origin + "/internal/ordinary-review/github-callback"
            and origin == "https://" + profile.passkey_rp_id)
    return origin


def _terms(host, profile):
    """Only these fields can be approved. Bind the protected deployment and access path."""
    bindings = {slot: review._binding(profile.host_release, slot) for slot in review._SLOTS}
    if host is not None:
        require(host.release is profile.host_release and host.bindings == bindings)
    workflow = ("natural-enroll-candidate.v1" if profile.purpose == ENROLL
                else "natural-record-on-exact-grant.v1")
    return dict(workflow=workflow, permanent_https_origin=_private_origin(profile),
                passkey_rp_id=profile.passkey_rp_id,
                version=VERSION, principal=profile.principal, purpose=profile.purpose,
                scope=custody._CUSTODIAN_SCOPE, previous=custody._PREVIOUS,
                recover_enrollment=profile.recover_enrollment, private_only=profile.private_only,
                withdrawal_role_oid=profile.withdrawal_role_oid,
                candidate=profile.candidate_sha256, private_action=profile.private_action_sha256,
                owner=bindings["owner"], reviewer=bindings["reviewer"],
                valid_from=c.stamp(profile.valid_from), expires_at=c.stamp(profile.expires_at))


def _grant(host, profile):
    require(type(profile) is Profile and profile is _PROFILE and host is review._INSTANCE
            and type(host) is review._Host and host.release is profile.host_release)
    host._check()
    require(profile.private_only is (host.natural_profile is not None))
    return _signed_grant(profile, host=host)


def _signed_grant(profile, *, host=None):
    """Also usable before mount. Only the pinned release can select either verifier."""
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    trusted = review._RELEASE
    require(type(profile) is Profile and profile is _PROFILE and type(trusted) is review.Release
            and trusted is profile.host_release and trusted.controlled_release_root == release.ROOT
            and trusted.owner.principal == profile.principal != trusted.reviewer.principal)
    enroll = profile.purpose == ENROLL
    # Enrollment determines which passkey can later sign. It must use this
    # custodian and the reviewed private origin, even for fingerprint recovery.
    require(profile.private_only is True and (enroll or _private_signing(profile))
            and profile.principal == "github:235159333" and trusted.owner.github_id == 235159333)
    require(profile.recover_enrollment is None or (enroll and c.identifier(profile.recover_enrollment)))
    require(profile.candidate_sha256 is None if enroll else c.identifier(profile.candidate_sha256))
    url = _private_origin(profile) + (page.ENROLL if enroll else page.PATH)
    boundary = dict(deployment=ingress._deployment(), url=url, methods=["GET", "POST"],
                    controls=ingress._CONTROLS, verifier=VERSION, purpose=profile.purpose,
                    expires=c.stamp(profile.expires_at))
    require(c.digest(c.encode(boundary)) == profile.private_action_sha256)
    terms = c.encode(_terms(host, profile))
    for role in ("owner", "reviewer"):
        key = getattr(trusted, role).verification_key
        signature = getattr(profile, role + "_signature")
        require(type(signature) is bytes and len(signature) == 64)
        Ed25519PublicKey.from_public_bytes(key).verify(
            signature, b"nico.natural-authority.v2\0" + role.encode("ascii") + b"\0" + terms)
    return c.digest(terms)


def _available(cur, host, profile):
    """Check live roles and withdrawals under db.locked, including during recovery."""
    _storage(cur)
    gid = _grant(host, profile)
    for role in ("owner", "reviewer"):
        db.role(cur, role, host.bindings[role])
    return _current(cur, profile, gid)


def _current(cur, profile, gid):
    subjects = [gid, c.digest(_user(profile))]
    if profile.recover_enrollment is not None:
        subjects.append(profile.recover_enrollment)
    if profile.candidate_sha256 is not None:
        subjects.append(profile.candidate_sha256)
    _unwithdrawn(cur, subjects)
    require(profile.valid_from <= custody._now(cur) < profile.expires_at)
    return gid


def _unwithdrawn(cur, subjects):
    require(all(c.identifier(s) for s in subjects))
    cur.execute("SELECT 1 FROM nico_review_natural_withdrawals WHERE subject_sha256=ANY(%s)", (subjects,))
    require(cur.fetchone() is None)


def _storage(cur, *, passkey=True):
    """Require the private archive even before enrollment. Never create or grant here."""
    tables = ("intent", "original", "reads")
    writer = None
    if passkey:
        tables += ("enrollment", "candidate", "withdrawals")
        writer = _PROFILE.withdrawal_role_oid
        require(type(writer) is int and 0 < writer < 2**32)
    names = ["nico_review_natural_" + suffix for suffix in tables]
    locked = [*names, "nico_review_roles"] if passkey else names
    cur.execute("LOCK TABLE " + ", ".join(locked) + " IN ACCESS SHARE MODE")
    if passkey:
        # The independent owner readback uses ONLY public tables. Require
        # the same unfiltered relations for the live, unqualified reads.
        cur.execute("""SELECT count(*) FROM unnest(%s::text[]) n(name)
                       JOIN pg_catalog.pg_class t ON t.oid=pg_catalog.to_regclass(n.name)
                       WHERE t.relnamespace='public'::regnamespace
                         AND t.relkind='r' AND t.relpersistence='p' AND NOT t.relrowsecurity
                         AND NOT EXISTS (SELECT FROM pg_catalog.pg_inherits WHERE inhparent=t.oid)""",
                    (locked,))
        require(cur.fetchone() == (len(locked),))
    # A filtered deny list is not a negative revocation read. Check effective
    # column permissions too, including grants invisible to table ACL probes.
    cur.execute("""SELECT n.name, has_table_privilege(t.oid, 'INSERT'),
                          has_any_column_privilege(t.oid, 'INSERT'),
                          has_table_privilege(t.oid, 'DELETE'),
                          ARRAY(SELECT a.attname::text FROM pg_attribute a
                                WHERE a.attrelid=t.oid AND a.attnum>0 AND NOT a.attisdropped
                                  AND has_column_privilege(t.oid,a.attnum,'UPDATE'))
                   FROM unnest(%s::text[]) n(name) JOIN pg_class t ON t.oid=to_regclass(n.name)
                   WHERE t.relkind='r' AND t.relpersistence='p' AND NOT t.relrowsecurity
                     AND current_setting('session_replication_role')='origin'
                     AND has_table_privilege(t.oid,'SELECT')
                     AND NOT has_table_privilege(t.oid,'TRUNCATE,TRIGGER,REFERENCES')
                     AND NOT pg_has_role(t.relowner,'MEMBER')
                     AND (n.name<>'nico_review_natural_withdrawals' OR EXISTS (
                         SELECT FROM pg_roles w JOIN LATERAL aclexplode(t.relacl) g ON w.oid=g.grantee
                         WHERE w.oid=%s::oid AND w.oid<>t.relowner AND NOT w.rolsuper
                           AND NOT pg_has_role(w.oid,'MEMBER') AND g.privilege_type='INSERT'))
                     AND NOT EXISTS (
                         SELECT FROM aclexplode(coalesce(t.relacl,acldefault('r',t.relowner))) g
                         WHERE g.grantee<>t.relowner AND (g.is_grantable OR
                           (g.grantee<>current_user::regrole AND NOT
                            (n.name='nico_review_natural_withdrawals' AND g.grantee=%s::oid
                             AND g.privilege_type='INSERT'))))
                     AND NOT EXISTS (
                         SELECT FROM pg_attribute a CROSS JOIN LATERAL aclexplode(a.attacl) g
                         WHERE a.attrelid=t.oid AND a.attnum>0 AND NOT a.attisdropped
                           AND g.grantee<>t.relowner AND (g.is_grantable OR g.grantee<>current_user::regrole))""",
                (names, writer, writer))
    permissions = {name: rest for name, *rest in cur.fetchall()}
    for name, suffix in zip(names, tables, strict=True):
        insert = suffix != "withdrawals"
        require(permissions.get(name) == [insert, insert, suffix in ("intent", "enrollment"),
                                          ["consumed_at"] if suffix == "intent" else []])
    # pg_trigger.tgtype = ROW(1) | BEFORE(2) | INSERT(4) / DELETE(8) / UPDATE(16).
    cur.execute("""SELECT has_column_privilege('nico_review_natural_intent','consumed_at','UPDATE')
                   AND EXISTS (SELECT FROM pg_trigger WHERE tgenabled IN ('O','A')
                       AND tgrelid='nico_review_natural_intent'::regclass
                       AND tgname='nico_review_keep_natural_claim' AND tgtype=27
                       AND tgfoid='nico_review_keep_natural_claim()'::regprocedure
                       AND tgqual IS NULL AND cardinality(tgattr)=0)""")
    require(cur.fetchone() == (True,))
    if passkey:
        cur.execute("""SELECT count(*) FROM pg_trigger WHERE tgenabled IN ('O','A')
                       AND tgqual IS NULL AND cardinality(tgattr)=0
                       AND ((tgrelid='nico_review_natural_withdrawals'::regclass AND tgtype=31
                             AND tgfoid='nico_review_guard_natural_withdrawal()'::regprocedure
                             AND tgname='nico_review_guard_natural_withdrawal')
                         OR (tgrelid='nico_review_natural_intent'::regclass AND tgtype=23
                             AND tgfoid='nico_review_natural_receipt_time()'::regprocedure
                             AND tgname='nico_review_natural_receipt_time'))""")
        require(cur.fetchone() == (2,))
    cur.execute("""SELECT i.operation,a.original,a.original_sha256,a.scope_sha256,r.receipt
                   FROM nico_review_natural_intent i JOIN nico_review_natural_original a
                   ON a.operation=i.operation JOIN nico_review_natural_reads r
                   ON r.receipt=a.scope_sha256 LIMIT 0""")


def _fingerprint(profile, grant, identifier, key, counter, response):
    return c.digest(c.encode([VERSION, profile.principal, grant, web.b64(identifier),
                              web.b64(key), counter, response]))


def _candidate(cur, profile):
    cur.execute("""SELECT e.grant_id,k.credential_id,k.public_key,k.counter,k.response_sha256,k.candidate_sha256
                   FROM nico_review_natural_candidate k JOIN nico_review_natural_enrollment e USING (root)
                   WHERE root=%s""", (release.ROOT,))
    grant, identifier, key, counter, response, fingerprint = cur.fetchone()
    require(cur.fetchone() is None and c.identifier(response))
    if profile.purpose == ENROLL:
        require(grant == (profile.recover_enrollment or _grant(review._INSTANCE, profile)))
    identifier, key = bytes(identifier), bytes(key)
    require(fingerprint == _fingerprint(profile, grant, identifier, key, counter, response))
    _unwithdrawn(cur, [grant, fingerprint])
    return fingerprint, identifier, key, counter


@review._private(custody._DENIED)
def candidate_digest():
    """Only a protected pair can read the commitment for a separate signing decision."""
    host, profile = review._INSTANCE, _PROFILE
    require(profile.purpose == ENROLL)
    with db.locked(host.store) as cur:
        pair = host._pair()
        host._live(cur, pair)
        _available(cur, host, profile)
        custody._predecessor(cur, pending=True)
        fingerprint = _candidate(cur, profile)[0]
        host._live(cur, pair)
        _available(cur, host, profile)
    return fingerprint


class Access:
    """Redeem only an explicitly armed private owner login on its original worker."""
    passkey = True

    def __init__(self, host, profile):
        self.host, self.profile = host, profile
        self.origin = _private_origin(profile)
        self._browser = None

    def prepare_cookie(self, cur, login):
        # The callback clears its OAuth cookie independently. Only a hash of
        # this short-lived browser binding remains, never the operator handle.
        require(login.slot == "owner" and self.host.app.state.ordinary_review_browser.natural is self
                and self.host.private_retention is not None and self.host.private_retention.ready())
        db.session(cur, login)
        _available(cur, self.host, self.profile)
        until = min(custody._now(cur) + timedelta(minutes=5), self.profile.expires_at, login.expiry)
        token = secrets.token_hex(32)
        return ((c.digest(token.encode()), login.session_id, until),
                f"{_COOKIE}={token}; Secure; HttpOnly; Path=/; SameSite=Strict; Max-Age=300")

    def commit_cookie(self, binding):
        self._browser = binding

    def session(self, headers):
        value, = [v for name, raw in headers if name == b"cookie"
                  for part in raw.decode("ascii").split(";")
                  for k, _, v in [part.strip().partition("=")] if k == _COOKIE]
        digest, sid, expiry = self._browser
        login = self.host._logins["owner"]
        require(re.fullmatch("[a-f0-9]{64}", value) and secrets.compare_digest(digest, c.digest(value.encode()))
                and login.session_id == sid and self.host.identity.current(login.actor))
        result = custody.Session(self.profile.principal, digest, expiry, login.handle)
        with db.locked(self.host.store) as cur:
            self.check(cur, result)
        return result

    def check(self, cur, session):
        browser = self.host.app.state.ordinary_review_browser
        login = self.host._logins["owner"]
        require(browser.natural is self and not browser._stopped
                and self.host.private_retention is not None and self.host.private_retention.ready()
                and self._browser == (session.binding_sha256, login.session_id, session.expires_at)
                and session.principal == self.profile.principal and session.handle is login.handle)
        self.host._permission(login)
        db.session(cur, login)
        gid = _available(cur, self.host, self.profile)
        require(custody._now(cur) < session.expires_at)
        return gid


class Enrollment(Access):
    """Stage one public credential for later approval. Cannot attest to a capture."""

    def _challenge(self, grant, session, challenge):
        return bytes.fromhex(c.digest(c.encode([VERSION, ENROLL, self.origin, grant,
                                               session.binding_sha256, challenge])))

    def preview(self, headers):
        session = self.session(headers)
        challenge = secrets.token_hex(32)
        with db.locked(self.host.store) as cur:
            custody._predecessor(cur, pending=True)
            grant = self.check(cur, session)
            now = custody._now(cur)
            expires = min(now + custody._WINDOW, session.expires_at)
            cur.execute("""DELETE FROM nico_review_natural_enrollment WHERE root=%s
                           AND NOT EXISTS (SELECT 1 FROM nico_review_natural_candidate WHERE root=%s)""",
                        (release.ROOT, release.ROOT))
            cur.execute("""INSERT INTO nico_review_natural_enrollment
                           (root,grant_id,session_sha256,challenge_sha256,issued_at,expires_at)
                           VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                        (release.ROOT, grant, session.binding_sha256, c.digest(challenge.encode()), now, expires))
            require(cur.rowcount == 1)
        options = dict(challenge=web.b64(self._challenge(grant, session, challenge)),
                       rp=dict(id=urlsplit(self.origin).hostname, name="NICO private custody"),
                       user=dict(id=web.b64(_user(self.profile)), name=session.principal,
                                 displayName=session.principal),
                       pubKeyCredParams=[dict(type="public-key", alg=-7)], timeout=120000,
                       attestation="none", authenticatorSelection=dict(
                           authenticatorAttachment="platform", residentKey="required",
                           requireResidentKey=True, userVerification="required"))
        return {"Account": session.principal, "Purpose": ENROLL, "Expires": c.stamp(expires)}, challenge, options

    def consent(self, headers, challenge, proof):
        session = self.session(headers)
        with db.locked(self.host.store) as cur:
            custody._predecessor(cur, pending=True)
            grant = self.check(cur, session)
            cur.execute("""SELECT expires_at FROM nico_review_natural_enrollment
                           WHERE root=%s AND grant_id=%s AND session_sha256=%s
                             AND challenge_sha256=%s AND issued_at<=clock_timestamp()""",
                        (release.ROOT, grant, session.binding_sha256, c.digest(challenge.encode())))
            expires, = cur.fetchone()
            require(custody._now(cur) < expires)
            identifier, key, counter = web.enrollment(
                proof, origin=self.origin, challenge=self._challenge(grant, session, challenge))
            response = c.digest(proof)
            fingerprint = _fingerprint(self.profile, grant, identifier, key, counter, response)
            cur.execute("""INSERT INTO nico_review_natural_candidate
                           (root,candidate_sha256,credential_id,public_key,counter,response_sha256)
                           VALUES (%s,%s,%s,%s,%s,%s) ON CONFLICT (root) DO NOTHING""",
                        (release.ROOT, fingerprint, identifier, key, counter, response))
            require(_candidate(cur, self.profile)[0] == fingerprint
                    and self.check(cur, session) == grant and custody._now(cur) < expires)


class Archive(Access):
    """One assertion per root. Reverify against the immutable enrollment counter."""

    def __init__(self, host, profile, candidate):
        super().__init__(host, profile)
        fingerprint, self.identifier, self.key, self.counter = candidate
        require(profile.purpose == custody._PHASE and fingerprint == profile.candidate_sha256)

    def current(self, cursor, scope_sha256, nonce):
        require(scope_sha256 == custody._CUSTODIAN_SCOPE and type(nonce) is bytes and len(nonce) == 32)
        profile = self.profile
        grant = _available(cursor, self.host, profile)
        require(_candidate(cursor, profile) == (
            profile.candidate_sha256, self.identifier, self.key, self.counter))
        return custody.Standing(profile.principal, c.digest(self.key), grant, custody._PHASE, scope_sha256,
                                profile.valid_from, profile.expires_at, custody._now(cursor), nonce, None, None)

    def signing_input(self, projection):
        return VERSION.encode("ascii") + b"\0" + projection

    def options(self, operation):
        return dict(challenge=web.b64(bytes.fromhex(operation)), rpId=urlsplit(self.origin).hostname,
                    allowCredentials=[dict(type="public-key", id=web.b64(self.identifier))],
                    userVerification="required", timeout=120000)

    def verify(self, raw, operation):
        # WebAuthn authenticates the operation digest inside the original clientDataJSON.
        # No signer-supplied clock. Only the immutable database receipt times the event.
        web.assertion(raw, origin=self.origin, challenge=bytes.fromhex(operation),
                      credential_id=self.identifier, key=self.key,
                      user_handle=_user(self.profile), counter=self.counter)


def _prepare(enroll):
    # No fallback to a weaker algorithm or trust source on a missing dependency.
    import cbor2
    from webauthn import verify_authentication_response, verify_registration_response

    require(callable(cbor2.loads) and callable(verify_authentication_response)
            and callable(verify_registration_response))
    host, profile = review._INSTANCE, _PROFILE
    require(type(profile) is Profile and (profile.purpose == ENROLL) == enroll)
    _grant(host, profile)
    release._verify(profile.packet)
    with db.locked(host.store) as cur:
        gid = _available(cur, host, profile)
        if enroll:
            if profile.recover_enrollment is not None:
                custody._predecessor(cur, pending=True)
                _candidate(cur, profile)
                return Access(host, profile)
            # The two private operators may need to record the pinned import
            # first. No enrollment challenge can issue until it is committed.
            if release._position(cur, [custody._PREVIOUS]) != 0:
                custody._predecessor(cur, pending=True)
            return Enrollment(host, profile)
        custody._predecessor(cur, pending=False)
        archive = Archive(host, profile, _candidate(cur, profile))
    return custody.Binding(host.release, profile.packet, profile.principal, archive.key,
                           gid, VERSION, archive, profile.private_action_sha256, profile.expires_at)


@review._private(custody._DENIED)
def install_enrollment(app):
    """Explicit private bootstrap, separate from and incompatible with signing."""
    action = _prepare(True)
    browser = app.state.ordinary_review_browser
    require(browser.host is action.host and browser.host.app is app and browser.natural is None
            and custody._BINDING is None and custody.q._CUSTODY is None)
    if action.profile.recover_enrollment is None:
        app.add_middleware(page.ConsentBoundary, action=None, enrollment=action)
    browser.natural = action


@review._private(custody._DENIED)
def signing_binding():
    """Detached release bootstrap only. Never installs trust."""
    return _prepare(False)


def install_if_bound(app):
    """Run only on the existing private host. A grant cannot nominate the verifier."""
    if _PROFILE is None:
        return "disabled"
    if _PROFILE.purpose == ENROLL:
        install_enrollment(app)
        return "candidate_digest_only" if _PROFILE.recover_enrollment is not None else "enrollment_only"
    require(custody.q._CUSTODY is custody.VERIFIER and custody._BINDING is None)
    binding = signing_binding()
    custody._BINDING = binding
    try:
        custody.install_private_consent(app)
    except Exception:
        custody._BINDING = None
        raise
    return "natural_source_only"


def private_scope(cur, host, purpose, scope):
    """Constrain both issuance and first use of a private-only operator grant."""
    profile = host.natural_profile
    require(standalone_profile(host.app) is profile and profile.recover_enrollment is None)
    if profile.purpose == ENROLL:
        _available(cur, host, profile)
        require((purpose, scope) == release.grant_scope(release.STEPS[0]))
    else:
        bound_host, pin = custody._bound()
        require(bound_host is host and custody._passkey(pin) and pin.archive.profile is profile)
        raw, _, _ = custody._archived(cur, pin)
        require((purpose, scope) == release.grant_scope(custody._PHASE, custody._events(raw)))
