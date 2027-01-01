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
    # Supplied only from protected approval after reading GitHub's merged PR.
    landed: str | None = None
    merge_verdict_id: int | None = None

    @property
    def target(self):
        return self.merge if self.landed is None else self.landed

    def valid_route(self):
        landed = self.landed is not None
        return (self.ref == ("main" if landed else "release/ordinary-test-merge-11")
                and self.pr_head_ref == "release/ordinary-candidate-recovery-16"
                and self.base == "9f62349d8ba5375e031baea4e2ffa3d40aae4000"
                and self.head == "80ce6886c6c33c2cc3f8917d5d8f21266bd42d11"
                and self.tree == "6665f2bd9ae09490aa1b7f98576cc0c1ddd8a338"
                and self.workflow_path == ".github/workflows/nico-ci.yml"
                and self.workflow_sha256 == "2fef57df2705e662bb336000de1189a31d42d6d88d1d6f7c531f2ca573aef284"
                and self.job_tree_step == "Require the exact Ordinary release tree"
                and self.actor_id == self.triggering_actor_id == 235159333
                and type(self.workflow_id) is int and self.workflow_id > 0
                and all(type(x) is str and _SHA.fullmatch(x) and x != "0"*40
                        for x in (self.merge, self.head, self.target))
                and len({self.base, self.head, self.merge, self.target}) == (4 if landed else 3)
                and ((type(self.merge_verdict_id) is int and self.merge_verdict_id > 0)
                     if landed else self.merge_verdict_id is None))


@dataclass(frozen=True)
class EvidenceVerdict:
    qualified: bool
    holds: tuple[str, ...]
    context: str = _CONTEXT
    publisher_app_id: int = _APP_ID
    installation_id: int = _INSTALLATION_ID
    admission: MergeAdmission | None = None


def verify(
    policy: MergeAdmission, *, pull_before: dict, pull_after: dict,
    candidate: dict, merge_commit: dict, workflow_bytes: bytes, run: dict, jobs_page: dict,
    test_object: dict | None = None, prior_check: dict | None = None,
    checks_page: dict, installation: dict, latest_before: dict, latest_after: dict,
) -> EvidenceVerdict:
    """Verify an exact push of a pinned merge commit; never accept a head-only run."""
    try:
        return _verify(policy, pull_before, pull_after, candidate, merge_commit,
                       workflow_bytes, run, jobs_page, checks_page, installation,
                       latest_before, latest_after, test_object, prior_check)
    except (AttributeError, KeyError, TypeError, ValueError):
        return EvidenceVerdict(False, ("malformed-evidence",))


def _verify(p, before, after, candidate, merge, workflow, run, jobs_page, checks_page, installation,
            latest_before, latest_after, test_object, prior_check):
    holds = ci_holds(p, before, after, candidate, merge, workflow, run, jobs_page,
                     checks_page, latest_before, latest_after, test_object)

    def need(condition, label):
        if not condition:
            holds.append(label)

    if p.landed is not None:
        need(prior_check["id"] == p.merge_verdict_id
             and prior_check["head_sha"] == p.merge and prior_check["app"]["id"] == _APP_ID
             and prior_check["name"] == _CONTEXT and prior_check["status"] == "completed"
             and prior_check["conclusion"] == "success", "missing-test-merge-provenance")
    need(installation["id"] == _INSTALLATION_ID
         and installation["app_id"] == _APP_ID
         and installation["repository_selection"] == "selected"
         and installation["repositories"] == [_REPO], "publisher-scope")
    return EvidenceVerdict(not holds, tuple(dict.fromkeys(holds)), admission=None if holds else p)


