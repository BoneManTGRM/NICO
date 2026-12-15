"""One private, in-process enrollment. No HTTP, OAuth, signing or store setup.

Use the specialist session for permission only. A separate proof of possession
by an independently identified person binds that permission to this challenge.
No existing Ordinary identity/key bindings have been approved.
"""
from collections.abc import Callable
from contextlib import AbstractContextManager, contextmanager
from dataclasses import asdict, dataclass, field, replace
from datetime import UTC, datetime
from hashlib import sha256
import hmac
import os
from pathlib import Path
import secrets
import stat
from threading import Event, Lock
from time import monotonic

from nico.admin_security import require_comprehensive_operator
from nico.comprehensive_run_store import ComprehensiveRunStore
from nico.exact_source_python_measurement_v1 import RunBinding
from nico.ordinary_architecture_approval import _digest as valid_digest
from nico.ordinary_architecture_review_export import _require
from nico.ordinary_continuity_review_v1 import ContinuityAccess
from nico.ordinary_continuity_witness_v1 import SPECIALISTS
from nico import ordinary_direct_policy_v1 as direct
from nico.source_function_witness_v1 import STORE_STATE_KEY
from nico.specialist_access_v1 import SPECIALIST_SCOPE, validate_specialist_session
from scripts import ordinary_conformance_display_v1 as display
from scripts import ordinary_reviewer_binding_v1 as binding
from scripts.ordinary_architecture_review import _ROOT, _encode
from scripts.ordinary_reviewer_standing_reader_v1 import PrivateReviewerStanding, host_standing_reader


# Release-owned, separately authenticated principal/key pairs only. Neither
# the signed case nor the process environment may nominate a principal/key.
@dataclass(frozen=True, slots=True, repr=False)
class CurrentAuthorization:
    """One uncached, atomic read of both named sessions and the exact grant.

    The release-owned authority must resolve immutable person IDs independently
    of the token, check both logins against logout and revocation, verify the
    unique reviewer-to-operator binding and read both current permissions.
    Return None on ambiguity, partial results or unavailable state. Never echo
    the proposed scope as authority or attach a nonce to cached standing.
    """
    standing: PrivateReviewerStanding
    owner_authority: str
    reviewer_authority: str
    owner_active: bool
    reviewer_active: bool
    purpose: str
    scope_sha256: str
    nonce: bytes
    checked_at: datetime

    def __reduce_ex__(self, protocol):
        raise TypeError("private_review_authorization_not_serializable")


@dataclass(frozen=True, slots=True, repr=False)
class _Custodians:
    owner: str
    owner_key: bytes
    reviewer: str
    reviewer_key: bytes
    authority: str
    session_issuer: str
    owner_authority: str
    issuer_key: bytes
    # Installed by a separately authorized release, never via app data or a caller.
    # Arguments are token digest, purpose, scope digest and per-read nonce.
    read_current: Callable[[bytes, str, str, bytes], CurrentAuthorization | None]
    # Host transaction shared with logout, role updates and the study outbox.
    # Its reads see current state after lock acquisition. Exceptions roll back.
    transaction: Callable[[], AbstractContextManager]
    direct_policy: direct.SignedPolicy | None = None


_CUSTODIANS: _Custodians | None = None
_ACTIVE = Path("/run/nico/ordinary-review/active.sig")
_ENABLED = "NICO_PRIVATE_ORDINARY_REVIEW_ENABLED"
_FREEZE = "nico.ordinary-conformance-freeze.v1"
_ORIGIN = "nico.ordinary-specialist-origin-export.v1"


def _trust():
    pins = _CUSTODIANS
    _require(os.getenv(_ENABLED) == "1" and type(pins) is _Custodians
             and binding._identifier(pins.owner) and binding._identifier(pins.reviewer)
             and pins.owner.casefold() != pins.reviewer.casefold()
             and pins.authority in (*SPECIALISTS, "nico_admin")
             and pins.owner_authority in (*SPECIALISTS, "nico_admin")
             and binding._identifier(pins.session_issuer) and callable(pins.read_current)
             and callable(pins.transaction)
             and len({pins.owner_key, pins.reviewer_key, pins.issuer_key}) == 3
             and all(type(k) is bytes and len(k) == 32 and any(k)
                     for k in (pins.owner_key, pins.reviewer_key, pins.issuer_key)))
    return pins


