"""PR 1956 landed verdict only. Require successful protected readback before acceptance."""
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
ARTIFACT = "nico-1956-landed-verdict-v1"
MERGE = "57ffb308f0c8a5b9041548aeac142e4e6f972c1e"


LANDED = "8200f352a0d46f7ee437d27e8880436a4bf85fc8"
MIRROR_ID = 18423006773


def need(ok):
    if not ok:
        raise reader.ReadbackDenied("receipt-binding")


def admission(deadline):
    return policy.MergeAdmission(
        pr=1956, head="80ce6886c6c33c2cc3f8917d5d8f21266bd42d11",
        base="9f62349d8ba5375e031baea4e2ffa3d40aae4000", merge=MERGE,
        tree="6665f2bd9ae09490aa1b7f98576cc0c1ddd8a338", ref="main",
        landed=LANDED, merge_verdict_id=MIRROR_ID,
        workflow_id=307341347, workflow_path=".github/workflows/nico-ci.yml",
        workflow_sha256="2fef57df2705e662bb336000de1189a31d42d6d88d1d6f7c531f2ca573aef284",
        run_id=53194515107, attempt=1, job_tree_step="Require the exact Ordinary release tree",
        pr_head_ref="release/ordinary-candidate-recovery-16", check_suite_id=143892261694,
        actor_id=235159333, triggering_actor_id=235159333, expires_at_epoch=deadline)


def prior_mirror(repo, opener, token):
    """The reviewed mirror verdict is provenance only, never landed CI."""
    run = 53183341036
    path = f"/actions/runs/{run}"
    prior = repo(path)
    need(prior["id"] == run and prior["run_attempt"] == 1 and prior["event"] == "push"
         and prior["repository"]["id"] == prior["head_repository"]["id"] == route.REPO_ID
         and prior["head_branch"] == "release/ordinary-publisher-1956-57ffb308-v2" and prior["head_sha"] == route.COMMISSIONING_PARENT
         and prior["workflow_id"] == WID and prior["path"] == PATH
         and prior["actor"]["id"] == prior["triggering_actor"]["id"] == route.OWNER_ID
         and prior["check_suite_id"] == 143860974192 and prior["conclusion"] == "success")
    reviews = repo(path + "/approvals")
    expected = {"nico-1956-admit-v2": 32894891390, "nico-1956-verdict-v2": 32895055631}
    need(len(reviews) == 2)
    for review in reviews:
        target, = review["environments"]
        need(review["state"] == "approved" and review["user"]["id"] == route.OWNER_ID
             and review["user"]["login"] == route.OWNER and review["user"]["type"] == "User"
             and target["name"] in expected and target["id"] == expected.pop(target["name"]))
    need(not expected)
    page = repo(path + "/attempts/1/jobs", per_page=100)
    jobs = reader._bounded_page(page, "jobs", 4)["jobs"]
    need({j["name"]: j["id"] for j in jobs} == {
        "admit": 164691857658, "readiness": 164707256285,
        "record": 164707597859, "readback": 164724469353})
    need(all(j["head_sha"] == prior["head_sha"] and j["run_id"] == run
             and j["run_attempt"] == 1 and j["conclusion"] == "success" for j in jobs))
    page = repo(path + "/artifacts", per_page=100)
    row, = reader._bounded_page(page, "artifacts", 1)["artifacts"]
    need(row["id"] == MIRROR_ID and row["name"] == "nico-1956-mirror-verdict-v1"
         and row["size_in_bytes"] == 1526 and row["expired"] is False and row["workflow_run"]["id"] == run
         and row["workflow_run"]["head_sha"] == prior["head_sha"]
         and row["digest"] == "sha256:a9cd0c1c39935045767c0bfe29a3191908dc479bb38a21af10fa9193dd955fc5")
    # Exact archive and JSON previously verified against record step 4 and readback.
    with reader.ZipFile(reader.BytesIO(reader._artifact_bytes(opener, token, row))) as archive:
        data = archive.read("mirror-verdict.json")
    need(hashlib.sha256(data).hexdigest() ==
         "522d3c7facc658901d20e2fb2f7dfb58d4f418013d089d726c2d5e10fdd349c3")
    doc = json.loads(data)
    need(doc["decision"] == "pass" and doc["authorization"]["scope"] == "mirror-verdict-only"
         and doc["evidence"]["pr"] == 1956 and doc["evidence"]["head"] == "80ce6886c6c33c2cc3f8917d5d8f21266bd42d11"
         and doc["evidence"]["tree"] == "6665f2bd9ae09490aa1b7f98576cc0c1ddd8a338" and doc["evidence"]["digest"] == "2fef57df2705e662bb336000de1189a31d42d6d88d1d6f7c531f2ca573aef284"
         and doc["evidence"]["target"] == MERGE and doc["evidence"]["run"] == 53179202351)
    need(repo(path)["run_attempt"] == 1)
    return dict(run=run, attempt=1, artifact=MIRROR_ID, digest=row["digest"], target=MERGE)


