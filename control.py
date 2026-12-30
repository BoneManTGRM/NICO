"""Prospective public NICO ref scope only. Never run application checkout code."""
import json, hashlib, os, re, shutil, subprocess, sys, tempfile
from pathlib import Path

ENV = os.environ
IMAGE = "python@sha256:451ded09f0f625f8e484ce55d0652460361878e613687bd20609d83e1f3d888e"
REF = "refs/heads/qualification/trufflehog-evidence-01"
BASE = "0f96e0a9cbe028d494477b3d022f022ba313772f"
TREE = "b1fbe877b429ef92178725b64514b53a49a7a288"
MAIN = "9f62349d8ba5375e031baea4e2ffa3d40aae4000"
PINS = {
    "security_audit_gate.py": "e35be08aab61ee5abc7bad8b5fa80a03764db542",
    "security_source_dispositions.py": "a243a8801a4820602bc578354e9e9a862dff374d",
    "sanitize_security_audit_trufflehog.py": "04396319050b9fe0397cfb7a7b8da95fc1be18f4",
    "install_hosted_scanner_binaries.py": "c13d5963be768bb948cc0af59814e36edb850f09",
    "audit_rejection_envelope.py": "07a018b676419f3d2ca7f847114a62d53e05016c",
}


def need(ok):
    if not ok:
        raise ValueError


def run(*args, data=None):
    return subprocess.run(args, input=data, check=True, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, timeout=1200).stdout


def git(*args, data=None):
    return run("git", "--no-replace-objects", *args, data=data)


def scope(raw):
    rows = {}
    need(0 < len(raw) <= 8388608)
    for line in raw.splitlines():
        oid, ref = line.split(b"\t")
        need(re.fullmatch(b"[0-9a-f]{40}", oid) and ref not in rows and len(ref) <= 1024)
        need(ref.startswith((b"refs/heads/", b"refs/tags/", b"refs/pull/")))
        rows[ref] = oid
    need(0 < len(rows) <= 20000)
    need(rows[REF.encode()] == ENV["GITHUB_SHA"].encode() and rows[b"refs/heads/main"] == MAIN.encode())
    need(BASE.encode() in rows.values())
    body = b"".join(rows[k]+b"\t"+k+b"\n" for k in sorted(rows))
    need(hashlib.sha256(body).hexdigest() == ENV["EXPECTED"])
    return rows


def remote():
    return scope(git("ls-remote", "--refs", "origin", "refs/heads/*", "refs/tags/*", "refs/pull/*"))


