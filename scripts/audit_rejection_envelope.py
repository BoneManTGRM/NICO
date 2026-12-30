"""Private rejection metadata only. No general-purpose encryption interface."""
import base64
import hashlib
import json
import os
import re

from cryptography import __version__
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

# Only for a separately approved ordinary qualification on this protected ref.
PUBLIC_PEM = b"""-----BEGIN PUBLIC KEY-----
MIIBojANBgkqhkiG9w0BAQEFAAOCAY8AMIIBigKCAYEAldvOlEPlDL0UqUbJn7F0
/u5K2YVcgFlqs0nIjUTRSavCI4h7fkfhMUl4XFY4IAG5odYSfa8HdQ8awyaJMpig
hnz5fDEBW3LJ02YKTnwaa19AorvXOdIQEdsuTRU46D8KgtDcpgHgPlh9lTc60wKA
hVzfwVvD3DG+7hMszhCwIOI9H6LGyO8Xeh0Mts/vFVna6CECVDMV7e9bBRmrcRwz
QpgiBZjYhhM9AGgg4ftyHQBD3OVaGtMzRKj11w45qm9YhxHeMRfufrEyqHJB+cGJ
9/ejlDDF2lVz8eKRkQMvENJvfZLMsLNmhiNgp7AweGO6SkcWLBW+1stNnc9RpBNO
uN5K159OCQnZ7bFBptTAZwookO8fLClK1FJoCEApoACW0bQ+9x/6EclcSePcCHwQ
kaJyo2lyFU1S5qeCSzhDAyjynGaSeUJ7qwWMhwQFRVDUP6MFwH6iOSOm2jid49pA
3JLbj2s60KTrYtdDQINvsjBDpv79MPwU7wMZW9NGKApvAgMBAAE=
-----END PUBLIC KEY-----
"""
APPROVED_REF = "refs/heads/qualification/audit-rejection-receipt-647aa178"
KID = "53d0d42c2415fb9f094932de02e3ed25762fce1d527e1e1b42a3fd0a4bff951f"
PEM_SHA = "f99f577c4ec3c83db8b2420850b243dc16f5379e2e8cde8d541a4c2a19aa14ca"
WORKFLOW = "BoneManTGRM/NICO/.github/workflows/security-audit.yml"


def require(ok):
    if not ok:
        raise ValueError


def b64(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def seal(tool, locations):
    env = os.environ
    require(__version__ == "51.0.1" and PUBLIC_PEM and APPROVED_REF.startswith("refs/heads/"))
    require(env["GITHUB_REPOSITORY_ID"] == "1282576027" and env["GITHUB_REPOSITORY"] == "BoneManTGRM/NICO"
            and env["GITHUB_ACTIONS"] == "true" and env["GITHUB_JOB"] == "audit-evidence"
            and env["GITHUB_WORKFLOW_REF"] == WORKFLOW + "@" + APPROVED_REF
            and env["GITHUB_REF"] == APPROVED_REF and env["GITHUB_REF_PROTECTED"] == "true"
            and env["GITHUB_EVENT_NAME"] == "workflow_dispatch" and env["GITHUB_ACTOR_ID"] == "235159333"
            and env["GITHUB_RUN_ATTEMPT"] == "1" and re.fullmatch("[1-9][0-9]{0,19}", env["GITHUB_RUN_ID"]))
    require(env["GITHUB_WORKFLOW_SHA"] == env["GITHUB_SHA"]
            and all(re.fullmatch("[a-f0-9]{40}", env[k]) for k in ("GITHUB_SHA", "NICO_AUDIT_TREE"))
            and tool["status"] == "completed" and 0 < len(locations) == tool["blocking"] <= 64
            and re.fullmatch("[a-f0-9]{64}", tool["summary_artifact_hash"])
            and tool["summary_artifact_hash"] == env["NICO_CAPTURE_SUMMARY"])
    require(hashlib.sha256(PUBLIC_PEM).hexdigest() == PEM_SHA)
    key = serialization.load_pem_public_key(PUBLIC_PEM)
    require(isinstance(key, rsa.RSAPublicKey) and key.key_size == 3072)
    der = key.public_bytes(serialization.Encoding.DER, serialization.PublicFormat.SubjectPublicKeyInfo)
    require(hashlib.sha256(der).hexdigest() == KID)

    # Never serialize a scanner record. Repeated tuples retain multiplicity.
    rows = []
    for commit, path, line, detector, verified, disposition in locations:
        require(re.fullmatch("[0-9a-f]{40}", commit) and 0 < len(path) <= 4096
                and type(line) is int and 0 < line < 2**31
                and (detector is None or type(detector) is int and 0 <= detector < 2**31)
                and type(verified) is bool
                and disposition == ("blocking_verified_secret" if verified else "blocking_unverified_non_fixture"))
        path_id = b64(hashlib.sha256(b"nico-path-v1\0" + path.encode()).digest()).decode("ascii")
        rows.append([commit, path_id, line, detector, verified, "V" if verified else "U"])
    body = canonical(rows)
    require(len(body) <= 9216)

    # RFC 7516 compact JWE. The protected header contains only job-wide bindings.
    scope = dict(ref=APPROVED_REF, actor_id=235159333, workflow=WORKFLOW, workflow_sha=env["GITHUB_WORKFLOW_SHA"], job="audit-evidence",
                 repository_id=1282576027, event=env["GITHUB_EVENT_NAME"], head=env["GITHUB_SHA"],
                 tree=env["NICO_AUDIT_TREE"], run=env["GITHUB_RUN_ID"], attempt="1",
                 summary_sha256=tool["summary_artifact_hash"], blocked=len(rows), release=False)
    aad = b64(canonical(dict(alg="RSA-OAEP-256", enc="A256GCM", kid=KID, nico_rejection_v2=scope)))
    cek, iv = AESGCM.generate_key(bit_length=256), os.urandom(12)
    wrapped = key.encrypt(cek, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),
                                             algorithm=hashes.SHA256(), label=None))
    sealed = AESGCM(cek).encrypt(iv, body.ljust(9216, b" "), aad)
    return b".".join((aad, b64(wrapped), b64(iv), b64(sealed[:-16]), b64(sealed[-16:]))).decode("ascii")
