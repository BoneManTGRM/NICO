"""Private natural-source consent, archive and release adapter. No automatic installation.

Only a detached release can supply the recognized archive system, scoped
custodian, immutable signing identity and grant. Neither HTTP nor a database row
selects a verifier. The operator's separate signatures authorize recording.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
import secrets
from typing import TYPE_CHECKING, Protocol
from urllib.parse import urlsplit

from nico import declared_python_comparison_v2 as c
from nico import declared_python_qualification_v2 as q
from nico import declared_python_release_v2 as release
from nico import ordinary_review_sessions_v1 as db
from nico.ordinary_review_sessions_v1 import require
from scripts import ordinary_reviewer_ingress_v1 as ingress
from scripts import ordinary_reviewer_sessions_v1 as review

if TYPE_CHECKING:
    from scripts.ordinary_natural_passkey_v2 import Archive


_PHASE = release.STEPS[1]
_PREVIOUS = release.grant_scope(release.STEPS[0])[1]
# Commitment to the unsigned facts only. Operator scope depends on the signed original.
_CUSTODIAN_SCOPE = "fd6e44b489db5103133420bd519d7bc4efa1d7ce3120415145c6371df30863e1"
_WINDOW = timedelta(minutes=2)
_DENIED = "private_natural_custody_unavailable"


@dataclass(frozen=True, slots=True, repr=False)
class Session:
    principal: str
    binding_sha256: str
    expires_at: datetime
    handle: object  # Live, issuer-authenticated signing session. Never persisted.


@dataclass(frozen=True, slots=True, repr=False)
class Standing:
    principal: str
    key_sha256: str
    grant_id: str
    purpose: str
    scope_sha256: str
    valid_from: datetime
    expires_at: datetime
    checked_at: datetime
    nonce: bytes
    withdrawn_at: datetime | None
    revoked_at: datetime | None


@dataclass(frozen=True, slots=True, repr=False)
class Original:
    """Authenticated projection of the existing archive. Never an input from a browser."""
    archive_sha256: str
    principal: str
    grant_id: str
    consent_sha256: str
    consent_signature: bytes
    signed_at: datetime
    valid_until: datetime


class RecognizedArchive(Protocol):
    """Release-only capabilities. Use the approved archive format, never a JSON upload."""

    def signing_input(self, consent: bytes) -> bytes:
        """Deterministic native bytes committing to all consent fields. No side effects."""
        ...

    def session(self, headers) -> Session:
        """Validate the private session locally. Never forward headers or return a bearer."""
        ...

    def current(self, cursor, scope_sha256: str, nonce: bytes) -> Standing:
        """Authenticated live read under the same lock as withdrawal. No cached assertions."""
        ...

    def sign_once(self, session: Session, operation: str, message: bytes, deadline: datetime) -> bytes:
        """Require live user authorization and grant at signing. Durably retain before return."""
        ...

    def retrieve(self, operation: str) -> bytes:
        """Read the original for this operation only. Must never initiate signing."""
        ...

    def authenticate_original(self, original: bytes) -> Original:
        """Verify the full native envelope, trusted time, attribution and consent commitment."""
        ...


@dataclass(frozen=True, slots=True, repr=False)
class Binding:
    host_release: review.Release
    packet: release.Package
    principal: str
    key: bytes  # Existing, independently authorized custodian public verification key.
    grant_id: str
    verifier_id: str
    archive: RecognizedArchive | Archive
    private_action_sha256: str
    action_until: datetime


_BINDING: Binding | None = None


def _passkey(pin):
    from scripts.ordinary_natural_passkey_v2 import Archive, VERSION

    enabled = type(pin.archive) is Archive
    require((pin.verifier_id == VERSION) == enabled)
    return enabled


def _bound():
    host, pin = review._INSTANCE, _BINDING
    require(type(pin) is Binding and type(host) is review._Host and q._CUSTODY is VERIFIER
            and host.release is pin.host_release and host.release.controlled_release_root == release.ROOT,
            "natural_signer_or_verifier_unbound")
    host._check()
    trusted = host.release
    require(all(type(s) is str and s.strip() == s and s.isprintable() and 0 < len(s) <= 256
                for s in (pin.principal, pin.grant_id, pin.verifier_id)))
    if _passkey(pin):
        archive = pin.archive
        require(archive.host is host and pin.key == archive.key and pin.packet is archive.profile.packet
                and pin.principal == archive.profile.principal and pin.action_until == archive.profile.expires_at
                and pin.private_action_sha256 == archive.profile.private_action_sha256)
    else:
        require(len(pin.key) == 32 and all(callable(getattr(pin.archive, method, None)) for method in (
            "session", "current", "signing_input", "sign_once", "authenticate_original", "retrieve")))
    require(type(pin.key) is bytes and any(pin.key)
            and pin.key not in (trusted.issuer_key, trusted.owner.verification_key,
                                trusted.reviewer.verification_key)
            and (trusted.direct_policy is None or pin.key != trusted.direct_policy.verification_key))
    return host, pin


def _action_origin(host, pin):
    """The GET-only callback review cannot authorize this additional route."""
    from nico.declared_python_consent_v2 import PATH

    origin = "https://" + urlsplit(host.release.redirect).netloc
    boundary = dict(deployment=ingress._deployment(), url=origin + PATH, methods=["GET", "POST"],
                    controls=ingress._CONTROLS, verifier=pin.verifier_id,
                    purpose=_PHASE, expires=c.stamp(pin.action_until))
    require(c.digest(c.encode(boundary)) == pin.private_action_sha256
            and datetime.now(UTC) < pin.action_until, "private_consent_ingress_unverified")
    return origin


def _now(cur):
    cur.execute("SELECT clock_timestamp()")
    return cur.fetchone()[0].astimezone(UTC)


def _facts(pin):
    capture = c.document(pin.packet.inputs.capture, q.NATURAL)
    source, witness = capture["source_files"]
    row = q._natural(capture)
    claims = dict(q.SCOPE, purpose=_PHASE, capture_sha256=q.NATURAL,
                  commit_sha=row["commit_sha"], tree_sha=row["tree_sha"],
                  source_sha256=row["source_sha256"], witness_blob=row["witness_blob"])
    return dict(claims=claims, capture_utc=capture["capture_utc"], plan_sha256=release.PLAN,
                source_path=source["path"], source_blob=source["git_blob"],
                witness_path=witness["path"], witness_sha256=witness["sha256"],
                release_root=release.ROOT, previous=_PREVIOUS)


def _standing(cur, pin, facts):
    if not _passkey(pin):
        from scripts.ordinary_natural_passkey_v2 import _storage

        _storage(cur, passkey=False)
    scope = c.digest(c.encode(facts))
    require(scope == _CUSTODIAN_SCOPE)
    nonce = secrets.token_bytes(32)
    before = _now(cur)
    grant = pin.archive.current(cur, scope, nonce)
    now = _now(cur)
    require(type(grant) is Standing and grant.principal == pin.principal
            and grant.key_sha256 == c.digest(pin.key) and grant.grant_id == pin.grant_id
            and grant.purpose == _PHASE and grant.scope_sha256 == scope
            and type(grant.nonce) is bytes and secrets.compare_digest(grant.nonce, nonce)
            and grant.withdrawn_at is None and grant.revoked_at is None
            and all(c.stamp(t) for t in (grant.valid_from, grant.checked_at, grant.expires_at))
            and grant.valid_from <= before <= grant.checked_at <= now < grant.expires_at
            and now - before <= timedelta(seconds=15))
    return grant


@dataclass(frozen=True, slots=True, repr=False)
class Intent:
    session_sha256: str
    challenge_sha256: str
    issued: datetime
    expires: datetime

    def projection(self, pin, facts):
        return c.encode(dict(
            evidence=facts, principal=pin.principal, key_sha256=c.digest(pin.key),
            verifier=pin.verifier_id, grant=pin.grant_id, session_sha256=self.session_sha256,
            challenge_sha256=self.challenge_sha256, issued_at=c.stamp(self.issued),
            expires_at=c.stamp(self.expires)))

    def message(self, pin, facts):
        message = pin.archive.signing_input(self.projection(pin, facts))
        require(type(message) is bytes and 0 < len(message) <= 262144)
        return message


def _predecessor(cur, *, pending):
    position = release._position(cur, [_PREVIOUS])
    require(position == 1 if pending else position >= 1)
    cur.execute("""SELECT recorded_at FROM nico_review_decisions
                   WHERE root=%s AND receipt=%s AND phase=%s AND previous=%s AND NOT claim""",
                (release.ROOT, _PREVIOUS, release.STEPS[0], release.ROOT))
    return cur.fetchone()[0]


def _intent(cur, pin, facts):
    cur.execute("""SELECT session_sha256,challenge_sha256,issued_at,expires_at,operation,consumed_at
                   FROM nico_review_natural_intent WHERE root=%s AND previous=%s FOR UPDATE""",
                (release.ROOT, _PREVIOUS))
    session, challenge, issued, expires, operation, consumed = cur.fetchone()
    intent = Intent(session, challenge, issued.astimezone(UTC), expires.astimezone(UTC))
    require(c.identifier(session) and c.identifier(challenge) and issued < expires <= issued + _WINDOW
            and c.digest(intent.message(pin, facts)) == operation)
    return intent, operation, consumed


def _native(pin, raw, intent, facts, message):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    proof = pin.archive.authenticate_original(raw)
    require(type(proof) is Original and proof.archive_sha256 == c.digest(raw)
            and proof.principal == pin.principal and proof.grant_id == pin.grant_id
            and proof.consent_sha256 == c.digest(intent.projection(pin, facts))
            and type(proof.consent_signature) is bytes and len(proof.consent_signature) == 64)
    Ed25519PublicKey.from_public_bytes(pin.key).verify(proof.consent_signature, message)
    return proof.signed_at, proof.valid_until


def _verify(cur, pin, raw):
    """Only original signed bytes and the server's committed intent establish consent."""
    require(type(raw) is bytes and 0 < len(raw) <= 262144)
    facts = _facts(pin)
    previous = _predecessor(cur, pending=False)
    intent, operation, consumed = _intent(cur, pin, facts)
    require(consumed is not None)
    message = intent.message(pin, facts)
    require(c.digest(message) == operation)
    if _passkey(pin):
        pin.archive.verify(raw, operation)
        # WebAuthn has no trusted device clock. Only the protected first
        # receipt of an authenticated assertion is the event's recorded_at.
        recorded, valid_until = consumed.astimezone(UTC), pin.action_until
    else:
        recorded, valid_until = _native(pin, raw, intent, facts, message)
    grant = _standing(cur, pin, facts)
    now = _now(cur)
    require(datetime.fromisoformat(facts["capture_utc"]) <= previous <= intent.issued
            and grant.valid_from <= intent.issued <= consumed <= recorded < intent.expires
            and recorded <= now < min(grant.expires_at, valid_until)
            and c.stamp(recorded) and c.stamp(valid_until) and _bound()[1] is pin)
    return (q.VerifiedEvent(pin.principal, recorded, facts["claims"]),
            operation, min(grant.expires_at, valid_until))