def observe(tmp):
    head = ENV["GITHUB_SHA"]
    need(ENV["GITHUB_REPOSITORY"] == "BoneManTGRM/NICO" and ENV["GITHUB_REPOSITORY_ID"] == "1282576027"
         and ENV["GITHUB_EVENT_NAME"] == "workflow_dispatch" and ENV["GITHUB_WORKFLOW_SHA"] == head
         and ENV["GITHUB_WORKFLOW_REF"] == "BoneManTGRM/NICO/.github/workflows/security-audit.yml@" + REF
         and ENV["GITHUB_REF"] == REF and ENV["GITHUB_REF_PROTECTED"] == "true"
         and ENV["GITHUB_ACTOR_ID"] == "235159333" and ENV["GITHUB_RUN_ATTEMPT"] == "1"
         and re.fullmatch("[1-9][0-9]{0,19}", ENV["GITHUB_RUN_ID"])
         and re.fullmatch("[a-f0-9]{64}", ENV["EXPECTED"]))
    need(git("remote", "get-url", "origin").strip() in
         (b"https://github.com/BoneManTGRM/NICO", b"https://github.com/BoneManTGRM/NICO.git"))
    need(git("rev-parse", "HEAD").strip().decode() == head)
    rows = remote()
    more = ["--unshallow"] if git("rev-parse", "--is-shallow-repository").strip() == b"true" else []
    git("fetch", "--atomic", "--no-tags", "--no-recurse-submodules", *more, "origin",
        *["+refs/"+k+"/*:refs/observed/"+k+"/*" for k in ("heads", "tags", "pull")])
    local = git("for-each-ref", "--format=%(objectname)%09%(refname)", "refs/observed/")
    need(scope(local.replace(b"\trefs/observed/", b"\trefs/")) == rows)
    need(git("rev-parse", "--is-shallow-repository").strip() == b"false")
    need(git("rev-list", "--parents", "-1", head).split() == [head.encode(), BASE.encode()])
    need(git("ls-tree", "-rz", "--name-only", head).split(b"\0") == [
        b".github/workflows/security-audit.yml", b"control.py", b"crypto.lock", b"private.py", b""])
    need(git("rev-parse", BASE+"^{tree}").strip().decode() == TREE)
    tree = git("rev-parse", "HEAD^{tree}").strip().decode()
    code, history, tools, out = (tmp/x for x in ("code", "history", "tools", "out"))
    for folder in (code, history, tools, out):
        folder.mkdir()
    for name, oid in PINS.items():
        need(git("rev-parse", BASE+":scripts/"+name).strip().decode() == oid)
        (code/name).write_bytes(git("cat-file", "blob", oid))
    for name in ("private.py", "crypto.lock"):
        (code/name).write_bytes(git("show", "HEAD:"+name))
    # All advertised commit ancestry including pull heads and peeled tag tips.
    # Fresh git metadata only. Do not mount actions checkout, config or auth.
    git("init", "--quiet", "--initial-branch=main", str(history))
    obj = Path(".git/objects")
    need(not (obj/"info/alternates").exists() and not list((obj/"pack").glob("*.promisor")))
    shutil.copytree(obj, history/".git/objects", dirs_exist_ok=True)
    raw = b"".join(o+b"^{commit}\n" for o in sorted(set(rows.values())))
    tips = git("cat-file", "--batch-check=%(objectname)", data=raw).splitlines()
    need(len(tips) == len(set(rows.values())) and all(re.fullmatch(b"[a-f0-9]{40}", x) for x in tips))
    roots = sorted(set(tips))
    updates = b"create refs/heads/main "+MAIN.encode()+b"\n"
    updates += b"".join(b"create refs/heads/t-"+x+b" "+x+b"\n" for x in roots if x != MAIN.encode())
    git("-C", str(history), "update-ref", "--stdin", data=updates)
    git("-C", str(history), "fsck", "--full", "--no-dangling", "--no-reflogs")
    need(sorted(git("-C", str(history), "for-each-ref", "--format=%(objectname)").splitlines()) == roots)
    graph = sorted(git("-C",str(history),"rev-list","--all").splitlines())
    need(0 < len(graph) <= 500000 and len(set(graph)) == len(graph))
    need(all(re.fullmatch(b"[0-9a-f]{40}", x) for x in graph))
    graph_hash = hashlib.sha256(b"".join(x+b"\n" for x in graph)).hexdigest()
    user = str(os.getuid())+":"+str(os.getgid())
    need(os.getuid() != 0)
    args = ["docker","run","--rm","--user",user,"--cap-drop=ALL","--security-opt=no-new-privileges",
            "-v",str(code)+":/code:ro","-e","HOME=/tmp"]
    run(*args, "-v",str(tools)+":/tools",IMAGE,"python","-IB","/code/private.py","prepare")
    run(*args,"--pull=never","--network=none","--read-only","--ulimit","core=0",
        "--tmpfs","/tmp:rw,nosuid,nodev,size=2g","--shm-size=256m",
        "-v",str(tools)+":/tools:ro","-v",str(history)+":/history:ro","-v",str(out)+":/out",
        IMAGE,"python","-IB","/code/private.py","observe",head,tree,ENV["GITHUB_RUN_ID"],
        ENV["EXPECTED"],str(len(rows)),str(len(roots)),graph_hash)
    need(remote() == rows)
    token = (out/"receipt.jwe").read_bytes()
    need(0 < len(token) <= 65536 and re.fullmatch(rb"[A-Za-z0-9_-]+(?:[.][A-Za-z0-9_-]+){4}",token))
    meta = json.loads((out/"summary").read_bytes())
    digest = meta["summary"]
    need(re.fullmatch("[0-9a-f]{64}", digest))
    need(meta["graph"]==graph_hash and type(meta["total"]) is int and type(meta["blocked"]) is int
         and 177<=meta["total"]<=8192 and 0<=meta["blocked"]<=64)
    return token,digest,len(rows),len(roots),meta["total"],meta["blocked"],graph_hash


if __name__ == "__main__":
    try:
        with tempfile.TemporaryDirectory() as work:
            token,digest,n,m,total,blocked,graph = observe(Path(work))
        receipt = Path(ENV["RUNNER_TEMP"])/"nico-th01"
        receipt.mkdir(mode=0o700)
        with (receipt/"receipt.jwe").open("xb") as stream:
            stream.write(token)
        print("NICO_TH01", ENV["EXPECTED"], n, m, graph, total, blocked, digest, hashlib.sha256(token).hexdigest(), "release=false")
        with open(ENV["GITHUB_OUTPUT"],"a") as stream:
            stream.write("ready=true\n")
    except Exception:
        print("NICO_TH01 STOP release=false")
        sys.exit(1)
