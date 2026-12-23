"""Protected commissioning evidence only. Never creates or accepts a verdict."""
import json
import os
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ordinary_github_evidence_reader as reader
import ordinary_merge_verdict as policy
import ordinary_publisher_first_push as route

PATH = ".github/workflows/ordinary-mirror-1948.yml"
WID = 464258705
ARTIFACT = "nico-1948-mirror-commissioning-v1"
MERGE = "74159b83bac3ca002d8e68983c85763246f54279"


def need(ok):
    if not ok:
        raise reader.ReadbackDenied("receipt-binding")


def admission(deadline):
    return policy.MergeAdmission(
        pr=1948, head="1b65f5e4bf22903ffe883b2a54ce02e3df662af0",
        base="bb832500af802c18477fbc24eb6577930008a257", merge=MERGE,
        tree="c7d8f764d2c8e21efc83f9b1100a5febb95c2728", ref="release/ordinary-test-merge",
        workflow_id=307341347, workflow_path=".github/workflows/nico-ci.yml",
        workflow_sha256="943b4d7ad8bb49e7c631c7586120192825bb7e2f1cf0bc3eb4af846a5278649b",
        run_id=51101242975, attempt=1, job_tree_step="Require the exact Ordinary release tree",
        pr_head_ref="release/ordinary-candidate-recovery-3", check_suite_id=138063962025,
        actor_id=235159333, triggering_actor_id=235159333, expires_at_epoch=deadline)


def mirror(repo, opener, token, deadline):
    p = admission(deadline)
    need(p.valid_route() and p.landed is None and p.merge_verdict_id is None)
    rows, refresh = reader.ci_snapshot(repo, p)
    before, after, candidate, merge, workflow, run, jobs, test, checks, first, last = rows
    holds = policy.ci_holds(p, before, after, candidate, merge, workflow, run, jobs,
                            checks, first, last, test)
    need(not holds)
    artifacts = reader.refresh_ci(repo, opener, token, p, jobs, checks, last, refresh)
    return dict(phase="mirror", pr=p.pr, head=p.head, base=p.base, target=p.target,
                tree=p.tree, workflow=p.workflow_id, digest=p.workflow_sha256,
                run=p.run_id, attempt=p.attempt, suite=p.check_suite_id, artifacts=artifacts)


def origin(repo, sha, tree, run_id):
    event, = [e for e in repo("/activity", ref=route.REF, per_page=100) if e["after"] == sha]
    need(event["actor"]["id"] == route.OWNER_ID and event["actor"]["login"] == route.OWNER
         and event["activity_type"] == "push" and event["ref"] == route.REF
         and event["before"] == route.COMMISSIONING_PARENT)
    path = f"/actions/workflows/{WID}/runs"
    page = repo(path, branch=route.BRANCH, head_sha=sha, event="push", per_page=100)
    row, = reader._bounded_page(page, "workflow_runs", 1)["workflow_runs"]
    for r in (row, repo(f"/actions/runs/{run_id}"), repo(f"/actions/runs/{run_id}/attempts/1")):
        need(r["repository"]["id"] == r["head_repository"]["id"] == route.REPO_ID
             and r["actor"]["id"] == r["triggering_actor"]["id"] == route.OWNER_ID
             and r["id"] == run_id and r["run_attempt"] == 1 and r["event"] == "push"
             and r["head_sha"] == r["head_commit"]["id"] == sha and r["path"] == PATH
             and r["workflow_id"] == WID and r["head_branch"] == route.BRANCH
             and r["head_commit"]["tree_id"] == tree and r["check_suite_id"] == row["check_suite_id"])
    return row


def approval_text(sha, run):
    return f"NICO-1948 {sha} {run}/1 {MERGE} 51101242975/1 RESTORED SHADOW-ONLY"


def approval(repo, sha, run):
    rows = repo(f"/commits/{sha}/comments", per_page=100)
    matches = [r for r in rows if r["user"]["id"] == route.OWNER_ID
               and r["body"].startswith("NICO-1948 ")]
    if not matches:
        return None
    row, = matches
    need(row["commit_id"] == sha and row["user"]["login"] == route.OWNER
         and row["user"]["type"] == "User" and row["created_at"] == row["updated_at"]
         and type(row["id"]) is int and row["id"] > 0
         and row["body"] == approval_text(sha, run))
    return row["id"], row["created_at"]


def payload(sha, tree, run, suite, authorization, evidence):
    return json.dumps(dict(kind=ARTIFACT, repo=route.REPO_ID, ref=route.REF,
                           publisher=sha, tree=tree, workflow=WID, run=run, attempt=1,
                           suite=suite, authorization=authorization, evidence=evidence),
                      sort_keys=True, separators=(",", ":")).encode()