def _events(raw):
    return q.Evidence(raw, b"", b"")


def _archived(cur, pin):
    # Check access before fetching original bytes, then revalidate the event
    # and authority under the same withdrawal lock before returning them.
    _standing(cur, pin, _facts(pin))
    cur.execute("""SELECT a.operation,a.original_sha256,a.original,a.scope_sha256,a.signed_at
                   FROM nico_review_natural_original a JOIN nico_review_natural_intent i
                   ON i.operation=a.operation WHERE i.root=%s AND i.previous=%s""",
                (release.ROOT, _PREVIOUS))
    operation, digest, blob, scope, signed = cur.fetchone()
    raw = bytes(blob)
    require(digest == c.digest(raw) and scope == release.grant_scope(_PHASE, _events(raw))[1])
    release._position(cur, [_PREVIOUS, scope])
    event, actual, deadline = _verify(cur, pin, raw)
    require(actual == operation and signed == event.recorded_at)
    return raw, event, deadline


class NaturalCustody:
    """Only the protected recording transaction can authenticate this archive to v2."""

    @review._private(_DENIED)
    def authenticate(self, signed: bytes) -> q.VerifiedEvent:
        host, pin = _bound()
        tx = host._local.transaction
        require(self is VERIFIER and tx.host is host and type(signed) is bytes)
        tx.authorized(*release.grant_scope(_PHASE, _events(signed)))
        raw, event, deadline = _archived(tx.cursor, pin)
        require(secrets.compare_digest(raw, signed))
        tx.limit(deadline)
        return event

    def open_once(self, release_sha256: str) -> tuple[bytes, bytes]:
        raise PermissionError("natural_source_only")

    def source_identity(self, original_salted_preimage: bytes) -> dict:
        raise PermissionError("natural_source_only")


