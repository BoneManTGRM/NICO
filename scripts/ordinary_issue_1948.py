"""Single-use mirror check. Run only from the protected publisher push."""
import base64
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote
from urllib.request import Request, build_opener

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ordinary_github_evidence_reader as reader
import ordinary_merge_verdict as policy
import ordinary_publisher_first_push as route

MERGE = "74159b83bac3ca002d8e68983c85763246f54279"
ENV = "nico-1953-e9c35214"
SUITE = 138063984263  # Release Gate suite, distinct from Actions
OPEN = build_opener(reader._NoRedirect())
PREFIX = reader._PREFIX
READ = os.environ.pop("READ_TOKEN")
SHA = os.environ["GITHUB_SHA"]
RUN = int(os.environ["GITHUB_RUN_ID"])


# Only literal readiness labels, never exception text or provider data.
_stage = "entry"


def stage(label):
    global _stage
    _stage = label


def require(ok):
    if not ok:
        raise ValueError("unverified commissioning evidence")


def get(path, token=READ, **query):
    return reader._read(OPEN, PREFIX + path, token, **query)


def epoch(value):
    return int(datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc).timestamp())


def release():
    rows = get(f"/commits/{SHA}/comments", per_page=100)
    matches = [row for row in rows if row["user"]["id"] == route.OWNER_ID
               and row["body"].startswith("NICO-1948 ")]
    if not matches:
        return None
    row, = matches
    require(row["commit_id"] == SHA and row["user"]["login"] == route.OWNER
            and row["user"]["type"] == "User" and row["created_at"] == row["updated_at"]
            and row["body"] == f"NICO-1948 {SHA} {RUN} 51101242975/1 RESTORED ISSUE-ONCE"
            and 0 <= time.time() - epoch(row["created_at"]) < 900)
    return row["id"], epoch(row["created_at"])


def positive(value):
    require(type(value) is int and value > 0)
    return value


def creation(repo, sha):
    event, = repo("/activity", ref=route.REF, per_page=100)
    require(event["actor"]["id"] == route.OWNER_ID and event["actor"]["login"] == route.OWNER
         and event["activity_type"] == "branch_creation" and event["ref"] == route.REF
         and event["before"] == "0" * 40 and event["after"] == sha
         and type(event["id"]) is int and event["id"] > 0)
    epoch(event["timestamp"])
    return event


def locked(*, restoring=False):
    # The external enrollment record must independently pin the commit, rule IDs
    # and explicit empty bypass lists. Read-only GitHub views can omit the latter.
    stage("publisher-ref")
    ref = get("/git/ref/heads/" + route.BRANCH)
    require(ref["ref"] == route.REF and ref["object"]["type"] == "commit"
            and ref["object"]["sha"] == SHA)
    stage("effective-rules")
    rows = get("/rules/branches/" + quote(route.BRANCH, safe=""))

    def exact(types, name):
        selected = [r for r in rows if r["type"] in types]
        require(len(selected) == len(types) and {r["type"] for r in selected} == types)
        identifier, = {positive(r["ruleset_id"]) for r in selected}
        detail = get(f"/rulesets/{identifier}")
        require(detail["id"] == identifier and detail["name"] == name
                and detail["enforcement"] == "active" and detail["target"] == "branch"
                and detail["source_type"] == "Repository" and detail["source"] == route.REPO
                and detail["conditions"] == {"ref_name": {"include": [route.REF], "exclude": []}}
                and len(detail["rules"]) == len(types)
                and {r["type"] for r in detail["rules"]} == types)
        if "bypass_actors" in detail:
            require(detail["bypass_actors"] == [])
        return identifier

    environment, policy_id, reviewer = environment_binding(READ)
    lock = exact({"update", "deletion", "non_fast_forward"},
                 f"nico-1953-lock-{SHA}-{environment}-{policy_id}-{reviewer}")
    if restoring and not any(r["type"] == "creation" for r in rows):
        return False
    event = creation(get, SHA)
    seal = exact({"creation"}, f"nico-1953-seal-{lock}-{event['id']}-{RUN}")
    require(lock != seal)
    return (lock, seal)


def environment_binding(token):
    stage("environment")
    env = get("/environments/" + ENV, token)
    require(env["name"] == ENV and env["id"] != 31378755964
            and env["deployment_branch_policy"] == {"custom_branch_policies": True,
                                                   "protected_branches": False})
    require(env["can_admins_bypass"] is False)
    stage("branch-policy")
    policies = get("/environments/" + ENV + "/deployment-branch-policies", token, per_page=100)
    branch, = reader._bounded_page(policies, "branch_policies", 1)["branch_policies"]
    require(branch["name"] == route.BRANCH and branch["type"] == "branch")
    review, = [r for r in env["protection_rules"] if r["type"] == "required_reviewers"]
    reviewer, = review["reviewers"]
    require(sorted(r["type"] for r in env["protection_rules"]) == ["branch_policy", "required_reviewers"]
            and review["prevent_self_review"] is False and reviewer["type"] == "User"
            and reviewer["reviewer"]["id"] == route.OWNER_ID)
    return (positive(env["id"]), positive(branch["id"]), positive(review["id"]))


