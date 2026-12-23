"""PR 1948 landed verdict only. Require successful protected readback before acceptance."""
import hashlib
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
ARTIFACT = "nico-1948-landed-verdict-v1"
MERGE = "74159b83bac3ca002d8e68983c85763246f54279"


LANDED = "16a2673ffc59b434402c507be8bde6082a295442"
MIRROR_ID = 17665662234


def need(ok):
    if not ok:
        raise reader.ReadbackDenied("receipt-binding")


def admission(deadline):
    return policy.MergeAdmission(
        pr=1948, head="1b65f5e4bf22903ffe883b2a54ce02e3df662af0",
        base="bb832500af802c18477fbc24eb6577930008a257", merge=MERGE,
        tree="c7d8f764d2c8e21efc83f9b1100a5febb95c2728", ref="main",
        landed=LANDED, merge_verdict_id=MIRROR_ID,
        workflow_id=307341347, workflow_path=".github/workflows/nico-ci.yml",
        workflow_sha256="943b4d7ad8bb49e7c631c7586120192825bb7e2f1cf0bc3eb4af846a5278649b",
        run_id=51344817254, attempt=1, job_tree_step="Require the exact Ordinary release tree",
        pr_head_ref="release/ordinary-candidate-recovery-3", check_suite_id=138728856819,
        actor_id=235159333, triggering_actor_id=235159333, expires_at_epoch=deadline)


def prior_mirror(repo, opener, token):
    """The reviewed mirror verdict is provenance only, never landed CI."""
    run = 51337375827
    path = f"/actions/runs/{run}"
    prior = repo(path)
    need(prior["id"] == run and prior["run_attempt"] == 1 and prior["event"] == "push"
         and prior["repository"]["id"] == prior["head_repository"]["id"] == route.REPO_ID
         and prior["head_branch"] == route.BRANCH and prior["head_sha"] == "889bbb2f851d2d5f930f0cf0d857537e32bb53f8"
         and prior["workflow_id"] == WID and prior["path"] == PATH
         and prior["actor"]["id"] == prior["triggering_actor"]["id"] == route.OWNER_ID
         and prior["check_suite_id"] == 138708058311 and prior["conclusion"] == "success")
    review, = repo(path + "/approvals")
    target, = review["environments"]
    need(review["state"] == "approved" and review["user"]["id"] == route.OWNER_ID
         and target["id"] == 31378755964 and target["name"] == "nico-ordinary-ci-publisher")
    page = repo(path + "/attempts/1/jobs", per_page=100)
    jobs = reader._bounded_page(page, "jobs", 4)["jobs"]
    need({j["name"]: j["id"] for j in jobs} == {
        "relock": 158599627528, "readiness": 158599731408,
        "record": 158608232293, "readback": 158610785148})
    need(all(j["head_sha"] == prior["head_sha"] and j["run_id"] == run
             and j["run_attempt"] == 1 and j["conclusion"] == "success" for j in jobs))
    page = repo(path + "/artifacts", per_page=100)
    row, = reader._bounded_page(page, "artifacts", 1)["artifacts"]
    need(row["id"] == MIRROR_ID and row["name"] == "nico-1948-mirror-verdict-v1"
         and row["expired"] is False and row["workflow_run"]["id"] == run
         and row["workflow_run"]["head_sha"] == prior["head_sha"]
         and row["digest"] == "sha256:9c77f8ac622da679858d1b6791f846f1edb6283006bf44069ff4af8a7bc1bde4")
    # Exact archive and JSON previously verified against record step 4 and readback.
    with reader.ZipFile(reader.BytesIO(reader._artifact_bytes(opener, token, row))) as archive:
        data = archive.read("mirror-verdict.json")
    need(hashlib.sha256(data).hexdigest() ==
         "138b140a61c55dbde246b21bfb1087fcb158427a9f359b8db0be2c604f6560b4")
    doc = json.loads(data)
    need(doc["decision"] == "pass" and doc["authorization"]["scope"] == "mirror-verdict-only"
         and doc["evidence"]["target"] == MERGE and doc["evidence"]["run"] == 51101242975)
    need(repo(path)["run_attempt"] == 1)
    return dict(run=run, attempt=1, artifact=MIRROR_ID, digest=row["digest"], target=MERGE)