VERIFIER = NaturalCustody()


def _session(pin, headers):
    session = pin.archive.session(headers)
    require(type(session) is Session and session.principal == pin.principal
            and c.identifier(session.binding_sha256) and session.handle is not None
            and c.stamp(session.expires_at) and datetime.now(UTC) < session.expires_at)
    return session


def _display(facts, pin, intent, operation):
    claims = facts["claims"]
    return {
        "Purpose": claims["purpose"], "Repository": claims["repository"],
        "Historical commit": claims["commit_sha"], "Git tree": claims["tree_sha"],
        "Capture time": facts["capture_utc"], "Capture SHA-256": claims["capture_sha256"],
        "Source": facts["source_path"], "Source Git blob": facts["source_blob"],
        "Source SHA-256": claims["source_sha256"], "Witness": facts["witness_path"],
        "Witness Git blob": claims["witness_blob"], "Witness SHA-256": facts["witness_sha256"],
        "Policy": claims["policy"], "Profile": claims["profile"], "Plan SHA-256": facts["plan_sha256"],
        "Release root": facts["release_root"], "Import receipt": facts["previous"],
        "Custodian": pin.principal,
        "Signing identity SHA-256": c.digest(pin.key), "Grant ID SHA-256": c.digest(pin.grant_id.encode()),
        "Verifier": pin.verifier_id, "Issued": c.stamp(intent.issued), "Consent expires": c.stamp(intent.expires),
        "Signing message SHA-256": operation,
    }


