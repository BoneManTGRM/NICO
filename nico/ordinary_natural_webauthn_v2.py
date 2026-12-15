"""Narrow passkey wire profile. The caller supplies all expected bindings.

None attestation yields only a candidate key. It cannot establish possession,
platform provenance, identity or standing. The caller owns challenge issuance,
single use, authorization and atomic counter advancement.
"""
from base64 import b64decode, urlsafe_b64encode
import re
from urllib.parse import urlsplit

from nico.declared_python_comparison_v2 import document


def b64(raw: bytes) -> str:
    return urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


def _check(ok):
    if not ok:
        raise ValueError("invalid_passkey_response")


def _decode(value):
    _check(type(value) is str and value)
    raw = b64decode(value + "=" * (-len(value) % 4), altchars=b"-_", validate=True)
    _check(b64(raw) == value)
    return raw


def _parse(raw, origin, challenge, ceremony, fields):
    host = urlsplit(origin).hostname
    _check(host and origin == "https://" + host and len(host) <= 253
           and all(re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                   for label in host.split(".")))
    _check(type(challenge) is bytes and challenge)
    data = document(raw)
    _check(data.keys() == {"id", "rawId", "type", "response"}
           and data["type"] == "public-key" and data["id"] == data["rawId"])
    identifier = _decode(data["rawId"])
    _check(len(identifier) <= 1023)
    response = data["response"]
    _check(response.keys() == fields | {"clientDataJSON"})
    client = document(_decode(response["clientDataJSON"]))
    _check(client.pop("crossOrigin", False) is False and client == {
        "type": ceremony, "origin": origin, "challenge": b64(challenge),
    })
    return host, data, identifier, response


def _es256(key):
    import cbor2
    from webauthn.helpers.decode_credential_public_key import decode_credential_public_key
    from webauthn.helpers.decoded_public_key_to_cryptography import decoded_public_key_to_cryptography

    cose = cbor2.loads(key)
    _check(cose.keys() == {1, 3, -1, -2, -3}
           and all(type(label) is int for label in cose)
           and all(type(cose[label]) is int and cose[label] == value
                   for label, value in ((1, 2), (3, -7), (-1, 1)))
           and all(type(cose[i]) is bytes and len(cose[i]) == 32 for i in (-2, -3))
           and cbor2.dumps(cose, canonical=True) == key)
    # Validate the P-256 point even though none attestation has no signature.
    decoded_public_key_to_cryptography(decode_credential_public_key(key))


def enrollment(raw: bytes, *, origin: str, challenge: bytes) -> tuple[bytes, bytes, int]:
    try:
        import cbor2
        from webauthn import verify_registration_response
        from webauthn.helpers.cose import COSEAlgorithmIdentifier

        host, data, identifier, response = _parse(
            raw, origin, challenge, "webauthn.create", {"attestationObject"})
        encoded = _decode(response["attestationObject"])
        obj = cbor2.loads(encoded)
        _check(obj.keys() == {"fmt", "attStmt", "authData"} and obj["fmt"] == "none"
               and obj["attStmt"] == {} and cbor2.dumps(obj) == encoded)
        auth = obj["authData"]
        # Require presence and verification, attested data and no extensions.
        # Fixed authenticator header, AAGUID, two-byte ID length, ID, COSE key.
        _check(type(auth) is bytes and auth[32] & 0xC5 == 0x45
               and auth[53:55] == len(identifier).to_bytes(2, "big")
               and auth[55:55 + len(identifier)] == identifier)
        key = auth[55 + len(identifier):]
        _es256(key)
        result = verify_registration_response(
            credential=data, expected_origin=origin, expected_rp_id=host,
            expected_challenge=challenge, require_user_verification=True,
            supported_pub_key_algs=[COSEAlgorithmIdentifier.ECDSA_SHA_256],
        )
        _check(result.credential_id == identifier and result.credential_public_key == key)
        return identifier, key, result.sign_count
    except Exception:
        raise ValueError("invalid_passkey_response") from None


def assertion(raw: bytes, *, origin: str, challenge: bytes, credential_id: bytes,
              key: bytes, user_handle: bytes, counter: int) -> int:
    try:
        from webauthn import verify_authentication_response

        host, data, identifier, response = _parse(
            raw, origin, challenge, "webauthn.get", {"authenticatorData", "signature", "userHandle"})
        _check(identifier == credential_id and type(counter) is int and 0 <= counter < 2**32)
        # A credential selected via allowCredentials can return a null handle.
        _check(response["userHandle"] is None or _decode(response["userHandle"]) == user_handle)
        auth = _decode(response["authenticatorData"])
        # Require presence and verification, no attested data or extensions.
        _check(len(auth) == 37 and auth[32] & 0xC5 == 0x05)
        _decode(response["signature"])
        _es256(key)
        result = verify_authentication_response(
            credential=data, expected_origin=origin, expected_rp_id=host,
            expected_challenge=challenge, require_user_verification=True,
            credential_public_key=key, credential_current_sign_count=counter,
        )
        # WebAuthn allows zero -> zero when the authenticator has no counter.
        _check(result.credential_id == identifier
               and (result.new_sign_count > counter or result.new_sign_count == counter == 0))
        return result.new_sign_count
    except Exception:
        raise ValueError("invalid_passkey_response") from None