def squash_event(repo, p):
    events = repo("/activity", ref="refs/heads/main", time_period="month", per_page=100)
    event, = [e for e in events if e["after"] == p.target]
    need(event["id"] == 56196710414 and event["timestamp"] == "2026-12-23T13:32:48Z"
         and event["activity_type"] == "pr_merge"
         and event["ref"] == "refs/heads/main" and event["before"] == p.base
         and event["actor"]["id"] == route.OWNER_ID and event["actor"]["login"] == route.OWNER)
    return event["id"]


def landed(repo, opener, token, deadline):
    p = admission(deadline)
    need(p.valid_route() and p.target == LANDED and p.merge_verdict_id == MIRROR_ID)
    prior = prior_mirror(repo, opener, token)
    activity = squash_event(repo, p)
    rows, refresh = reader.ci_snapshot(repo, p)
    before, after, candidate, merge, workflow, run, jobs, test, checks, first, last = rows
    holds = policy.ci_holds(p, before, after, candidate, merge, workflow, run, jobs,
                            checks, first, last, test)
    need(not holds and before["merged_by"]["id"] == after["merged_by"]["id"] == route.OWNER_ID)
    artifacts = reader.refresh_ci(repo, opener, token, p, jobs, checks, last, refresh)
    need(squash_event(repo, p) == activity)
    return dict(phase="landed", prior=prior, activity=activity,
                pr=p.pr, head=p.head, base=p.base, target=p.target,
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


def approval(repo, sha, run, mode):
    # The approvals endpoint has no attempt ID or approval timestamp.
    # Only record references this environment, after an unapproved readiness.
    import ordinary_issue_1948 as gate
    env = repo("/environments/" + gate.ENV)
    rules = env["protection_rules"]
    need(env["id"] == 31378755964 and env["name"] == gate.ENV
         and env["can_admins_bypass"] is False
         and sorted(r["type"] for r in rules) == ["branch_policy", "required_reviewers"])
    rule, = [r for r in rules if r["type"] == "required_reviewers"]
    reviewer, = rule["reviewers"]
    need(rule["id"] == 77890782 and rule["prevent_self_review"] is False and reviewer["type"] == "User"
         and reviewer["reviewer"]["id"] == route.OWNER_ID)
    reviews = repo(f"/actions/runs/{run}/approvals")
    if mode == "readiness":
        need(reviews == [])
        return None
    review, = reviews
    target, = review["environments"]
    user = review["user"]
    need(review["state"] == "approved" and target["id"] == env["id"]
         and target["name"] == gate.ENV and user["type"] == "User"
         and user["id"] == route.OWNER_ID and user["login"] == route.OWNER)

    page = repo(f"/actions/runs/{run}/attempts/1/jobs", per_page=100)
    jobs = page["jobs"]
    by_name = {job["name"]: job for job in jobs}
    order = ("relock", "readiness", "record", "readback")
    need(page["total_count"] == len(jobs) == len(by_name) == len({j["id"] for j in jobs})
         and set(order[:3]) <= set(by_name) <= set(order))
    previous = 0
    for name in order:
        job = by_name[name]
        need(job["run_id"] == run and job["head_sha"] == sha and job["run_attempt"] == 1
             and type(job["id"]) is int and job["id"] > 0
             and gate.epoch(job["started_at"]) >= previous)
        if name == mode:
            need(job["status"] == "in_progress" and job["conclusion"] is None)
            break
        need(job["status"] == "completed" and job["conclusion"] == "success")
        previous = gate.epoch(job["completed_at"])
    ready = by_name["readiness"]
    step, = [s for s in ready["steps"] if s["name"] == "Verify protected publisher and landed evidence"]
    need(step["status"] == "completed" and step["conclusion"] == "success")
    return dict(scope="landed-verdict-only", environment=target["id"], owner=user["id"],
                rule=rule["id"], run=run, attempt=1, state=review["state"],
                jobs={name: by_name[name]["id"] for name in order[:3]},
                ready_at=ready["completed_at"], evidence_sha256=os.environ["READY_DIGEST"])


def payload(sha, tree, run, suite, authorization, evidence):
    return json.dumps(dict(kind=ARTIFACT, repo=route.REPO_ID, ref=route.REF,
                           decision="pass" if authorization else "pending",
                           publisher=sha, tree=tree, workflow=WID, run=run, attempt=1,
                           suite=suite, authorization=authorization, evidence=evidence),
                      sort_keys=True, separators=(",", ":")).encode()


def readback(repo, opener, token, sha, tree, run, suite, auth, evidence):
    """Match the exact landed verdict to its protected upload step and bytes."""
    page = repo(f"/actions/runs/{run}/attempts/1/jobs", per_page=100)
    jobs = reader._bounded_page(page, "jobs", 4)["jobs"]
    need({j["name"] for j in jobs} == {"relock", "readiness", "record", "readback"})
    need(len({j["id"] for j in jobs}) == 4)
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
    step, = [s for s in job["steps"] if s["name"] == "Retain protected landed verdict"]
    number = step["number"]
    need(type(number) is int and number > 0 and step["conclusion"] == "success"
         and step["status"] == "completed" and sum(s["number"] == number for s in job["steps"]) == 1)
    log = reader._download(opener, token, f"/actions/jobs/{job['id']}/steps/{number}/logs",
                           reader._MAX_STEP)
    reader._match_upload(log.decode("utf-8-sig"), row, run)
    with reader.ZipFile(reader.BytesIO(reader._artifact_bytes(opener, token, row))) as archive:
        item, = archive.infolist()
        need(item.orig_filename == item.filename == "landed-verdict.json" and item.file_size <= 8192)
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
    need(mode in ("readiness", "record", "readback") and os.environ["GITHUB_JOB"] == mode)
    if mode == "readiness":
        gate.wait_for_publisher(gate.READ)
    auth = approval(repo, sha, run, mode)
    # Bound fresh evidence reads, never the owner's decision time.
    cutoff = gate.epoch(auth["ready_at"]) if auth else int(time.time())
    deadline = int(time.time()) + 480
    gate.publisher(gate.READ, cutoff)
    print("Protected publisher CI and environment reconciled", flush=True)
    evidence = landed(repo, gate.OPEN, gate.READ, deadline)
    # Require the independently reconciled first-attempt landed inventory.
    canonical = json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()
    need(hashlib.sha256(canonical).hexdigest() == "c4574f1b67c1144bb812240802914438d055ce917906150f59c791bbada7513f")
    print("Authenticated landed uploads and contents reconciled", flush=True)
    gate.publisher(gate.READ, cutoff)
    gate.locked()
    gate.suite(gate.READ, [])
    suite = repo("/check-suites/138728846979")
    need(suite["app"]["id"] == reader._APP_ID and suite["head_sha"] == LANDED
         and suite["repository"]["id"] == route.REPO_ID)
    reader._bounded_page(repo("/check-suites/138728846979/check-runs", filter="all",
                              per_page=100), "check_runs", 0)
    need(origin(repo, sha, tree, run)["id"] == run and approval(repo, sha, run, mode) == auth)
    digest = hashlib.sha256(payload(sha, tree, run, row["check_suite_id"], None, evidence)).hexdigest()
    if auth:
        need(digest == auth["evidence_sha256"])
    if mode == "readback":
        readback(repo, gate.OPEN, gate.READ, sha, tree, run, row["check_suite_id"], auth, evidence)
        gate.locked()
        need(approval(repo, sha, run, mode) == auth and time.time() < deadline)
        return
    page = repo(f"/actions/runs/{run}/artifacts", per_page=100)
    reader._bounded_page(page, "artifacts", 0)
    need(time.time() < deadline)
    if not auth:
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print("evidence=" + digest, file=out)
    else:
        with open("landed-verdict.json", "xb") as out:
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
        sys.exit(str(error) if str(error) in allowed else "Unverified landed evidence")
    except Exception:
        sys.exit("Landed evidence unavailable. No verdict.")