def publisher(token, approved):
    binding = environment_binding(token)
    stage("publisher-ci-bootstrap")
    for wid, names in ((307341347, policy._JOB_NAMES), (460669493, {"bootstrap-review"})):
        page = get(f"/actions/workflows/{wid}/runs", token, branch=route.BRANCH,
                   head_sha=SHA, event="push", per_page=100)
        run, = reader._bounded_page(page, "workflow_runs", 1)["workflow_runs"]
        require(run["workflow_id"] == wid and run["head_sha"] == SHA
                and run["head_branch"] == route.BRANCH and run["event"] == "push"
                and run["actor"]["id"] == run["triggering_actor"]["id"] == route.OWNER_ID
                and run["run_attempt"] == 1 and run["status"] == "completed"
                and run["head_commit"]["tree_id"] == route.git("rev-parse", "HEAD^{tree}")
                and run["conclusion"] == "success" and epoch(run["updated_at"]) <= approved)
        jobs = get(f"/actions/runs/{run['id']}/attempts/1/jobs", token, per_page=100)
        rows = reader._bounded_page(jobs, "jobs", len(names))["jobs"]
        require({j["name"] for j in rows} == names)
        checks = get(f"/check-suites/{run['check_suite_id']}/check-runs", token, filter="all", per_page=100)
        suite_rows = reader._bounded_page(checks, "check_runs", len(names))["check_runs"]
        require(len({j["id"] for j in rows}) == len(names))
        for job in rows:
            check, = [c for c in suite_rows if c["id"] == job["id"]]
            require(check["app"]["id"] == policy._ACTIONS_APP_ID and check["head_sha"] == SHA
                    and check["check_suite"]["id"] == run["check_suite_id"]
                    and check["name"] == job["name"] and check["status"] == "completed"
                    and check["conclusion"] == "success")
            require(job["run_id"] == run["id"] and job["run_attempt"] == 1
                    and job["head_sha"] == SHA and job["conclusion"] == "success")
            def step(name, result="success"):
                record, = [s for s in job["steps"] if s["name"] == name]
                require(record["status"] == "completed" and record["conclusion"] == result)
            if job["name"] == "quality" or job["name"].startswith("test-shard-"):
                step("Require the exact Ordinary publisher tree")
            if job["name"] == "qt-applicability":
                step("Verify the fixture scope for the checked-out change")
                step("Verify the fixed NICO-owned Qt corpus")
                step("Acquire the frozen Bitcoin corpus without executing assessed source", "skipped")
                step("Verify complete original corpus membership and exact classification", "skipped")
            if job["name"] == "bootstrap-review":
                step("Verify source-only bootstrap")

    return binding


def encode(data):
    return base64.urlsafe_b64encode(data).rstrip(b"=")


def sign(key, raw):
    # Diagnose the original bytes only. Never repair, unwrap or print input.
    stage("pem-not-text-envelope")
    lines = key.strip().splitlines()
    require(lines and lines[0].startswith(b"-----BEGIN "))
    stage("pem-literal-escapes")
    require(b"\\n" not in key and b"\\r" not in key)
    stage("pem-incomplete-envelope")
    require(lines[0].endswith(b"-----") and len(lines) >= 3
            and lines[-1] == lines[0].replace(b"BEGIN ", b"END ", 1))
    stage("pem-unsupported-format")
    require(lines[0] in (b"-----BEGIN " + label + b"-----" for label in (b"RSA PRIVATE KEY", b"PRIVATE KEY"))
            and not lines[1].startswith(b"Proc-Type:"))
    stage("pem-invalid-or-truncated-base64")
    require(base64.b64decode(b"".join(lines[1:-1]), validate=True))

    deadline = time.monotonic() + 10

    def openssl(*args, data, fds=()):
        stage("openssl-execution")
        remaining = deadline - time.monotonic()
        require(remaining > 0)
        result = subprocess.run(
            ["/usr/bin/openssl", *args], pass_fds=fds, input=data, env={},
            stdout=subprocess.PIPE if fds else subprocess.DEVNULL,
            stderr=subprocess.DEVNULL, timeout=remaining)
        require(result.returncode >= 0)
        return result

    # Validate via stdin independently of the descriptor used for signing.
    check = openssl("pkey", "-inform", "PEM", "-passin", "pass:", "-check", "-noout", data=key)
    stage("openssl-key-validation")
    require(check.returncode == 0)
    rsa = openssl("rsa", "-inform", "PEM", "-passin", "pass:", "-noout", data=key)
    stage("openssl-rsa-required")
    require(rsa.returncode == 0)
    stage("memfd-create")
    fd = os.memfd_create("sign")
    try:
        stage("memfd-write")
        require(os.write(fd, key) == len(key))
        stage("memfd-readback")
        os.lseek(fd, 0, 0)
        path = f"/proc/self/fd/{fd}"
        with open(path, "rb") as stream:
            require(stream.read(len(key) + 1) == key)
        result = openssl("dgst", "-sha256", "-passin", "pass:", "-sign", path,
                         data=raw, fds=(fd,))
        stage("openssl-rs256-sign")
        require(result.returncode == 0 and result.stdout)
        return result.stdout
    finally:
        try:
            os.close(fd)
        except OSError:
            print("Signing descriptor cleanup failed", flush=True)
            raise


