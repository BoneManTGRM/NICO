"""Private verification only. A verified signature never starts work or consumes a grant."""
from hashlib import sha256
import json
import re
import time

from .intake_binding import bind_verified_intake
from .run_identity import new_requester_run_id

# Separately enrolled public verification material. No signer or default trust source.
_ROOT_AUTHORITY = None
_GENERATION_SHA256 = None
_AUTHORIZED_EDITION = None
_CATALOG_SHA256 = None


def _hex(value, length=64):
    return (type(value) is str and re.fullmatch("[0-9a-f]{%d}" % length, value)
            is not None and value != "0" * length)


def _canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":")).encode("ascii")


def inspect_root(raw, signature, *, standing, commit, full_name, consent, terms_revision,
                 automatic, locale, session_commitment, challenge):
    """Compare to independently refreshed Standing and server-held session challenge.

    Only the commitment and the prospective ID may cross this interface. Consumers
    must still require atomic, external consumption before admitting that ID.
    """
    try:
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

        if not (type(_ROOT_AUTHORITY) is bytes and len(_ROOT_AUTHORITY) == 32
                and _hex(_GENERATION_SHA256) and _hex(_CATALOG_SHA256)
                and _hex(_AUTHORIZED_EDITION, 40) and _hex(commit, 40)
                and _hex(challenge) and _hex(session_commitment)
                and challenge != session_commitment and consent is True
                and type(automatic) is bool and locale in ("en", "es-MX")
                and type(raw) is bytes and len(raw) <= 2048 and type(signature) is bytes):
            raise ValueError
        Ed25519PublicKey.from_public_bytes(_ROOT_AUTHORITY).verify(
            signature, b"nico.ordinary.root.v2\0" + raw)
        obj = json.loads(raw)
        issued, expires, admission = obj["issued"], obj["expires"], obj["admission"]
        if not (type(issued) is type(expires) is int and _hex(admission)
                and admission not in (challenge, session_commitment)
                and issued <= time.time() < expires <= issued + 300):
            raise ValueError
        episode, predecessor = obj["episode"], obj["predecessor"]
        if not (_hex(episode) and episode not in (admission, challenge, session_commitment)
                and (predecessor == "first" or _hex(predecessor))):
            raise ValueError
        # Admission is assigned independently once per new consent, unchanged
        # across an authorized continuation. A browser-supplied ID is never used.
        key = sha256(b"nico.ordinary.run.v2\0" + bytes.fromhex(_GENERATION_SHA256 + admission + episode))
        run_id = new_requester_run_id(key.digest())
        identity = bind_verified_intake(
            run_id, authority=standing, source_commit=commit, full_name=full_name,
            permission_attested=consent, terms_revision=terms_revision, automatic=automatic)
        packet = dict(generation=_GENERATION_SHA256, catalog=_CATALOG_SHA256,
                      edition=_AUTHORIZED_EDITION, commit=commit, locale=locale,
                      intent=identity.request_sha256, session=session_commitment,
                      challenge=challenge, admission=admission, run_id=run_id,
                      issued=issued, expires=expires, episode=episode, predecessor=predecessor)
        if raw != _canonical(packet):
            raise ValueError
        return {"root_sha256": sha256(raw).hexdigest(), "candidate_run_id": run_id,
                "consumed": False, "admitted": False}
    except Exception:
        raise ValueError("partition_root_unverified") from None