def readback(repo, opener, token, sha, tree, run, suite, auth, evidence):
    """Verify an uploaded shadow receipt. Never returns an accepting verdict."""
    page = repo(f"/actions/runs/{run}/attempts/1/jobs", per_page=100)
    jobs = reader._bounded_page(page, "jobs", 5)["jobs"]
    need({j["name"] for j in jobs} == {"relock", "readiness", "release", "record", "readback"})
    need(len({j["id"] for j in jobs}) == 5)
    for j in jobs:
        need(j["run_id"] == run and j["head_sha"] == sha and j["run_attempt"] == 1)
        if j["name"] != "readback":
            need(j["status"] == "completed" and j["conclusion"] == "success")
    job, = [j for j in jobs if j["name"] == "record"]
    page = repo(f"/actions/runs/{run}/artifacts", per_page=100)
    row, = reader._bounded_page(page, "artifacts", 1)["artifacts"]
    source = row["workflow_run"]
    need(row["name"] == ARTIFACT and row["expired"] is False
         and type(row["id"]) is int and row["id"] > 0
         and source["id"] == run and source["head_sha"] == sha
         and source["head_branch"] == route.BRANCH
         and source["repository_id"] == source["head_repository_id"] == route.REPO_ID)
    step, = [s for s in job["steps"] if s["name"] == "Retain commissioning receipt"]
    number = step["number"]
    need(type(number) is int and number > 0 and step["conclusion"] == "success"
         and step["status"] == "completed" and sum(s["number"] == number for s in job["steps"]) == 1)
    log = reader._download(opener, token, f"/actions/jobs/{job['id']}/steps/{number}/logs",
                           reader._MAX_STEP)
    reader._match_upload(log.decode("utf-8-sig"), row, run)
    with reader.ZipFile(reader.BytesIO(reader._artifact_bytes(opener, token, row))) as archive:
        item, = archive.infolist()
        need(item.orig_filename == item.filename == "commissioning.json" and item.file_size <= 8192)
        need(archive.read(item) == payload(sha, tree, run, suite, auth, evidence))
    need(repo(f"/actions/runs/{run}/artifacts", per_page=100) == page)
    return row["id"], row["digest"]


def main():
    import ordinary_issue_1948 as gate
    need(route.main() and os.environ["GITHUB_WORKFLOW_REF"] == f"{route.REPO}/{PATH}@{route.REF}")
    need("APP_KEY" not in os.environ)
    sha, run, repo = gate.SHA, gate.RUN, gate.get
    tree = route.git("rev-parse", "HEAD^{tree}")
    gate.locked()
    row = origin(repo, sha, tree, run)
    need(row["status"] == "in_progress" and row["conclusion"] is None)
    mode, = sys.argv[1:]
    if mode == "wait":
        need(approval(repo, sha, run) is None)
        opened = int(time.time())
        print(approval_text(sha, run), flush=True)
        for _ in range(100):
            auth = approval(repo, sha, run)
            if auth:
                issued = gate.epoch(auth[1])
                need(opened < issued <= time.time() < issued + 900)
                gate.locked()
                with open(os.environ["GITHUB_OUTPUT"], "a") as out:
                    print("authorization=" + str(auth[0]), file=out)
                return
            time.sleep(45)
        raise TimeoutError()
    need(mode in ("readiness", "record", "readback"))
    if mode == "readiness":
        gate.wait_for_publisher(gate.READ)
    auth = approval(repo, sha, run)
    if mode in ("record", "readback"):
        need(auth and str(auth[0]) == os.environ["AUTHORIZATION"])
        cutoff = gate.epoch(auth[1])
        need(cutoff <= time.time() < cutoff + 900)
    else:
        need(auth is None)
        cutoff = int(time.time())
    deadline = cutoff + (900 if auth else 480)
    gate.publisher(gate.READ, cutoff)
    print("Protected publisher CI and environment reconciled", flush=True)
    evidence = mirror(repo, gate.OPEN, gate.READ, deadline)
    print("Authenticated mirror uploads and contents reconciled", flush=True)
    gate.publisher(gate.READ, cutoff)
    gate.locked()
    gate.suite(gate.READ, [])
    need(origin(repo, sha, tree, run)["id"] == run and approval(repo, sha, run) == auth)
    if mode == "readback":
        readback(repo, gate.OPEN, gate.READ, sha, tree, run, row["check_suite_id"], auth, evidence)
        gate.locked()
        need(approval(repo, sha, run) == auth and time.time() < deadline)
        return
    page = repo(f"/actions/runs/{run}/artifacts", per_page=100)
    reader._bounded_page(page, "artifacts", 0)
    need(time.time() < deadline)
    if auth:
        with open("commissioning.json", "xb") as out:
            out.write(payload(sha, tree, run, row["check_suite_id"], auth, evidence))


if __name__ == "__main__":
    try:
        main()
    except reader.ReadbackDenied as error:
        allowed = {"archive-download-denied", "unverified-archive-download-host",
                   "unexpected-archive-response", "missing-archive-redirect",
                   "invalid-upload-step", "upload-log-metadata-conflict",
                   "github-http-403", "github-http-404", "receipt-binding",
                   "stale-receipt-snapshot", "required-case-missing"}
        sys.exit(str(error) if str(error) in allowed else "Unverified commissioning evidence")
    except Exception:
        sys.exit("Commissioning evidence unavailable. No verdict.")
