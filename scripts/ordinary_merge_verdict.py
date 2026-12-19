"""Draft NICO Ordinary release verifier. No network, tokens or check writes.

The caller must acquire GitHub evidence directly via an authenticated adapter
and load the policy from protected publisher source. Do not accept either
object from a PR, an Actions artifact, or user-supplied JSON. Returned results
are evidence only and cannot authorize a check write.
"""
import hashlib
import re
from dataclasses import dataclass

_REPO = "BoneManTGRM/NICO"
_REPO_ID = 1282576027
_REF = re.compile(r"release/ordinary-[a-z0-9]+(?:-[a-z0-9]+)*\Z")
_APP_ID = 6298756
_INSTALLATION_ID = 194858508
_ACTIONS_APP_ID = 15368
_CONTEXT = "NICO Ordinary / protected merge verdict v1"
_SHA = re.compile(r"[0-9a-f]{40}\Z")
_DIGEST = re.compile(r"[0-9a-f]{64}\Z")
_JOB_NAMES = frozenset({"qt-applicability", "quality", "test",
                        *(f"test-shard-{i}" for i in range(12))})


@dataclass(frozen=True)
class MergeAdmission:
    """Trusted approval data pinned before fetching candidate artifacts."""
    pr: int
    head: str
    base: str
    merge: str
    tree: str
    ref: str
    workflow_id: int
    workflow_path: str
    workflow_sha256: str
    run_id: int
    attempt: int
    job_tree_step: str
    pr_head_ref: str
    check_suite_id: int
    actor_id: int
    triggering_actor_id: int
    expires_at_epoch: int


@dataclass(frozen=True)
class EvidenceVerdict:
    qualified: bool
    holds: tuple[str, ...]
    context: str = _CONTEXT
    publisher_app_id: int = _APP_ID
    installation_id: int = _INSTALLATION_ID


def verify(
    policy: MergeAdmission, *, pull_before: dict, pull_after: dict,
    merge_commit: dict, workflow_bytes: bytes, run: dict, jobs_page: dict,
    checks_page: dict, installation: dict, latest_before: dict, latest_after: dict,
) -> EvidenceVerdict:
    """Verify an exact push of a pinned merge commit; never accept a head-only run."""
    try:
        return _verify(policy, pull_before, pull_after, merge_commit,
                       workflow_bytes, run, jobs_page, checks_page, installation,
                       latest_before, latest_after)
    except (AttributeError, KeyError, TypeError, ValueError):
        return EvidenceVerdict(False, ("malformed-evidence",))


