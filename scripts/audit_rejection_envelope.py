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
APPROVED_REF = "refs/heads/qualification/ordinary-provenance-0d96547e"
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

    require(env["NICO_APPROVED_HEAD"] == env["GITHUB_SHA"])
    before = env["NICO_CAPTURE_SCOPE"]
    require(re.fullmatch("[a-f0-9]{64}",before) and before == snapshot())
    require(len(locations) <= tool["finding_count"] <= 8192)
    rows = projection(locations)
    require(snapshot() == before)
    body = canonical(rows)
    require(len(body) <= 32768)

    # RFC 7516 compact JWE. The protected header contains only job-wide bindings.
    scope = dict(ref=APPROVED_REF, actor_id=235159333, workflow=WORKFLOW, workflow_sha=env["GITHUB_WORKFLOW_SHA"], job="audit-evidence",
                 repository_id=1282576027, event=env["GITHUB_EVENT_NAME"], head=env["GITHUB_SHA"],
                 tree=env["NICO_AUDIT_TREE"], run=env["GITHUB_RUN_ID"], attempt="1",
                 scanner=BINARY, version="3.95.0", checkout=before, total=tool["finding_count"],
                 summary_sha256=tool["summary_artifact_hash"], blocked=len(rows), release=False)
    aad = b64(canonical(dict(alg="RSA-OAEP-256", enc="A256GCM", kid=KID, nico_ordinary_provenance_v3=scope)))
    cek, iv = AESGCM.generate_key(bit_length=256), os.urandom(12)
    wrapped = key.encrypt(cek, padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),
                                             algorithm=hashes.SHA256(), label=None))
    sealed = AESGCM(cek).encrypt(iv, body.ljust(32768, b" "), aad)
    return b".".join((aad, b64(wrapped), b64(iv), b64(sealed[:-16]), b64(sealed[-16:]))).decode("ascii")


BINARY = "379a9a7c66ec0494c0ce4b00dfdfe5173e3f9138fc2adf2efca6d6930c79c749"


def git(*args):
    # Only fixed verbs, validated object IDs and constant arguments. No
    # pathspec, checkout, content filter, blob read, remote or user config.
    import subprocess
    root = "/__w/NICO/NICO"
    require(os.getcwd() == root)
    env = dict(PATH="/usr/bin:/bin", HOME="/nonexistent", LC_ALL="C",
               GIT_NO_REPLACE_OBJECTS="1", GIT_NO_LAZY_FETCH="1",
               GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_GLOBAL="/dev/null",
               GIT_ALLOW_PROTOCOL="", GIT_TERMINAL_PROMPT="0")
    data = subprocess.check_output(["/usr/bin/git", "-c", "safe.directory="+root, *args],
        stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env, timeout=10)
    require(len(data) <= 8388608)
    return data


def snapshot():
    import shutil
    from pathlib import Path
    env = os.environ
    exe = Path(env["RUNNER_TEMP"])/"nico-scanners"/"trufflehog"
    require(shutil.which("trufflehog") == str(exe) and exe.resolve(strict=True) == exe)
    h = hashlib.sha256()
    with exe.open("rb") as stream:
        for block in iter(lambda: stream.read(131072), b""):
            h.update(block)
    require(h.hexdigest() == BINARY and git("rev-parse","--is-shallow-repository") == b"false\n")
    require(git("rev-parse","HEAD").strip().decode("ascii") == env["GITHUB_SHA"])
    tree = git("rev-parse","HEAD^{tree}").strip().decode("ascii")
    require(tree == env["NICO_AUDIT_TREE"] and not Path(".git/info/grafts").exists())
    refs = git("for-each-ref","--sort=refname","--format=%(objectname) %(refname)")
    require(refs and b" refs/replace/" not in refs)
    return hashlib.sha256(canonical(["nico.scope.3",env["GITHUB_SHA"],tree,
        BINARY,len(refs.splitlines()),hashlib.sha256(refs).hexdigest()])).hexdigest()


def object_at(tree, path):
    # Resolve byte-exact components without passing a path to Git. Only
    # regular tracked blobs qualify. A deleted path is distinct from an error.
    parts = path.encode("utf-8").split(b"/")
    require(0 < len(parts) <= 64 and all(p not in (b"", b".", b"..") for p in parts))
    for depth, part in enumerate(parts, 1):
        listing = git("ls-tree","-z",tree)
        require(not listing or listing.endswith(b"\0"))
        hits = [v.partition(b"\t")[0] for v in listing.split(b"\0")
                if v.partition(b"\t")[2] == part]
        if not hits:
            return None
        record, = hits
        mode, kind, oid = record.split()
        require(re.fullmatch(rb"[0-9a-f]{40}",oid))
        tree = oid.decode("ascii")
        if depth < len(parts):
            require((mode,kind) == (b"040000",b"tree"))
        else:
            require(kind == b"blob" and mode in (b"100644",b"100755"))
            require(git("cat-file","-t",tree) == b"blob\n")
            return tree


def join(commit, path):
    require(git("for-each-ref","--contains="+commit,"--count=1","--format=%(objectname)").strip())
    tree = git("rev-parse",commit+"^{tree}").strip().decode("ascii")
    require(re.fullmatch("[a-f0-9]{40}",tree))
    parents = git("rev-list","--parents","-n","1",commit).decode("ascii").split()
    require(parents[0] == commit and all(re.fullmatch("[a-f0-9]{40}",x) for x in parents))
    blob = object_at(tree,path)
    if len(parents)>2 or blob is None:
        return [tree,blob,None,None,None,"unresolved"]
    parent = prior = old = None
    if len(parents)==2:
        parent = parents[1]
        prior = git("rev-parse",parent+"^{tree}").strip().decode("ascii")
        require(re.fullmatch("[a-f0-9]{40}",prior))
        old = object_at(prior,path)
    return [tree,blob,parent,prior,old,"changed" if old and old!=blob else
            "unresolved" if old else "added"]


def projection(locations):
    result, cache = [], {}
    for ordinal, commit, path, detector, verified, disposition in locations:
        require(type(ordinal) is int and 1 <= ordinal <= 8192
                and (not result or ordinal > result[-1][0]))
        require(type(verified) is bool and disposition ==
                ("blocking_verified_secret" if verified else "blocking_unverified_non_fixture"))
        valid = (type(commit) is str and re.fullmatch("[0-9a-f]{40}",commit)
                 and type(path) is str and 0 < len(path) <= 4096 and "\0" not in path
                 and type(detector) is int and 0 <= detector < 2**31)
        if not valid:
            result.append([ordinal,verified,None,None,None,[None]*5+["unresolved"]])
            continue
        if (commit,path) not in cache:
            cache[commit,path] = join(commit,path)
        opaque = b64(hashlib.sha256(b"nico-path-v1\0"+path.encode()).digest()).decode("ascii")
        result.append([ordinal,verified,detector,commit,opaque,cache[commit,path]])
    return result
