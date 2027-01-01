"""Route exact release pushes only. Independent publisher policy must agree."""
from hashlib import sha256
import json
import re
from urllib.request import HTTPRedirectHandler, Request, build_opener

REPO = "BoneManTGRM/NICO"
MIRROR = "refs/heads/release/ordinary-test-merge-11"
MAIN = "refs/heads/main"
CANDIDATE = "release/ordinary-candidate-recovery-16"
CANDIDATE_REF = "refs/heads/" + CANDIDATE
WORKFLOW = ".github/workflows/nico-ci.yml"
PARENT = "56a9fc15c678cbc9be194ed354c8c89edb4ae9b3"
PARENT_TREE = "5a1b3334d3091838191955f6a43f6099820bf7a3"
PAYLOAD = "4e9a1798e09538bc985e3da545c59231b850a4d6"
PAYLOAD_TREE = "ce3ab8de37d82d73a3e5bbe679df84c3ca297b08"
PRODUCT = "01790daf8610998e97ee5361d21e860c25564005"
FIXTURES = "26cce23575fe7d8c3c665b34a4739a6cb42f916d"


def checked_push(env, event, git):
    # External routing data only. No admission from the checked-out commit itself.
    ref = env["GITHUB_REF"]
    landed = ref == MAIN
    if ref not in (MAIN, MIRROR):
        raise ValueError("release-ref")
    fields = env["NICO_LANDED_ROUTE" if landed else "NICO_MIRROR_ROUTE"].split(":")
    if len(fields) != 6:
        raise ValueError("release-route")
    number, base, head, tree, digest, merge = fields
    # GitHub assigns the squash ID during integration. Authenticate it against
    # the merged PR and main in require_current_pr before exporting any tree.
    sha = event["after"] if landed else merge
    revisions = [base, head, merge] + ([sha] if landed else [])
    if (not re.fullmatch("[1-9][0-9]{0,9}", number)
            or base != "9f62349d8ba5375e031baea4e2ffa3d40aae4000"
            or env.get("NICO_CANDIDATE_ROUTE") != f"{head}:{tree}:{digest}"
            or {PARENT, PAYLOAD}.intersection(revisions) or tree in (PARENT_TREE, PAYLOAD_TREE)
            or len(set(revisions)) != len(revisions)
            or any(not re.fullmatch("[0-9a-f]{40}", x) or x == "0"*40 for x in [*revisions, tree])
            or not re.fullmatch("[0-9a-f]{64}", digest)):
        raise ValueError("release-identities")
    _verify_checkout(env, event, git, ref, sha, tree, digest,
                     base if landed else "0"*40, [base] if landed else [base, head])
    return number, base, head, sha, tree, merge


def checked_candidate(env, event, git):
    # External routing pin only. Neither the event nor this checkout authorizes a push.
    pin = env.get("NICO_CANDIDATE_ROUTE", "")
    if not re.fullmatch(r"[0-9a-f]{40}:[0-9a-f]{40}:[0-9a-f]{64}", pin):
        raise ValueError("candidate-route")
    sha, tree, digest = pin.split(":")
    if env["GITHUB_REF"] != CANDIDATE_REF or any(not field.strip("0") for field in (sha, tree, digest)):
        raise ValueError("candidate-identity")
    if sha in (PARENT, PAYLOAD) or tree in (PARENT_TREE, PAYLOAD_TREE):
        raise ValueError("control-child-required")
    # Read raw parent headers even in the depth-one Qt checkout.
    _verify_checkout(env, event, git, CANDIDATE_REF, sha, tree, digest, "0"*40, [PARENT])