def _retain(cur, pin, original, operation):
    event, actual, deadline = _verify(cur, pin, original)
    require(operation == actual)
    _, scope = release.grant_scope(_PHASE, _events(original))
    release._position(cur, [_PREVIOUS, scope])
    # No replacement on conflict, even for another valid signature on the same statement.
    cur.execute("""INSERT INTO nico_review_natural_original
                   (operation,original_sha256,original,scope_sha256,signed_at)
                   VALUES (%s,%s,%s,%s,%s) ON CONFLICT (operation) DO NOTHING""",
                (operation, c.digest(original), original, scope, event.recorded_at))
    cur.execute("""SELECT original_sha256,original,scope_sha256,signed_at
                   FROM nico_review_natural_original WHERE operation=%s""", (operation,))
    digest, saved, saved_scope, signed = cur.fetchone()
    require(scope == saved_scope and signed == event.recorded_at and digest == c.digest(original)
            and secrets.compare_digest(bytes(saved), original) and _now(cur) < deadline)


class _Action:
    def __init__(self, host, pin):
        self.host, self.pin = host, pin
        self.passkey = _passkey(pin)
        self.origin = _action_origin(host, pin)

    def _check(self):
        host, pin = _bound()
        require(host is self.host and pin is self.pin and self.origin == _action_origin(host, pin))
        if self.passkey:
            from scripts import ordinary_natural_workflow_v2 as workflow

            workflow.live(host, pin)

    def preview(self, headers):
        self._check()
        pin = self.pin
        session = _session(pin, headers)
        if self.passkey:
            from nico.declared_python_consent_v2 import ARCHIVED
            from scripts import ordinary_natural_workflow_v2 as workflow

            status = workflow.precheck(self.host.app)
            require(status in (workflow.CONSENT, workflow.RECOVER))
        release._verify(pin.packet)
        facts = _facts(pin)
        with db.locked(self.host.store) as cur:
            if self.passkey:
                pin.archive.check(cur, session)
                # Another tab may have committed since the read-only precheck.
                cur.execute("""SELECT consumed_at IS NOT NULL FROM nico_review_natural_intent
                               WHERE root=%s FOR UPDATE""", (release.ROOT,))
                if cur.fetchone() == (True,):
                    _archived(cur, pin)
                    self._check()
                    return ARCHIVED
                require(status == workflow.CONSENT)
            previous = _predecessor(cur, pending=True)
            grant = _standing(cur, pin, facts)
            now = _now(cur)
            expires = min(now + _WINDOW, session.expires_at, grant.expires_at, pin.action_until)
            require(datetime.fromisoformat(facts["capture_utc"]) <= previous <= now < expires)
            challenge = secrets.token_hex(32)
            intent = Intent(session.binding_sha256, c.digest(challenge.encode("ascii")), now, expires)
            operation = c.digest(intent.message(pin, facts))
            # Only the most recent unspent view can consent. A claimed operation
            # survives restart and can never be superseded by refresh.
            cur.execute("""DELETE FROM nico_review_natural_intent
                           WHERE root=%s AND consumed_at IS NULL""", (release.ROOT,))
            cur.execute("""INSERT INTO nico_review_natural_intent
                           (root,previous,session_sha256,challenge_sha256,issued_at,expires_at,operation)
                           VALUES (%s,%s,%s,%s,%s,%s,%s) ON CONFLICT DO NOTHING""",
                        (release.ROOT, _PREVIOUS, intent.session_sha256, intent.challenge_sha256,
                         now, expires, operation))
            require(cur.rowcount == 1)
            self._check()
        fields = _display(facts, pin, intent, operation)
        if self.passkey:
            return fields, challenge, pin.archive.options(operation)
        return fields, challenge

    def consent(self, headers, challenge, proof=None):
        self._check()
        pin = self.pin
        require((self.passkey and type(proof) is bytes and 0 < len(proof) <= 65536)
                or (not self.passkey and proof is None))
        session = _session(pin, headers)
        facts = _facts(pin)
        with db.locked(self.host.store) as cur:
            _predecessor(cur, pending=not self.passkey)
            intent, operation, consumed = _intent(cur, pin, facts)
            require(c.identifier(challenge)
                    and secrets.compare_digest(intent.challenge_sha256, c.digest(challenge.encode("ascii")))
                    and intent.session_sha256 == session.binding_sha256)
            if self.passkey:
                pin.archive.check(cur, session)
                require(_now(cur) < intent.expires)
                if consumed is not None:
                    # Lost acknowledgement only. Never create or replace an event on retry.
                    saved, _, deadline = _archived(cur, pin)
                    require(secrets.compare_digest(saved, proof) and _now(cur) < deadline)
                    return
                _predecessor(cur, pending=True)
            require(consumed is None)
            grant = _standing(cur, pin, facts)
            require(grant.valid_from <= intent.issued and intent.expires <= min(
                session.expires_at, grant.expires_at, pin.action_until))
            message = intent.message(pin, facts)
            require(c.digest(message) == operation)
            cur.execute("""UPDATE nico_review_natural_intent SET consumed_at=clock_timestamp()
                           WHERE operation=%s AND consumed_at IS NULL
                             AND issued_at <= clock_timestamp() AND clock_timestamp() < expires_at""",
                        (operation,))
            require(cur.rowcount == 1)
            self._check()
            if self.passkey:
                # Verification, compare-and-set and byte retention commit together.
                # No transport, signer call or second signing after this point.
                _retain(cur, pin, proof, operation)
                pin.archive.check(cur, session)
                require(_now(cur) < intent.expires)
                return
        # Native archive only. Commit the claim BEFORE asking its signer.
        # Never hold the review lock during a user gesture or external signing.
        self._check()
        require(datetime.now(UTC) < intent.expires)
        original = pin.archive.sign_once(session, operation, message, intent.expires)
        with db.locked(self.host.store) as cur:
            self._check()
            _standing(cur, pin, facts)
            _retain(cur, pin, original, operation)


