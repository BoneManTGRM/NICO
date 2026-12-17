"""Read-only Actions evidence adapter for the protected Ordinary reviewer.

Call from the protected release host, using trusted, independently approved
pins only. The transport must authenticate GitHub, scope credentials to this
repository, enforce time and size limits, and never follow redirects. This
module neither establishes route isolation nor attests merge enforcement.
"""
from dataclasses import dataclass
from re import fullmatch
from typing import Callable

from .ordinary_automated_release_evidence_v1 import Result

API_PATH = "/repos/BoneManTGRM/NICO"
API_ORIGIN = "https://api.github.com"
PAGE_SIZE = 100
MAX_JOBS = 1000


@dataclass(frozen=True)
class JobPin:
    context: str
    app_id: int
    workflow_id: int
    run_id: int
    job_name: str
    event: str
    # Supplied by the protected route, never inferred from the latest rerun.
    expected_attempt: int


def _need(condition: bool) -> None:
    if not condition:
        raise ValueError("GitHub evidence unavailable or inconsistent")


def _positive(value: object) -> bool:
    return type(value) is int and value > 0


def read_required_jobs(
    get_object: Callable[[str], dict],
    *,
    repository_id: int,
    subject_sha: str,
    pins: tuple[JobPin, ...],
) -> tuple[tuple[Result, ...], tuple[tuple[int, int], ...]]:
    """Fail closed on incomplete pagination, duplicate jobs or changed runs.

    subject_sha is the authorized check subject, not an arbitrary PR ref.
    The returned block is only the Actions portion of an Evidence snapshot.
    Re-read all release state and enforce freshness at the actual decision.
    """
    _need(_positive(repository_id) and bool(fullmatch("[0-9a-f]{40}", subject_sha)))
    _need(0 < len(pins) <= 100 and len({p.context for p in pins}) == len(pins))
    runs = {}
    results = []
    used = set()

    def read_run(pin: JobPin, path: str) -> tuple:
        run = get_object(path)
        for key in ("repository", "head_repository"):
            _need(run[key]["id"] == repository_id)
        _need(all(_positive(run[k]) for k in ("id", "workflow_id", "run_attempt")))
        _need(run["id"] == pin.run_id and run["workflow_id"] == pin.workflow_id)
        _need(run["run_attempt"] == pin.expected_attempt)
        _need(run["event"] == pin.event and run["head_sha"] == subject_sha)
        _need(run["status"] == "completed" and run["conclusion"] == "success")
        _need(isinstance(run["updated_at"], str) and bool(run["updated_at"]))
        return run["run_attempt"], run["updated_at"]

    for pin in pins:
        _need(all(_positive(v) for v in (pin.app_id, pin.workflow_id, pin.run_id, pin.expected_attempt)))
        _need(bool(pin.context and pin.job_name and pin.event in {"pull_request", "push"}))
        path = f"{API_PATH}/actions/runs/{pin.run_id}"
        if pin.run_id not in runs:
            state = read_run(pin, path)
            jobs, ids, expected = [], set(), None
            for page in range(1, MAX_JOBS // PAGE_SIZE + 1):
                doc = get_object(f"{path}/attempts/{state[0]}/jobs?per_page={PAGE_SIZE}&page={page}")
                total = doc["total_count"]
                _need(_positive(total) and total <= MAX_JOBS)
                _need(expected is None or total == expected)
                expected = total
                rows = doc["jobs"]
                _need(isinstance(rows, list) and len(rows) == min(PAGE_SIZE, total - len(jobs)))
                for row in rows:
                    jid = row["id"]
                    _need(_positive(jid) and jid not in ids)
                    _need(row["run_id"] == pin.run_id and row["head_sha"] == subject_sha)
                    # Some API responses do not echo the attempt. The request
                    # is attempt-specific; reject a contradicting echo.
                    if "run_attempt" in row:
                        _need(_positive(row["run_attempt"]) and row["run_attempt"] == pin.expected_attempt)
                    ids.add(jid)
                    jobs.append(row)
                if len(jobs) == total:
                    break
            _need(expected is not None and len(jobs) == expected)
            runs[pin.run_id] = (pin, path, state, jobs)
        first, _, state, jobs = runs[pin.run_id]
        _need((pin.workflow_id, pin.event) == (first.workflow_id, first.event))
        _need(pin.expected_attempt == state[0])
        matches = [j for j in jobs if j["name"] == pin.job_name]
        _need(len(matches) == 1)
        job = matches[0]
        jid = job["id"]
        _need(jid not in used and job["status"] == "completed" and job["conclusion"] == "success")
        # Validate the provider's link, but construct the request from the
        # validated integer instead of using a URL supplied in a response.
        url = job["check_run_url"]
        prefix = f"{API_ORIGIN}{API_PATH}/check-runs/"
        _need(isinstance(url, str) and url.startswith(prefix))
        suffix = url[len(prefix):]
        _need(bool(fullmatch("[1-9][0-9]{0,19}", suffix)))
        check = get_object(f"{API_PATH}/check-runs/{suffix}")
        _need(check["id"] == int(suffix) and check["head_sha"] == subject_sha)
        _need(check["name"] == pin.context and check["app"]["id"] == pin.app_id)
        _need(check["status"] == "completed" and check["conclusion"] == "success")
        used.add(jid)
        results.append(Result(pin.context, pin.app_id, "success", pin.run_id, state[0], jid))

    attempts = []
    for run_id, (pin, path, state, _) in sorted(runs.items()):
        _need(read_run(pin, path) == state)
        attempts.append((run_id, state[0]))
    return tuple(sorted(results, key=lambda r: r.context)), tuple(attempts)