def squash_event(repo, p):
    events = repo("/activity", ref="refs/heads/main", time_period="month", per_page=100)
    event, = [e for e in events if e["after"] == p.target]
    need(event["id"] == 57976056413 and event["timestamp"] == "2027-01-01T20:23:03Z"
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
    bindings = upload_bindings(p, jobs["jobs"], artifacts)
    return dict(phase="landed", prior=prior, activity=activity, bindings=bindings,
                pr=p.pr, head=p.head, base=p.base, target=p.target,
                tree=p.tree, workflow=p.workflow_id, digest=p.workflow_sha256,
                run=p.run_id, attempt=p.attempt, suite=p.check_suite_id, artifacts=artifacts)


def upload_bindings(p, jobs, artifacts):
    rows = {}
    need(set(artifacts) == set(reader._SHARDS) | {reader._REPLAY})
    for name, (artifact, digest) in artifacts.items():
        replay = name == reader._REPLAY
        shard = 0 if replay else reader._SHARDS[name]
        job, = [j for j in jobs if j["name"] == f"test-shard-{shard}"]
        label = "Retain release PDF comparison" if replay else "Upload shard results"
        step, = [s for s in job["steps"] if s["name"] == label]
        rows[name] = [job["id"], step["number"], artifact, digest]
    data = dict(sha=p.target, run=p.run_id, suite=p.check_suite_id, attempt=p.attempt, artifacts=rows)
    return hashlib.sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def origin(repo, sha, tree, run_id):
    import ordinary_issue_1948 as gate
    event = gate.creation(repo, sha)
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
    return dict(row, enrollment_event=event["id"], enrolled_at=event["timestamp"])


def approval(repo, sha, run, mode, binding, admission):
    # Reviews have no attempt or timestamp. Only attempt one can enter, and
    # the verdict environment is unreachable until readiness has completed.
    import ordinary_issue_1948 as gate
    expected = {gate.ADMIT: admission[0]}
    need(mode in ("admit", "readiness", "record", "readback") and binding[0] != admission[0])
    if mode in ("record", "readback"):
        expected[gate.ENV] = binding[0]
    reviews = repo(f"/actions/runs/{run}/approvals")
    need(len(reviews) == len(expected))
    for review in reviews:
        target, = review["environments"]
        user = review["user"]
        need(review["state"] == "approved" and target["name"] in expected
             and target["id"] == expected.pop(target["name"]) and user["type"] == "User"
             and user["id"] == route.OWNER_ID and user["login"] == route.OWNER)
    need(not expected)
    if mode in ("admit", "readiness"):
        return None

    page = repo(f"/actions/runs/{run}/attempts/1/jobs", per_page=100)
    jobs = page["jobs"]
    by_name = {job["name"]: job for job in jobs}
    order = ("admit", "readiness", "record", "readback")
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
    for name, label in (("admit", "Require sealed one-use publisher ref"),
                        ("readiness", "Verify protected publisher and landed evidence")):
        step, = [s for s in by_name[name]["steps"] if s["name"] == label]
        need(step["status"] == "completed" and step["conclusion"] == "success")
    ready = by_name["readiness"]
    return dict(scope="landed-verdict-only", environment=binding[0], owner=route.OWNER_ID,
                rule=binding[2], run=run, attempt=1, state="approved",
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
    need({j["name"] for j in jobs} == {"admit", "readiness", "record", "readback"})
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
    seals = gate.locked()
    row = origin(repo, sha, tree, run)
    need(row["status"] == "in_progress" and row["conclusion"] is None)
    mode, = sys.argv[1:]
    need(mode in ("admit", "readiness", "record", "readback") and os.environ["GITHUB_JOB"] == mode)
    if mode == "readiness":
        gate.wait_for_publisher(gate.READ)
    # Bound fresh evidence reads, never the owner's decision time.
    binding = gate.environment_binding(gate.READ)
    auth = approval(repo, sha, run, mode, binding, seals[2])
    enrollment = dict(event=row["enrollment_event"], at=row["enrolled_at"],
                      lock=seals[0], seal=seals[1], environment=binding[0],
                      branch_policy=binding[1], reviewer_rule=binding[2],
                      admission_environment=seals[2][0], admission_policy=seals[2][1],
                      admission_rule=seals[2][2], admission_owner=route.OWNER_ID)
    pinned = hashlib.sha256(payload(sha, tree, run, row["check_suite_id"], None, enrollment)).hexdigest()
    if mode == "admit":
        need(auth is None and gate.locked() == seals)
        with open(os.environ["GITHUB_OUTPUT"], "a") as out:
            print("enrollment=" + pinned, file=out)
        return
    need(os.environ["ENROLLMENT"] == pinned)
    cutoff = gate.epoch(auth["ready_at"]) if auth else int(time.time())
    deadline = int(time.time()) + 480
    need(gate.publisher(gate.READ, cutoff) == binding)
    print("Protected publisher CI and environment reconciled", flush=True)
    evidence = landed(repo, gate.OPEN, gate.READ, deadline)
    # Independently retained landed evidence, including all 13 job/step bindings.
    canonical = json.dumps(evidence, sort_keys=True, separators=(",", ":")).encode()
    need(hashlib.sha256(canonical).hexdigest() == "ffdaf10962f1aa810be31ca1d20143578d509f4cd8d71441fac289873b9961a4")
    print("Authenticated landed uploads and contents reconciled", flush=True)
    need(gate.publisher(gate.READ, cutoff) == binding and gate.locked() == seals)
    gate.suite(gate.READ, [], merge=LANDED, suite_id=143892255578)
    again = origin(repo, sha, tree, run)
    need(all(again[k] == row[k] for k in ("enrollment_event", "enrolled_at", "check_suite_id"))
         and approval(repo, sha, run, mode, binding, seals[2]) == auth)
    evidence = dict(evidence, enrollment=enrollment)
    digest = hashlib.sha256(payload(sha, tree, run, row["check_suite_id"], None, evidence)).hexdigest()
    if auth:
        need(digest == auth["evidence_sha256"])
    if mode == "readback":
        readback(repo, gate.OPEN, gate.READ, sha, tree, run, row["check_suite_id"], auth, evidence)
        need(gate.locked() == seals and gate.publisher(gate.READ, cutoff) == binding)
        need(approval(repo, sha, run, mode, binding, seals[2]) == auth and time.time() < deadline)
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