def _verify(p, before, after, merge, workflow, run, jobs_page, checks_page, installation,
            latest_before, latest_after):
    holds = []

    def need(condition, label):
        if not condition:
            holds.append(label)

    need(all(isinstance(x, str) and _SHA.fullmatch(x) for x in
             (p.head, p.base, p.merge, p.tree))
         and len({p.head, p.base, p.merge}) == 3
         and bool(_DIGEST.fullmatch(p.workflow_sha256))
         and bool(_REF.fullmatch(p.ref))
         and bool(_REF.fullmatch(p.pr_head_ref))
         and p.ref != "release/ordinary-ci-publisher"
         and p.workflow_path.startswith(".github/workflows/")
         and p.attempt == 1 and type(p.pr) is int and p.pr > 0
         and type(p.run_id) is int and p.run_id > 0
         and type(p.workflow_id) is int and p.workflow_id > 0
         and all(type(value) is int and value > 0 for value in
                 (p.check_suite_id, p.actor_id, p.triggering_actor_id, p.expires_at_epoch))
         and bool(p.job_tree_step), "invalid-admission")
    for view, tag in ((before, "pr-initial"), (after, "pr-refresh")):
        need(view["number"] == p.pr and view["state"] == "open"
             and view["draft"] is False and view["merged"] is False
             and view["head"]["repo"]["full_name"] == _REPO
             and view["base"]["repo"]["full_name"] == _REPO
             and view["head"]["repo"]["id"] == _REPO_ID
             and view["base"]["repo"]["id"] == _REPO_ID
             and view["head"]["ref"] == p.pr_head_ref
             and view["base"]["ref"] == "main"
             and view["head"]["sha"] == p.head and view["base"]["sha"] == p.base
             and view["merge_commit_sha"] == p.merge, tag)
    need(merge["sha"] == p.merge and merge["tree"]["sha"] == p.tree
         and [row["sha"] for row in merge["parents"]] == [p.base, p.head],
         "merge-commit-or-tree")
    need(type(workflow) is bytes
         and hashlib.sha256(workflow).hexdigest() == p.workflow_sha256,
         "untrusted-workflow")
    need(installation["id"] == _INSTALLATION_ID
         and installation["app_id"] == _APP_ID
         and installation["repository_selection"] == "selected"
         and installation["repositories"] == [_REPO], "publisher-scope")
    def exact_run(view):
        return (view["id"] == p.run_id and view["workflow_id"] == p.workflow_id
                and view["path"] == p.workflow_path and view["run_attempt"] == p.attempt
                and view["repository"]["id"] == _REPO_ID
                and view["repository"]["full_name"] == _REPO
                and view["head_repository"]["id"] == _REPO_ID
                and view["actor"]["id"] == p.actor_id
                and view["triggering_actor"]["id"] == p.triggering_actor_id
                and view["event"] == "push" and view["head_branch"] == p.ref
                and view["head_sha"] == p.merge and view["head_commit"]["id"] == p.merge
                and view["head_commit"]["tree_id"] == p.tree
                and view["status"] == "completed" and view["conclusion"] == "success"
                and view["check_suite_id"] == p.check_suite_id)

    need(exact_run(run), "unauthorized-or-incomplete-run")
    need(exact_run(latest_before) and exact_run(latest_after), "stale-or-superseded-attempt")

    jobs, checks = jobs_page["jobs"], checks_page["check_runs"]
    need(jobs_page["total_count"] == len(jobs) == 15
         and {job["name"] for job in jobs} == _JOB_NAMES
         and len({job["id"] for job in jobs}) == 15, "required-job-set")
    need(checks_page["total_count"] == len(checks), "incomplete-check-page")
    suite = [x for x in checks if x["check_suite"]["id"] == run["check_suite_id"]]
    need(len(suite) == 15 and {x["name"] for x in suite} == _JOB_NAMES
         and len({x["id"] for x in suite}) == 15, "required-check-suite")

    def step(job, name, conclusion):
        matches = [s for s in job["steps"] if s["name"] == name]
        return (len(matches) == 1 and matches[0]["status"] == "completed"
                and matches[0]["conclusion"] == conclusion)

    for job in jobs:
        name = job["name"]
        matches = [x for x in suite if x["name"] == name]
        need(job["run_id"] == p.run_id and job["run_attempt"] == p.attempt
             and job["head_sha"] == p.merge and job["status"] == "completed"
             and job["conclusion"] == "success" and len(matches) == 1
             and matches[0]["id"] == job["id"]
             and matches[0]["app"]["id"] == _ACTIONS_APP_ID
             and matches[0]["head_sha"] == p.merge
             and matches[0]["status"] == "completed"
             and matches[0]["conclusion"] == "success", "required-job-provenance")
        if name == "quality" or name.startswith("test-shard-"):
            need(step(job, p.job_tree_step, "success"), "missing-exact-tree-step")
        if name == "qt-applicability":
            need(step(job, "Verify the fixture scope for the checked-out change", "success")
                 and step(job, "Verify the fixed NICO-owned Qt corpus", "success")
                 and step(job, "Acquire the frozen Bitcoin corpus without executing assessed source", "skipped")
                 and step(job, "Verify complete original corpus membership and exact classification", "skipped"),
                 "unapproved-qt-corpus")
    return EvidenceVerdict(not holds, tuple(dict.fromkeys(holds)))