def authenticate(key):
    stage("jwt-input")
    now = int(time.time())
    claims = {"iat": now - 60, "exp": now + 540, "iss": reader._APP_ID}
    raw = encode(b'{"alg":"RS256","typ":"JWT"}') + b"." + encode(json.dumps(claims).encode())
    sig = sign(key, raw)
    stage("jwt-encode")
    jwt = (raw + b"." + encode(sig)).decode()
    stage("app-read")
    app = reader._read(OPEN, "/app", jwt)
    stage("installation-read")
    install = reader._read(OPEN, f"/app/installations/{reader._INSTALLATION_ID}", jwt)
    stage("app-installation-policy")
    require(app["id"] == install["app_id"] == reader._APP_ID
            and app["owner"]["id"] == install["account"]["id"] == route.OWNER_ID
            and install["id"] == reader._INSTALLATION_ID and install["suspended_at"] is None
            and install["repository_selection"] == "selected"
            and install["permissions"] == app["permissions"] == reader._PERMISSIONS)
    if sys.argv[1:] == ["readiness"]:
        print("RS256 and App installation policy verified", flush=True)
    return jwt


def mutate(path, bearer, payload=None):
    request = Request(reader._API + path, method="DELETE" if payload is None else "POST",
                      data=None if payload is None else json.dumps(payload).encode(),
                      headers={"Authorization": "Bearer " + bearer, "Content-Type": "application/json",
                               "X-GitHub-Api-Version": reader._REST_VERSION})
    with OPEN.open(request, timeout=20) as reply:
        require(reply.geturl() == request.full_url)
        if payload is None:
            require(reply.status == 204)
            return
        require(reply.status == 201)
        return json.loads(reply.read(reader._MAX_JSON + 1), object_pairs_hook=reader._unique_fields)


def suite(token, expected, *, merge=MERGE, suite_id=SUITE):
    row = get(f"/check-suites/{suite_id}", token)
    require(row["app"]["id"] == reader._APP_ID and row["head_sha"] == merge
            and row["id"] == suite_id and row["repository"]["id"] == route.REPO_ID)
    page = get(f"/check-suites/{suite_id}/check-runs", token, filter="all", per_page=100)
    require(page["total_count"] == len(expected) and [c["id"] for c in page["check_runs"]] == expected)


def wait_for_publisher(token):
    for _ in range(60):
        locked()
        complete = True
        stage("publisher-run-status")
        for wid in (307341347, 460669493):
            page = get(f"/actions/workflows/{wid}/runs", token, branch=route.BRANCH,
                       head_sha=SHA, event="push", per_page=100)
            if page["total_count"] == 0 and page["workflow_runs"] == []:
                complete = False
                continue
            run, = reader._bounded_page(page, "workflow_runs", 1)["workflow_runs"]
            require(run["run_attempt"] == 1 and run["head_sha"] == SHA)
            if run["status"] == "completed":
                require(run["conclusion"] == "success")
            else:
                complete = False
        if complete:
            return
        stage("publisher-wait")
        time.sleep(45)
    raise TimeoutError()