def _store(app):
    state = app.state
    store = state.comprehensive_api_controller._service._store
    runtime = state.comprehensive_runtime
    _require(type(store) is ComprehensiveRunStore and store._dialect == "postgres"
             and getattr(state, STORE_STATE_KEY, None) is store and runtime.get("configured") is True
             and runtime.get("persistence_adapter") == "postgres"
             and runtime.get("survives_container_replacement_verified") is True
             and getattr(state, "requester_pilot_scope", None) is None)
    return store


def private_review_preflight(app):
    """Return a local configuration status without credentials or a case read.

    Private custodian only. Never mount as an HTTP handler. This cannot
    establish named session standing, certify independence or grant access.
    """
    if os.getenv(_ENABLED) != "1":
        return "disabled"
    if _CUSTODIANS is None:
        return "named_custody_not_configured"
    try:
        custody = _trust()
    except (PermissionError, AttributeError, TypeError, ValueError):
        return "named_custody_not_verified"
    try:
        # Construct the verifier only. Never read a standing file during preflight.
        host_standing_reader(issuer=custody.session_issuer, verification_key=custody.issuer_key)
    except Exception:
        return "standing_signature_verifier_unavailable"
    try:
        _store(app)
    except (PermissionError, AttributeError, TypeError, ValueError):
        return "protected_store_not_verified"
    try:
        pins = {path: sha256((_ROOT / path).read_bytes()).hexdigest() for path in display._REQUIRED_SOURCES}
    except OSError:
        return "conformance_display_source_unreviewed"
    if not display._reviewed_sources(pins):
        return "conformance_display_source_unreviewed"
    return "case_and_live_standing_required"


def _permission(token, credential, *, owner=False):
    pins = _trust()
    _require(type(token) is str and token == token.strip() and type(credential) is str)
    payload = validate_specialist_session(token)
    allowed, operator = require_comprehensive_operator(credential)
    _require(allowed and payload is not None and payload["v"] == 2
             and payload["scope"] == SPECIALIST_SCOPE
             and operator.get("scope") == "comprehensive_review_and_delivery"
             and operator["authority"] == payload["authority"] == (pins.owner_authority if owner else pins.authority)
             and type(payload["iat"]) is int and type(payload["exp"]) is int
             and payload["iat"] <= datetime.now(UTC).timestamp() < payload["exp"])
    raw = token.encode("ascii")
    # Bind the original credential even across same-role rotation. Keep this
    # check private to the process, outside the messages sent to signers.
    proof = hmac.digest(raw, b"nico.ordinary-review.operator.v1\0" + credential.encode(), "sha256")
    return sha256(raw).digest(), proof, datetime.fromtimestamp(payload["exp"], UTC)


def _standing(pins, digest, *, scope_sha256, purpose):
    """A fresh signed file alone cannot establish logout or role standing."""
    _require(binding._identifier(purpose) and valid_digest(scope_sha256))
    signed = host_standing_reader(issuer=pins.session_issuer, verification_key=pins.issuer_key)
    nonce = secrets.token_bytes(32)
    started = monotonic()
    requested = datetime.now(UTC)
    grant = pins.read_current(digest, purpose, scope_sha256, nonce)
    # The live lookup refreshes the assertion under the revocation lock.
    # Never use yesterday's file to bootstrap the authority that writes it.
    current = signed(digest)
    _require(type(current) is PrivateReviewerStanding
             and current.owner == pins.owner and current.reviewer == pins.reviewer
             and type(grant) is CurrentAuthorization
             and binding._utc(grant.checked_at) and requested <= grant.checked_at <= datetime.now(UTC)
             and type(grant.nonce) is bytes and secrets.compare_digest(grant.nonce, nonce)
             and type(grant.standing) is PrivateReviewerStanding and grant.standing == current
             and grant.owner_active is True and grant.reviewer_active is True
             and grant.owner_authority == pins.owner_authority and grant.reviewer_authority == pins.authority
             and grant.purpose == purpose and grant.scope_sha256 == scope_sha256
             and _trust() is pins
             and 0 <= monotonic() - started < 15 and datetime.now(UTC) < current.expires_at)
    return current


def _live_pair(token, credential, *, scope_sha256: str, purpose: str) -> PrivateReviewerStanding:
    """Internal only. No caller-supplied identities, roles or resolver."""
    reason = "private_review_permission_unavailable"
    try:
        pins = _trust()
        digest, proof, expiry = _permission(token, credential)
        reason = "private_review_standing_unavailable"
        pair = _standing(pins, digest, scope_sha256=scope_sha256, purpose=purpose)
        reason = "private_review_permission_unavailable"
        _require(_permission(token, credential) == (digest, proof, expiry))
        return pair
    except Exception:
        raise PermissionError(reason) from None