def _verify_checkout(env, event, git, ref, sha, tree, digest, before, expected_parents):
    fixed = {"GITHUB_REPOSITORY": REPO, "GITHUB_REPOSITORY_ID": "1282576027",
             "GITHUB_EVENT_NAME": "push", "GITHUB_RUN_ATTEMPT": "1",
             "GITHUB_ACTOR": "BoneManTGRM", "GITHUB_ACTOR_ID": "235159333",
             "GITHUB_TRIGGERING_ACTOR": "BoneManTGRM", "GITHUB_SHA": sha,
             "GITHUB_WORKFLOW_SHA": sha, "GITHUB_WORKFLOW_REF": f"{REPO}/{WORKFLOW}@{ref}"}
    if (any(env.get(k) != v for k, v in fixed.items()) or env.get("GITHUB_HEAD_REF")
            or event["repository"]["full_name"] != REPO or event["repository"]["id"] != 1282576027
            or event["sender"]["id"] != 235159333 or event["sender"]["login"] != "BoneManTGRM"
            or event["ref"] != ref or event["created"] is not (ref != MAIN)
            or event["forced"] is not False or event["deleted"] is not False
            or event["before"] != before or event["after"] != sha):
        raise ValueError("release-push")
    headers = git("cat-file", "commit", "HEAD").split(b"\n\n", 1)[0].splitlines()
    parents = [line[7:].decode("ascii") for line in headers if line.startswith(b"parent ")]
    if (git("rev-parse", "HEAD").strip().decode() != sha
            or parents != expected_parents
            or git("rev-parse", "HEAD^{tree}").strip().decode() != tree
            or git("rev-parse", "HEAD:nico").strip().decode() != PRODUCT
            or git("rev-parse", "HEAD:tests").strip().decode() != FIXTURES
            or sha256(git("cat-file", "blob", "HEAD:" + WORKFLOW)).hexdigest() != digest):
        raise ValueError("release-checkout")


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def require_current_pr(env, binding):
    number, base, head, sha, tree, merge = binding
    landed = env["GITHUB_REF"] == MAIN
    token = env["NICO_PR_READ"]
    if not token:
        raise ValueError("missing-pr-reader")

    def read(path):
        url = f"https://api.github.com/repos/{REPO}/{path}"
        req = Request(url, headers={"Authorization": "Bearer " + token, "Accept": "application/vnd.github+json"})
        with build_opener(_NoRedirect()).open(req, timeout=15) as response:
            if response.status != 200 or response.geturl() != url:
                raise ValueError("release-readback")
            return json.load(response)

    def require_ref(ref, expected):
        row = read("git/ref/" + ref.removeprefix("refs/"))
        if row["ref"] != ref or row["object"]["type"] != "commit" or row["object"]["sha"] != expected:
            raise ValueError("stale-release-ref")

    require_ref(MAIN, sha if landed else base)
    if not landed:
        require_ref(MIRROR, sha)
        require_ref(f"refs/pull/{number}/merge", sha)
        require_ref("refs/heads/" + CANDIDATE, head)
    # Squash checkouts need not contain the original head or its parent.
    candidate = read("git/commits/" + head)
    if (candidate["sha"] != head or candidate["tree"]["sha"] != tree
            or [p["sha"] for p in candidate["parents"]] != [PARENT]):
        raise ValueError("release-payload-lineage")
    for revision, expected_tree, parent in (
        (PARENT, PARENT_TREE, "123547a9a87e838b35f3a0dd1bed3e6de70b3a2e"),
        ("123547a9a87e838b35f3a0dd1bed3e6de70b3a2e", "c39e95c8827ab82a7811a7050806c215d2096a5c", PAYLOAD),
        (PAYLOAD, PAYLOAD_TREE, "dcee4adf5112bc870925c49679936b0cc851b304"),
        ("dcee4adf5112bc870925c49679936b0cc851b304", "ab1e9af4116b31d74f3287edda6ca8e6366e67ce", "a69d94bee3500b698a4b4ec973e6495f4fc7a06e"),
        ("a69d94bee3500b698a4b4ec973e6495f4fc7a06e", "af690e08bfb5804b6c29a4e76ed04486c804e6e1", base),
    ):
        payload = read("git/commits/" + revision)
        if (payload["sha"] != revision or payload["tree"]["sha"] != expected_tree
                or [r["sha"] for r in payload["parents"]] != [parent]):
            raise ValueError("release-payload-lineage")
    test_merge = read("git/commits/" + merge)
    if (test_merge["sha"] != merge or test_merge["tree"]["sha"] != tree
            or [p["sha"] for p in test_merge["parents"]] != [base, head]):
        raise ValueError("test-merge-lineage")
    pr = read("pulls/" + number)
    if (pr["number"] != int(number) or pr["draft"] is not False or pr["merged"] is not landed
            or pr["state"] != ("closed" if landed else "open") or pr["merge_commit_sha"] != sha
            or pr["base"]["ref"] != "main" or pr["base"]["sha"] != base
            or pr["head"]["ref"] != CANDIDATE or pr["head"]["sha"] != head
            or any(pr[k]["repo"]["full_name"] != REPO or pr[k]["repo"]["id"] != 1282576027
                   for k in ("base", "head"))):
        raise ValueError("release-pr")