def reconcile(key, authorization=None):
    preview = authorization is None
    permissions = {**reader._PERMISSIONS, "checks": "read"} if preview else reader._PERMISSIONS
    jwt = authenticate(key)
    # No repository_ids filter: the installation itself must enumerate only NICO.
    stage("scoped-token")
    grant = mutate(f"/app/installations/{reader._INSTALLATION_ID}/access_tokens", jwt,
                   {"permissions": permissions})
    token = grant["token"]
    try:
        stage("token-permissions")
        require(grant["permissions"] == permissions)
        stage("installation-repositories")
        repos = reader._read(OPEN, "/installation/repositories", token, per_page=100)
        stage("nico-only")
        repo, = reader._bounded_page(repos, "repositories", 1)["repositories"]
        require(repo["id"] == route.REPO_ID and repo["full_name"] == route.REPO)
        if preview:
            wait_for_publisher(token)
            jwt = authenticate(key)
        cutoff = int(time.time()) if preview else authorization[1]
        deadline = cutoff + (480 if preview else 900)
        stage("token-expiry")
        require(epoch(grant["expires_at"]) > deadline and time.time() < deadline)
        publisher(token, cutoff)
        stage("mirror-evidence")
        admission = policy.MergeAdmission(
            pr=1948, head="1b65f5e4bf22903ffe883b2a54ce02e3df662af0",
            base="bb832500af802c18477fbc24eb6577930008a257", merge=MERGE,
            tree="c7d8f764d2c8e21efc83f9b1100a5febb95c2728", ref="release/ordinary-test-merge",
            workflow_id=307341347, workflow_path=".github/workflows/nico-ci.yml",
            workflow_sha256="943b4d7ad8bb49e7c631c7586120192825bb7e2f1cf0bc3eb4af846a5278649b",
            run_id=51101242975, attempt=1, job_tree_step="Require the exact Ordinary release tree",
            pr_head_ref="release/ordinary-candidate-recovery-3", check_suite_id=138063962025,
            actor_id=235159333, triggering_actor_id=235159333, expires_at_epoch=deadline)
        auth = dict(app_jwt=jwt, installation_token=token)
        pending = reader.prepare_verdict(admission, **auth)
        require(isinstance(pending, reader.PendingVerdict) and pending.admission == admission)
        publisher(token, cutoff)
        locked()
        stage("empty-verdict-suite")
        suite(token, [])
        if preview:
            stage("pre-confirmation")
            require(time.time() < deadline and release() is None)
            stage("token-revocation")
            return
        require(release() == authorization)
        require(time.time() < deadline)
        print("Issuing one protected check. On any interruption reconcile read-only. Never retry.", flush=True)
        check = mutate(PREFIX + "/check-runs", token,
                       {"name": pending.context, "head_sha": MERGE, "external_id": pending.external_id,
                        "status": "completed", "conclusion": "success",
                        "details_url": "https://github.com/BoneManTGRM/NICO/actions/runs/51101242975/attempts/1"})
        cid = check["id"]
        require(type(cid) is int and cid > 0 and check["check_suite"]["id"] == SUITE)
        print("GitHub check ID", cid, flush=True)
        result = reader.read_and_verify(admission, verdict_id=cid, **auth)
        require(result.qualified and result.admission == admission and not result.holds)
        suite(token, [cid])
        locked()
        require(release() == authorization and time.time() < deadline)
    finally:
        try:
            mutate("/installation/token", token)
        except Exception:
            if preview:
                print("Readiness token revocation failed", flush=True)
            raise
    print("Confirmed mirror verdict", cid)


def main():
    key = os.environ.pop("APP_KEY", "").encode()
    stage("route")
    require(route.main() and os.environ["GITHUB_WORKFLOW_REF"] ==
            f"{route.REPO}/.github/workflows/ordinary-mirror-1948.yml@{route.REF}")
    if sys.argv[1:] == ["relock"]:
        require(not key)
        for _ in range(40):
            if locked(restoring=True):
                return
            time.sleep(15)
        raise TimeoutError()
    if sys.argv[1:] == ["readiness"]:
        stage("key-input")
        require(key)
        locked()
        reconcile(key)
        return
    if sys.argv[1:] == ["wait"]:
        require(not key)
        locked()
        require(release() is None)
        opened = int(time.time())
        print(f"After restoration and fresh publisher checks, owner commit comment: NICO-1948 {SHA} {RUN} 51101242975/1 RESTORED ISSUE-ONCE", flush=True)
        for _ in range(100):
            authorization = release()
            if authorization:
                require(authorization[1] > opened)
                locked()
                with open(os.environ["GITHUB_OUTPUT"], "a") as out:
                    print("authorization=" + str(authorization[0]), file=out)
                return
            time.sleep(45)
        raise TimeoutError()
    require(sys.argv[1:] == ["issue"] and key)
    locked()
    authorization = release()
    require(authorization and str(authorization[0]) == os.environ["AUTHORIZATION"])
    reconcile(key, authorization)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        if sys.argv[1:] == ["readiness"]:
            print("Readiness stopped at " + _stage, flush=True)
        sys.exit("Commissioning stopped. Reconcile GitHub state read-only. Do not retry.")