@contextmanager
def _decision_boundary(pins):
    """Never turn a successful preflight into a later right to disclose.

    The host locks its authoritative records before we repeat the existing
    signed and live checks. Stage any private output in this transaction only.
    Local cancellation remains possible while the host acquires its locks.
    """
    _require(_trust() is pins)
    completed = False
    with pins.transaction() as transaction:
        _require(transaction is not None and _trust() is pins)
        yield transaction
        _require(_trust() is pins)
        completed = True
    # Never accept suppression of a failed guard by a host context manager.
    _require(completed)


def _review_scope(access):
    return sha256(_encode([access.enrollment_sha256, access.expires_at.isoformat(),
                           access.retain_until.isoformat(), access.inventory_sha256,
                           access.decisions_sha256])).hexdigest()


def _read_active(pins, messages):
    # Owner then reviewer, one atomically replaceable pair of detached
    # signatures. No filenames, identities or fields come from the file.
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    _require(_ACTIVE.resolve(strict=True) == _ACTIVE)
    fd = os.open(_ACTIVE, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        _require(stat.S_ISREG(info.st_mode) and not info.st_mode & 0o077
                 and info.st_uid in (0, os.geteuid()) and info.st_size == 128)
        raw = stream.read(129)
        _require(len(raw) == 128)
    Ed25519PublicKey.from_public_bytes(pins.owner_key).verify(raw[:64], messages["owner"])
    Ed25519PublicKey.from_public_bytes(pins.reviewer_key).verify(raw[64:], messages["reviewer"])
    current = _ACTIVE.stat(follow_symlinks=False)
    _require(os.path.samestat(info, current) and current.st_ctime_ns == info.st_ctime_ns)
    return info.st_dev, info.st_ino, info.st_ctime_ns, sha256(raw).digest()


@dataclass(frozen=True, slots=True, repr=False)
class _ReviewerAccessLifecycle:
    """One cancellation and final disclosure boundary shared by both phases."""

    closed: Event = field(default_factory=Event)
    lock: Lock = field(default_factory=Lock)

    def revoke(self):
        with self.lock:
            self.closed.set()

    def finish_preview(self, resolve, expected, *, deadline):
        # The authority reader may wait for its host. Revocation must remain
        # available while that read is in flight. Claim disclosure only after
        # the read succeeds and the shared lifecycle is still current.
        _require(not self.closed.is_set() and resolve() == expected)
        with self.lock:
            _require(not self.closed.is_set() and deadline())
            self.closed.set()


@dataclass(frozen=True, slots=True, repr=False)
class _Challenge:
    app: object
    store: ComprehensiveRunStore
    pins: _Custodians
    session_digest: bytes
    standing: PrivateReviewerStanding
    operator_proof: bytes
    opened: datetime
    access: ContinuityAccess
    draft_sha256: str
    started: float = field(default_factory=monotonic)
    nonce: str = field(default_factory=lambda: secrets.token_hex(32))
    _reveal: str = field(default=binding.PURPOSE, kw_only=True)
    _used: Lock = field(default_factory=Lock, init=False)
    _lifecycle: _ReviewerAccessLifecycle = field(default_factory=_ReviewerAccessLifecycle, kw_only=True, compare=False)

    def __reduce_ex__(self, protocol):
        raise TypeError("private_challenge_not_serializable")

    def revoke(self):
        self._lifecycle.revoke()

    def _within_window(self):
        return (self.opened <= datetime.now(UTC) < self.access.expires_at
                and 0 <= monotonic() - self.started < (self.access.expires_at - self.opened).total_seconds())

    def signing_messages(self):
        """Private bytes for independent signers. Never include either credential."""
        try:
            return self._messages()
        except Exception:
            self.revoke()
            raise PermissionError("private_review_signing_unavailable") from None

    def _messages(self):
        _require(not self._lifecycle.closed.is_set() and _trust() is self.pins and self._within_window())
        self._policy()  # Recheck the original decision, including at final disclosure.
        _require(_standing(self.pins, self.session_digest, scope_sha256=_review_scope(self.access),
                           purpose=self.purpose) == self.standing)
        _require(not self._lifecycle.closed.is_set() and self._within_window())
        data = asdict(self.access)
        for name in ("expires_at", "retain_until"):
            data[name] = data[name].isoformat()
        authority_binding = _encode([self.standing.issuer, self.standing.owner_session,
                                     self.standing.reviewer_session, self.standing.expires_at.isoformat()])
        session = sha256(b"nico.ordinary-review.session.v2\0" + self.nonce.encode("ascii")
                         + self.session_digest + authority_binding).hexdigest()
        decision = _encode({
            "session_binding": session, "draft_sha256": self.draft_sha256,
            "session_id": self.nonce, "authority": self.pins.authority,
            "owner": self.pins.owner, "purpose": self.purpose, "state": "active",
            "window_start": self.opened.isoformat(), "access": data,
        })
        return {role: b"nico.ordinary-review.v1\0" + role.encode("ascii") + b"\0" + decision
                for role in ("owner", "reviewer")}

    def _policy(self):
        access = self.access
        commitment, inventory = _commitment(self.pins, access.case_id, access.run, access.revision,
                                            access.integrity, self.draft_sha256, access.request_sha256,
                                            access.expires_at)
        _require(commitment == access.enrollment_sha256)
        return inventory

    @property
    def purpose(self):
        return _FREEZE if self.access.inventory_sha256 is None else self._reveal

    def _recheck(self, token, credential):
        _require(_store(self.app) is self.store and _trust() is self.pins)
        digest, proof, expiry = _permission(token, credential)
        _require(secrets.compare_digest(self.session_digest, digest)
                 and secrets.compare_digest(self.operator_proof, proof) and self.access.expires_at <= expiry)
        stamp = _read_active(self.pins, self.signing_messages())
        _require(not self._lifecycle.closed.is_set() and self._within_window()
                 and _permission(token, credential) == (digest, proof, expiry))
        return stamp, expiry

    def _bind(self, *, token, credential, freeze):
        _require(self._used.acquire(blocking=False) and (self.purpose == _FREEZE) is freeze)
        baseline = None

        def resolve():
            nonlocal baseline
            stamp, expiry = self._recheck(token, credential)
            session = binding.VerifiedReviewerSession(self.pins.reviewer, self.nonce, self.pins.authority,
                                                       credential, expiry)
            grant = binding.VerifiedOwnerEnrollment(self.pins.owner, self.purpose, "active",
                                                    self.opened, self.access)
            access = binding.verify(session, grant, owner=self.pins.owner, purpose=self.purpose, freeze=freeze)
            if baseline is None:
                baseline = stamp
            _require(stamp == baseline and not self._lifecycle.closed.is_set())
            return access

        return resolve, lambda: baseline


def _decision_bytes(decisions, repo):
    """Apply identical privacy and size checks on preparation and reveal."""
    _require(isinstance(decisions, Path) and decisions.is_absolute()
             and decisions.resolve(strict=True) == decisions
             and not decisions.is_relative_to(_ROOT)
             and not decisions.is_relative_to(repo.resolve(strict=True)))
    fd = os.open(decisions, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as stream:
        opened = os.fstat(fd)
        _require(stat.S_ISREG(opened.st_mode) and opened.st_nlink == 1
                 and opened.st_uid in (0, os.geteuid()) and not opened.st_mode & 0o077
                 and 0 < opened.st_size <= 128 * 1024)
        raw = stream.read(128 * 1024 + 1)
    current = decisions.stat(follow_symlinks=False)
    _require(len(raw) == opened.st_size and os.path.samestat(opened, current)
             and opened.st_ctime_ns == current.st_ctime_ns)
    return raw


@dataclass(frozen=True, slots=True, repr=False)
class _Frozen:
    challenge: _Challenge
    inventory_sha256: str
    repo: Path
    stamp: tuple
    _used: Lock = field(default_factory=Lock, init=False)

    def __reduce_ex__(self, protocol):
        raise TypeError("private_freeze_not_serializable")

    def reveal_scope(self, decisions_sha256):
        """Compute the proposed grant before a signer authorizes its exact purpose."""
        _require(valid_digest(decisions_sha256))
        return _review_scope(replace(self.challenge.access, inventory_sha256=self.inventory_sha256,
                                     decisions_sha256=decisions_sha256))

    def prepare_preview(self, *, decisions: Path, token, credential):
        return self._prepare(decisions, token, credential, binding.PURPOSE)

    def prepare_origin(self, *, decisions: Path, token, credential):
        """A separate signed purpose. A display approval cannot export evidence."""
        return self._prepare(decisions, token, credential, _ORIGIN)

    def _prepare(self, decisions, token, credential, purpose):
        reason = "private_decisions_unavailable"
        try:
            _require(self._used.acquire(blocking=False) and not self.challenge._lifecycle.closed.is_set()
                     and self.challenge.purpose == _FREEZE and isinstance(decisions, Path)
                     and not decisions.resolve().is_relative_to(_ROOT)
                     and not decisions.resolve().is_relative_to(self.repo)
                     and decisions.is_file() and not decisions.is_symlink()
                     and 0 < decisions.stat().st_size <= 128 * 1024
                     and datetime.now(UTC) < self.challenge.access.expires_at)
            _require(self.challenge._recheck(token, credential)[0] == self.stamp)
            raw = _decision_bytes(decisions, self.repo)
            access = replace(self.challenge.access, inventory_sha256=self.inventory_sha256,
                             decisions_sha256=sha256(raw).hexdigest())
            reason = "private_decision_commit_denied"
            # The active owner and reviewer approval must still be the same
            # after the bounded read, not just before opening the decisions.
            with _decision_boundary(self.challenge.pins) as transaction:
                transaction.limit(access.expires_at)
                _require(self.challenge._recheck(token, credential)[0] == self.stamp)
                _require(_live_pair(token, credential, scope_sha256=_review_scope(access),
                                    purpose=purpose) == self.challenge.standing)
                lifecycle = self.challenge._lifecycle
                with lifecycle.lock:
                    _require(not lifecycle.closed.is_set() and self.challenge._within_window())
                    return replace(self.challenge, access=access, _reveal=purpose)
        except Exception:
            self.challenge.revoke()
            raise PermissionError(reason) from None


def _commitment(pins, case_id, run, revision, integrity, draft_sha256, request_sha256, expires_at):
    inventory = direct.inventory(pins.direct_policy, pins, run, expires_at)
    metadata, _ = inventory
    return sha256(_encode([_FREEZE, pins.owner, pins.reviewer, case_id, asdict(run),
                           revision, integrity, draft_sha256, request_sha256, metadata])).hexdigest(), inventory


def _proposal(pins, case_id, run, revision, integrity, draft_sha256, request_sha256, expires_at, retain_until):
    # Stable across freeze and reveal, independent of both later digests.
    # A redirect was not witnessed by enrollment and cannot be inferred.
    commitment, _ = _commitment(pins, case_id, run, revision, integrity, draft_sha256, request_sha256, expires_at)
    return ContinuityAccess(
        reviewer=pins.reviewer, expires_at=expires_at, retain_until=retain_until,
        integrated_tree=run.snapshot_tree_sha, case_id=case_id, enrollment_sha256=commitment,
        run=run, revision=revision, integrity=integrity, request_sha256=request_sha256,
    )


def freeze_scope(*, case_id, run, revision, integrity, draft_sha256, request_sha256, expires_at, retain_until):
    """Inert signing coordinates. Enrollment independently rechecks the exact proposal."""
    return _FREEZE, _review_scope(_proposal(_trust(), case_id, run, revision, integrity, draft_sha256,
                                            request_sha256, expires_at, retain_until))


def begin_enrollment(app, *, token, credential, case_id, run, revision, integrity,
                     draft_sha256, request_sha256, expires_at, retain_until):
    """A trusted custodian proposes one exact unissued case, without reading the store.

    Even a well-formed proposal is inert until BOTH signatures verify against
    this fresh challenge. Never expose this function as a request handler.
    """
    reason = "private_review_permission_unavailable"
    try:
        pins = _trust()
        digest, proof, expiry = _permission(token, credential)
        reason = "private_review_scope_unavailable"
        opened = datetime.now(UTC)
        _require(type(run) is RunBinding and binding._identifier(case_id) and valid_digest(draft_sha256)
                 and binding._utc(expires_at) and binding._utc(retain_until)
                 and opened < expires_at <= min(expiry, opened + binding._MAX_WINDOW, retain_until))
        proposed = _proposal(pins, case_id, run, revision, integrity, draft_sha256,
                             request_sha256, expires_at, retain_until)
        access = binding._live(pins.reviewer, lambda: proposed, lambda: credential)
        reason = "private_review_standing_unavailable"
        standing = _live_pair(token, credential, scope_sha256=_review_scope(access), purpose=_FREEZE)
        _require(_trust() is pins and datetime.now(UTC) < expires_at <= standing.expires_at)
        reason = "protected_store_not_verified"
        return _Challenge(app, _store(app), pins, digest, standing, proof, opened, access, draft_sha256)
    except Exception:
        raise PermissionError(reason) from None