def ci_holds(p, before, after, candidate, merge, workflow, run, jobs_page, checks_page,
             latest_before, latest_after, test_object):
    """CI evidence only. No issuer authority and no verdict."""
    holds = []

    def need(condition, label):
        if not condition:
            holds.append(label)

    landed = p.landed is not None
    need(p.valid_route(), "invalid-protected-route")
    need(candidate["sha"] == p.head and candidate["tree"]["sha"] == p.tree
         and [row["sha"] for row in candidate["parents"]] == ["56a9fc15c678cbc9be194ed354c8c89edb4ae9b3"],
         "candidate-payload-lineage")
    if landed:
        # Provenance only. All job, suite and verdict targets below are the squash.
        need(test_object["sha"] == p.merge and test_object["tree"]["sha"] == p.tree
             and [x["sha"] for x in test_object["parents"]] == [p.base, p.head], "missing-test-merge-provenance")
    need(all(isinstance(x, str) and _SHA.fullmatch(x) for x in
             (p.head, p.base, p.merge, p.tree))
         and len({p.head, p.base, p.merge}) == 3
         and bool(_DIGEST.fullmatch(p.workflow_sha256))
         and (landed or bool(_REF.fullmatch(p.ref)))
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
        need(view["number"] == p.pr and view["state"] == ("closed" if landed else "open")
             and view["draft"] is False and view["merged"] is landed
             and view["head"]["repo"]["full_name"] == _REPO
             and view["base"]["repo"]["full_name"] == _REPO
             and view["head"]["repo"]["id"] == _REPO_ID
             and view["base"]["repo"]["id"] == _REPO_ID
             and view["head"]["ref"] == p.pr_head_ref
             and view["base"]["ref"] == "main"
             and view["head"]["sha"] == p.head and view["base"]["sha"] == p.base
             and view["merge_commit_sha"] == p.target, tag)
    need(merge["sha"] == p.target and merge["tree"]["sha"] == p.tree
         and [row["sha"] for row in merge["parents"]] == ([p.base] if landed else [p.base, p.head]),
         "merge-commit-or-tree")
    need(type(workflow) is bytes
         and hashlib.sha256(workflow).hexdigest() == p.workflow_sha256,
         "untrusted-workflow")
    def exact_run(view):
        return (view["id"] == p.run_id and view["workflow_id"] == p.workflow_id
                and view["path"] == p.workflow_path and view["run_attempt"] == p.attempt
                and view["repository"]["id"] == _REPO_ID
                and view["repository"]["full_name"] == _REPO
                and view["head_repository"]["id"] == _REPO_ID
                and view["actor"]["id"] == p.actor_id
                and view["triggering_actor"]["id"] == p.triggering_actor_id
                and view["event"] == "push" and view["head_branch"] == p.ref
                and view["head_sha"] == p.target and view["head_commit"]["id"] == p.target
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
             and job["head_sha"] == p.target and job["status"] == "completed"
             and job["conclusion"] == "success" and len(matches) == 1
             and matches[0]["id"] == job["id"]
             and matches[0]["app"]["id"] == _ACTIONS_APP_ID
             and matches[0]["head_sha"] == p.target
             and matches[0]["status"] == "completed"
             and matches[0]["conclusion"] == "success", "required-job-provenance")
        if name == "quality" or name.startswith("test-shard-"):
            need(step(job, p.job_tree_step, "success"), "missing-exact-tree-step")
        if name == "test-shard-0":
            need(step(job, "Require immutable PDF replay and bound release parity", "success")
                 and step(job, "Require completed release PDF checks", "success"), "pdf-replay")
        if name == "qt-applicability":
            need(step(job, "Verify the fixture scope for the checked-out change", "success")
                 and step(job, "Verify the fixed NICO-owned Qt corpus", "success")
                 and step(job, "Acquire the frozen Bitcoin corpus without executing assessed source", "skipped")
                 and step(job, "Verify complete original corpus membership and exact classification", "skipped"),
                 "unapproved-qt-corpus")
    return holds




def confirmed_verdict(result: EvidenceVerdict, check: dict, expected_id: int) -> bool:
    """Final acceptance requires an independently read check on this phase's SHA."""
    p = result.admission
    return (result.qualified and not result.holds and p is not None and p.valid_route()
            and type(expected_id) is int and expected_id > 0 and expected_id != p.merge_verdict_id
            and check.get("id") == expected_id and check.get("name") == _CONTEXT
            and check.get("head_sha") == p.target and check.get("app", {}).get("id") == _APP_ID
            and check.get("status") == "completed" and check.get("conclusion") == "success")
