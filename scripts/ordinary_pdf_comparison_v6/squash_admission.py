"""Route exact release pushes only. Independent publisher policy must agree."""
from hashlib import sha256
import json
import re
from urllib.request import HTTPRedirectHandler, Request, build_opener

REPO = "BoneManTGRM/NICO"
MIRROR = "refs/heads/release/ordinary-test-merge"
MAIN = "refs/heads/main"
CANDIDATE = "release/ordinary-candidate-recovery"
WORKFLOW = ".github/workflows/nico-ci.yml"
PRODUCT = "5b16cc4bac1a392aa5594e4fd3c169115e3d8912"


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
            or base != "bb832500af802c18477fbc24eb6577930008a257"
            or len(set(revisions)) != len(revisions)
            or any(not re.fullmatch("[0-9a-f]{40}", x) or x == "0"*40 for x in [*revisions, tree])
            or not re.fullmatch("[0-9a-f]{64}", digest)):
        raise ValueError("release-identities")
    fixed = {"GITHUB_REPOSITORY": REPO, "GITHUB_REPOSITORY_ID": "1282576027",
             "GITHUB_EVENT_NAME": "push", "GITHUB_RUN_ATTEMPT": "1",
             "GITHUB_ACTOR": "BoneManTGRM", "GITHUB_ACTOR_ID": "235159333",
             "GITHUB_TRIGGERING_ACTOR": "BoneManTGRM", "GITHUB_SHA": sha,
             "GITHUB_WORKFLOW_SHA": sha, "GITHUB_WORKFLOW_REF": f"{REPO}/{WORKFLOW}@{ref}"}
    if (any(env.get(k) != v for k, v in fixed.items()) or env.get("GITHUB_HEAD_REF")
            or event["repository"]["full_name"] != REPO or event["repository"]["id"] != 1282576027
            or event["sender"]["id"] != 235159333 or event["sender"]["login"] != "BoneManTGRM"
            or event["ref"] != ref or event["created"] is not (not landed)
            or event["forced"] is not False or event["deleted"] is not False
            or event["before"] != (base if landed else "0"*40) or event["after"] != sha):
        raise ValueError("release-push")
    headers = git("cat-file", "commit", "HEAD").split(b"\n\n", 1)[0].splitlines()
    parents = [line[7:].decode("ascii") for line in headers if line.startswith(b"parent ")]
    if (git("rev-parse", "HEAD").strip().decode() != sha
            or parents != ([base] if landed else [base, head])
            or git("rev-parse", "HEAD^{tree}").strip().decode() != tree
            or git("rev-parse", "HEAD:nico").strip().decode() != PRODUCT
            or sha256(git("cat-file", "blob", "HEAD:" + WORKFLOW)).hexdigest() != digest):
        raise ValueError("release-checkout")
    return number, base, head, sha, tree


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def require_current_pr(env, binding):
    number, base, head, sha, _ = binding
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
    pr = read("pulls/" + number)
    if (pr["number"] != int(number) or pr["draft"] is not False or pr["merged"] is not landed
            or pr["state"] != ("closed" if landed else "open") or pr["merge_commit_sha"] != sha
            or pr["base"]["ref"] != "main" or pr["base"]["sha"] != base
            or pr["head"]["ref"] != CANDIDATE or pr["head"]["sha"] != head
            or any(pr[k]["repo"]["full_name"] != REPO or pr[k]["repo"]["id"] != 1282576027
                   for k in ("base", "head"))):
        raise ValueError("release-pr")
