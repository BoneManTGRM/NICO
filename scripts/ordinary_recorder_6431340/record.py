"""One sealed writer run. No application imports, retries, redirects or token mint."""
import base64
import hmac
import http.client
import json
import os
import re
import ssl
import zlib
from datetime import datetime, timezone

from . import plan as p, protected as v

need = v._need
ROOT = "/repos/" + p.REPO
LOCK = "aabb19d34a4145f755961b6d85822783f532caf6b18e4f525f6cf360c01b1036"
APP = "6e0e9bb1a9188c087ea34a105322962409ff513c0eb16d1f0d93c3f27031b15a"
STAGE = "closed"


def now():
    return datetime.now(timezone.utc)


def canon(x):
    return json.dumps(x, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def parse(data):
    def reject(_):
        raise ValueError
    return json.loads(data, object_pairs_hook=v._object, parse_constant=reject)


def number(n):
    need(v._pos(n), "id")
    return str(n)


def api(token, path, body=None):
    # Single direct request. No proxy environment, automatic retry or Location.
    method = "GET" if body is None else "POST"
    need(path.startswith("/") and not path.startswith("//") and
         re.fullmatch(r"[A-Za-z0-9_./?=&-]+", path) and ".." not in path, "path")
    headers = {"Authorization": "Bearer " + token, "User-Agent": "nico-recorder-6431340",
               "Accept": "application/vnd.github+json", "Cache-Control": "no-cache",
               "X-GitHub-Api-Version": "2022-11-28", "Content-Type": "application/json"}
    conn = http.client.HTTPSConnection("api.github.com", timeout=12,
                                       context=ssl.create_default_context())
    try:
        conn.request(method, path, None if body is None else canon(body), headers)
        reply = conn.getresponse()
        need(reply.status == (200 if method == "GET" else 201), "response")
        need('rel="next"' not in (reply.getheader("Link") or ""), "truncated")
        data = reply.read(4_000_001)
        need(len(data) <= 4_000_000, "size")
        return parse(data)
    finally:
        conn.close()


def packet(get, record):
    v._exact(record, {"pin", "archive_b64", "protection_b64"})
    pin = v.CommissionedIssuer(**record["pin"])
    rid = number(pin.run_id)
    need(v._hex(pin.issuer_sha, 40) and
         re.fullmatch(r"release/ordinary-[A-Za-z0-9_-]+", pin.issuer_ref)
         and pin.issuer_ref != p.BRANCH, "issuer")
    url = "/actions/runs/" + rid
    jobs = get(url + "/attempts/1/jobs?per_page=100")
    need(jobs["total_count"] == len(jobs["jobs"]) == 4, "jobs")
    need(get("/git/ref/heads/" + pin.issuer_ref)["object"]["sha"] == pin.issuer_sha, "issuer_head")
    row = dict(pin=pin, run=get(url), jobs=jobs["jobs"], reviews=get(url + "/approvals"),
               commit=get("/git/commits/" + pin.issuer_sha),
               artifact=get("/actions/artifacts/" + number(pin.artifact_id)),
               archive=base64.b64decode(record["archive_b64"], validate=True),
               independently_acquired_protection_readback=base64.b64decode(
                   record["protection_b64"], validate=True))
    v.read_protected_issuer(now=now(), **row)
    return row


def contexts(get, sha, controls):
    # Exact approved provider IDs and results, no status-name substitution.
    expected = controls["checks"]
    v._exact(expected, {"contexts", "observations"})
    rows = []
    for suffix, key, source in (("/check-runs?filter=latest&per_page=100", "check_runs", "check"),
                                ("/status?per_page=100", "statuses", "status")):
        data = get("/commits/" + sha + suffix)
        need(len(data[key]) == data["total_count"], "coverage")
        for row in data[key]:
            name = row["name" if source == "check" else "context"]
            if name not in expected["contexts"]:
                continue
            if source == "check":
                need(row["head_sha"] == sha and row["status"] == "completed"
                     and row["conclusion"] == "success", "check")
                actor = row["app"]["id"]
            else:
                need(data["sha"] == sha and row["state"] == "success", "status")
                actor = row["creator"]["id"]
            need(v._pos(actor) and v._pos(row["id"]), "actor")
            rows.append([name, source, row["id"], actor])
    need(sorted(rows) == expected["observations"] and
         sorted(set(r[0] for r in rows)) == expected["contexts"] and rows, "contexts")


def green(get, m, final):
    for name in p.NEEDED:
        item = m["workflows"][name]
        match = re.fullmatch(r"https://github.com/BoneManTGRM/NICO/actions/runs/([1-9][0-9]*)",
                             item.get("html_url", ""))
        rid = item["id"] if name in v.PROOF_PATHS else int(match.group(1))
        r = get("/actions/runs/" + number(rid))
        need(r["repository"]["id"] == r["head_repository"]["id"] == p.RID and
             r["head_sha"] == m["release_sha"] and r["name"] == name and
             r["run_attempt"] == item["run_attempt"] and r["status"] == "completed"
             and r["conclusion"] == "success" and r["id"] == rid, "workflow")
        if name in v.PROOF_PATHS:
            f = final["proofs"][name]
            need(r["workflow_id"] == f["workflow_id"] and r["path"] == v.PROOF_PATHS[name]
                 and r["check_suite_id"] == f["suite_id"] and r["head_branch"] == "main"
                 and r["event"] == "workflow_dispatch" and r["run_attempt"] == 1, "proof")
            a = get("/actions/artifacts/" + number(f["artifact_id"]))
            need(a["id"] == f["artifact_id"] and a["digest"] == "sha256:" + f["artifact_sha256"]
                 and a["expired"] is False and a["workflow_run"]["id"] == rid, "proof_artifact")


def load():
    encoded = os.environ.pop("NICO_ENVELOPE")
    need(0 < len(encoded) < 48000, "size")
    z = zlib.decompressobj()
    raw = z.decompress(base64.b64decode(encoded, validate=True), 2_000_001)
    need(z.eof and not z.unused_data and len(raw) <= 2_000_000, "envelope")
    b = v._exact(parse(raw), {"schema", "writer", "principal", "packets", "manifest",
                              "checks", "consumers", "custody"})
    need(b["schema"] == "nico.recorder.6431340.v1" and raw == canon(b), "canonical")
    return b, v._sha(raw)


def main():
    global STAGE
    STAGE = "admission"
    need(os.getenv("RUNNER_DEBUG") != "1", "debug")
    b, digest = load()
    writer, m, pr, custody = (b[k] for k in ("writer", "manifest", "principal", "custody"))
    read = os.environ.pop("NICO_READ")
    release = os.environ["NICO_RELEASE"]
    rid = number(writer["run_id"])
    code = writer["sha"]
    need(v._hex(code, 40) and code == os.environ["GITHUB_SHA"] and
         release == m["release_sha"] and v._hex(release, 40) and code != release and
         os.environ["GITHUB_RUN_ID"] == rid and os.environ["GITHUB_RUN_ATTEMPT"] == "1"
         and os.environ["GITHUB_WORKFLOW_SHA"] == code and
         os.environ["GITHUB_REF"] == "refs/heads/" + p.BRANCH, "edition")
    need(custody["lock_receipt"] == LOCK and custody["app_receipt"] == APP
         and all(v._hex(custody[k], 64) for k in
                 ("effective_scope", "issuance", "token_sha256", "protection", "environment"))
         and custody["installation_id"] == p.INSTALLATION and
         custody["repository_ids"] == [p.RID] and custody["permissions"] ==
         {"deployments": "write", "metadata": "read"}, "custody")
    get = lambda suffix: api(read, ROOT + suffix)
    run_url = "/actions/runs/" + rid
    comment = "NICO-6431340 " + rid + " " + release + " " + digest

    def approved():
        reviews = get(run_url + "/approvals")
        need(len(reviews) == 1 and reviews[0]["comment"] == comment and
             reviews[0]["user"]["id"] == p.OWNER and reviews[0]["state"] == "approved"
             and [e["id"] for e in reviews[0]["environments"]] == [p.ENVIRONMENT], "approval")
        return reviews

    approved()
    p.identity(**pr)
    need(v._hex(writer["tree"], 40) and v._pos(writer["suite_id"]) and
         v._pos(writer["workflow_id"]) and get("/git/commits/" + code)["tree"]["sha"] == writer["tree"] and
         get("/git/commits/" + release)["tree"]["sha"] == writer["release_tree"], "trees")
    need(len(b["packets"]) == 3, "issuers")
    packets = tuple(packet(get, item) for item in b["packets"])
    final, _ = v.read_protected_issuer(now=now(), **packets[1])
    auth, _ = v.read_protected_issuer(now=now(), **packets[2])
    need(auth["writer_run_id"] == writer["run_id"] and
         auth["writer_workflow_id"] == writer["workflow_id"] and
         auth["release_tree"] == writer["release_tree"] and
         v._ts(auth["expires_at"]) < v._ts(custody["expires_at"]), "authorization")
    need(all(x["passed"] is True for x in m["checks"]) and m["checks"] and
         all(m["providers"][k]["passed"] is True for k in ("railway", "vercel"))
         and m["backend"]["readiness_status"] == "ready"
         and m["backend"]["readiness_blockers"] == []
         and v._exact(m["backend"]["readiness_warnings"], {"ids","omitted"}),
         "gate")
    effects = v._exact(b["consumers"], {"release_sha", "release_tree", "workflows_sha256",
                      "hooks_sha256", "integrations_sha256", "disposition_sha256",
                      "unapproved_effects"})
    need(effects["release_sha"] == release and effects["release_tree"] == writer["release_tree"]
         and effects["unapproved_effects"] == [] and all(
             v._hex(effects[k], 64) for k in effects if k.endswith("_sha256")), "consumers")
    done = {}

    def compare():
        reads = {}

        def remember(path):
            reads[p.BASE + path] = get(path)
            return reads[p.BASE + path]

        for kind in ("deployment", "status"):
            if kind in done:
                url = done[kind]["object"]["url"]
                need(url.startswith(p.BASE + "/deployments/"), "url")
                remember(url[len(p.BASE):])
        if "deployment" in done:
            remember("/deployments/" + number(done["deployment"]["object"]["id"]) + "/statuses?per_page=1")
        green(get, m, final)
        contexts(get, release, b)
        for label in ("lock", "seal"):
            original = pr[label]
            live = get("/rulesets/" + number(original["id"]))
            for field in ("id", "name", "target", "enforcement", "source", "source_type",
                          "conditions", "rules", "updated_at"):
                need(live[field] == original[field], "protection_drift")
            need(("bypass_actors" not in live or live["bypass_actors"] == []) and
                 ("current_user_can_bypass" not in live or live["current_user_can_bypass"] == "never"),
                 "bypass")
        for ref in (p.BRANCH, "main"):
            remember("/git/ref/heads/" + ref)
        remember("/git/commits/" + release)
        r = remember(run_url)
        need(r["event"] == "workflow_dispatch" and r["head_sha"] == code and
             r["workflow_id"] == writer["workflow_id"] and r["check_suite_id"] == writer["suite_id"]
             and v._ts(r["created_at"]) <= v._ts(auth["issued_at"]), "run")
        return p.compare(manifest=m, packets=packets, reads=reads, principal=pr, reviews=approved(),
                         checks_sha256=v._sha(canon(b["checks"])),
                         consumers_sha256=v._sha(canon(b["consumers"])),
                         contexts=b["checks"]["contexts"],
                         created=done.get("deployment"), success=done.get("status"))

    STAGE = "preflight"
    if os.environ["NICO_PHASE"] == "preflight":
        compare()
        return
    need(os.environ["NICO_PHASE"] == "record", "phase")
    token = os.environ.pop("NICO_INSTALLATION")
    need(token and token != read and hmac.compare_digest(v._sha(token.encode()), custody["token_sha256"]),
         "token")
    compare()
    selection = api(token, "/installation/repositories?per_page=100")
    need(selection["total_count"] == 1 and
         [(a["id"], a["full_name"]) for a in selection["repositories"]] == [(p.RID, p.REPO)],
         "token_scope")
    existing = get("/deployments?sha=" + release + "&environment=production&per_page=100")
    need(type(existing) is list and all(
        isinstance(d.get("payload"), dict) and
        d["payload"].get("artifact_schema") != "nico.last_known_good.v1" for d in existing), "prior_record")
    for index, kind in enumerate(("deployment", "status")):
        STAGE = "before_" + kind
        result = compare()
        need(result["pending"] == kind and result["run"] == writer["run_id"], "order")
        url = p.BASE + "/deployments"
        if index:
            url += "/" + number(done["deployment"]["object"]["id"]) + "/statuses"
        need(result["url"] == url and now() < v._ts(auth["expires_at"]), "target")
        STAGE = "uncertain_" + kind
        obj = api(token, url[len("https://api.github.com"):], result["body"])
        need(type(obj) is dict and v._pos(obj["id"]) and
             obj["url"] == url + "/" + number(obj["id"]), "post_identity")
        exchange = dict(method="POST", url=url, body=result["body"], http=201, object=obj)
        exchange["exchange_sha256"] = v._sha(canon(exchange))
        done[kind] = exchange
        # Only provider object IDs and canonical commitments leave this step.
        print("NICO_201", kind, number(obj["id"]), exchange["exchange_sha256"], flush=True)
    STAGE = "postcheck"
    need(compare()["pending"] == "independent_protected_readback", "readback")
    print("NICO_PENDING_INDEPENDENT_READBACK", rid, digest, flush=True)