@review._private(_DENIED)
def install_private_consent(app):
    """Optional private release bootstrap after install_private_review. No router or boot DDL."""
    from nico.declared_python_consent_v2 import ConsentBoundary
    from scripts.ordinary_natural_passkey_v2 import _storage

    host, pin = _bound()
    require(host.app is app and app.state.ordinary_review_browser.host is host)
    release._verify(pin.packet)
    with db.locked(host.store) as cur:
        _storage(cur, passkey=_passkey(pin))
    browser = app.state.ordinary_review_browser
    require(browser.natural is None)
    app.add_middleware(ConsentBoundary, action=_Action(host, pin))
    if _passkey(pin):
        browser.natural = pin.archive


def _pending(host, pin):
    """Private metadata preparation only. No delivery or acceptance before exact authority."""
    pair = host._pair()
    with db.locked(host.store) as cur:
        host._live(cur, pair)
        raw, _, deadline = _archived(cur, pin)
        host._live(cur, pair)
        require(_now(cur) < deadline)
    return pair, _events(raw)


@review._private(_DENIED)
def recover_original():
    """Private operator only. Recover a lost signing response, never retry signing."""
    host, pin = _bound()
    if _passkey(pin):
        # The archive is the transaction log of the original browser response.
        # No provider or browser lookup can recreate a missing assertion.
        _pending(host, pin)
        return
    pair = host._pair()
    with db.locked(host.store) as cur:
        host._live(cur, pair)
        _predecessor(cur, pending=True)
        facts = _facts(pin)
        _standing(cur, pin, facts)
        _, operation, consumed = _intent(cur, pin, facts)
        require(consumed is not None)
    original = pin.archive.retrieve(operation)
    with db.locked(host.store) as cur:
        require(_bound()[1] is pin)
        host._live(cur, pair)
        _standing(cur, pin, facts)
        _retain(cur, pin, original, operation)


@review._private(_DENIED)
def recording_scope():
    """Return commitments alone for the existing detached two-person grant ceremony."""
    host, pin = _bound()
    _, events = _pending(host, pin)
    return c.digest(events.natural_signature), release.grant_scope(_PHASE, events)


@review._private(_DENIED)
def record():
    """Existing transition locks the predecessor, authenticates and commits once."""
    host, pin = _bound()
    pair, events = _pending(host, pin)
    return release.transition(host.store, pair, pin.packet, phase=_PHASE, events=events)


@review._private(_DENIED)
def read_original():
    """In-process only. Never return this from an HTTP handler or write it to logs."""
    host, pin = _bound()
    pair, events = _pending(host, pin)
    purpose, scope = release.grant_scope(_PHASE, events)
    with release._access(host.store, pair, purpose, scope) as (cur, grant):
        require(release._position(cur, release._chain(1, events)) >= 2)
        release._authenticate(pin.packet, release._verify(pin.packet), events, 1)
        cur.execute("INSERT INTO nico_review_natural_reads (receipt,grant_id) VALUES (%s,%s)",
                    (scope, grant[0]))
    return events.natural_signature
