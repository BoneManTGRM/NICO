"""Offline two-step request planner only. No token, HTTP, issuer enrollment or CLI.

For an independently controlled recorder checkout. A plan is never permission
to send. Inputs and GET snapshots must be independently authenticated. No
application checkout, status-only inference or use of GITHUB_TOKEN to write.
"""
import json
from datetime import datetime, timezone
from urllib.parse import urlsplit
from . import protected as proof

REPO = "BoneManTGRM/NICO"
RID, OWNER = 1282576027, 235159333
APP, INSTALLATION, ENVIRONMENT = 6431340, 198490884, 32391717630
SLUG = "nico-deployment-recorder"
BOT, NODE = 374668546, "BOT_kgDOFlT9Ag"
ENV_NAME = "nico-production-recorder"
BRANCH = "release/ordinary-recorder-6431340"
PATH = ".github/workflows/ordinary-recorder-6431340.yml"
BASE = "https://api.github.com/repos/" + REPO
NEEDED = frozenset(proof.PROOF_PATHS) | {"NICO CI", "Node.js CI", "CodeQL Advanced",
    "Audit Evidence", "Security Audit Evidence", "Remediation Evidence"}
need = proof._need


READ = {k: "read" for k in ("actions", "contents", "deployments", "checks", "statuses")}


def _protections(lock, seal, policies, admin_bypass, ui):
    """Compare complete owner readbacks. Never infer custody or seal time from an ID."""
    need(admin_bypass is False, "environment_bypass")
    need(len(policies) == 1 and policies[0]["name"] == BRANCH
         and policies[0]["type"] == "branch", "environment_branch")
    need(lock["id"] == 30831475 and lock["node_id"] == "RRS_lACqUmVwb3NpdG9yec5Mco6bzgHWc3M"
         and lock["id"] != seal["id"], "separate_seal")
    proof._exact(ui, {str(lock["id"]), str(seal["id"])})
    for row, expected in ((lock, {"deletion", "update", "non_fast_forward"}),
                          (seal, {"creation"})):
        # A separately owner-bound full UI observation is required even if REST
        # returns the fields. Never insert inferred values into an original.
        panel = proof._exact(ui[str(row["id"])], {"id","bypass_count","receipt_sha256"})
        need(panel["id"] == row["id"] and type(panel["bypass_count"]) is int
             and panel["bypass_count"] == 0 and proof._hex(panel["receipt_sha256"],64),
             "ui_bypass")
        need(proof._pos(row["id"]) and row["target"] == "branch"
             and row["source_type"] == "Repository" and row["source"] == REPO
             and row["enforcement"] == "active" and ("bypass_actors" not in row or row["bypass_actors"] == [])
             and ("current_user_can_bypass" not in row or row["current_user_can_bypass"] == "never")
             and row["conditions"] == {"ref_name": {
                 "include": ["refs/heads/" + BRANCH], "exclude": []}}
             and len(row["rules"]) == len(expected)
             and {r["type"] for r in row["rules"]} == expected, "ref_unsealed")


def identity(app, bot, installation, environment, repositories, *,
             lock, seal, policies, admin_bypass, workflow, ui):
    """Only the selected App and owner environment. Full pagination upstream."""
    _protections(lock, seal, policies, admin_bypass, ui)
    # Independently parsed, duplicate-free GitHub workflow at the exact sealed SHA.
    # A deployment:false job retains reviewer approval. No ambient write token.
    need(workflow["permissions"] == {} and type(workflow["on"]) is dict
         and set(workflow["on"]) == {"workflow_dispatch"}
         and set(workflow["jobs"]) == {"record"}, "recorder_surface")
    job = workflow["jobs"]["record"]
    env = job["environment"]
    need(env["name"] == ENV_NAME and env["deployment"] is False and
         job.get("permissions") == READ and "uses" not in job and
         "strategy" not in job and job.get("continue-on-error", False) is False,
         "automatic_deployment")
    need(app["id"] == installation["app_id"] == APP and
         installation["id"] == INSTALLATION and installation["account"]["id"] == OWNER and
         installation["repository_selection"] == "selected" and
         installation["suspended_at"] is None and
         installation["permissions"] == {"metadata":"read", "deployments":"write"}, "installation")
    need([(r["id"], r["full_name"]) for r in repositories] == [(RID, REPO)], "selection")
    need(app["slug"] == SLUG and bot["login"] == app["slug"] + "[bot]" and bot["type"] == "Bot"
         and proof._pos(bot["id"]) and bot["id"] == BOT and bot["node_id"] == NODE, "app_actor")
    need(environment["id"] == ENVIRONMENT and environment["name"] == ENV_NAME and
         environment["deployment_branch_policy"] == {
             "protected_branches": False, "custom_branch_policies": True}, "environment")
    rules = [p for p in environment["protection_rules"] if p["type"] == "required_reviewers"]
    need(all(p["type"] == "required_reviewers" or
             (p["type"] == "wait_timer" and p.get("wait_timer") == 0)
             for p in environment["protection_rules"]), "environment_rules")
    need(len(rules) == 1 and [(v["type"], v["reviewer"]["id"])
          for v in rules[0]["reviewers"]] == [("User", OWNER)], "reviewer")
    # Only Cody may initiate AND approve. A self-review ban makes this run ineligible.
    need(rules[0].get("prevent_self_review") is False, "owner_review_not_eligible")
    return {"actor": bot["id"], "environment": environment["name"], "authorized": False}


def _actor(obj, actor):
    need(obj["creator"]["id"] == actor == BOT and obj["creator"]["type"] == "Bot", "wrong_creator")
    app = obj.get("performed_via_github_app")
    if app is not None:
        need(app["id"] == APP, "wrong_app")


def _current(manifest, packets, reads, principal, reviews, checks_sha256, consumers_sha256, contexts):
    now = datetime.now(timezone.utc)
    edition, run, auth, start, end = proof.validate_record_authority(
        manifest, packets=packets, now=now, get=reads.__getitem__)
    sha = edition["release_sha"]
    ctl = edition["controls"]
    p = identity(**principal)
    need(ctl["actor_type"] == "Bot" and ctl["actor_id"] == p["actor"] and
         ctl["app_id"] == APP and ctl["required_contexts"] == contexts and
         ctl["checks_sha256"] == checks_sha256 and ctl["consumers_sha256"] == consumers_sha256,
         "controls")
    need(all(run["id"] != p["pin"].run_id for p in packets), "writer_reuse")
    need(run["path"] == PATH and run["head_branch"] == BRANCH and
         run["status"] == "in_progress" and run["conclusion"] is None, "writer")
    need(reads[BASE + "/git/ref/heads/" + BRANCH]["object"]["sha"] == run["head_sha"]
         and reads[BASE + "/git/ref/heads/main"]["object"]["sha"] == sha, "head")
    commit = reads[BASE + "/git/commits/" + sha]
    need(commit["sha"] == sha and commit["tree"]["sha"] == edition["release_tree"], "tree")
    need(len(reviews) == 1 and reviews[0]["state"] == "approved" and
         reviews[0]["user"]["id"] == OWNER and reviews[0]["user"]["type"] == "User" and
         [(e["id"], e["name"]) for e in reviews[0]["environments"]] ==
         [(ENVIRONMENT, p["environment"])], "run_review")
    need(manifest["artifact_schema"] == "nico.production_release_gate.v1" and
         manifest["manifest_sha256"] == proof._sha(json.dumps(
             {k: v for k, v in manifest.items() if k != "manifest_sha256"},
             sort_keys=True, separators=(",", ":"), allow_nan=False).encode()), "manifest_digest")
    need(manifest["status"] == "ready" and manifest["blockers"] == [] and
         manifest["client_delivery_allowed"] is False and
         all(manifest[k]["commit"] == sha for k in ("backend", "frontend")), "pre_record")
    for name in NEEDED:
        row = manifest["workflows"][name]
        need(row["status"] == "completed" and row["conclusion"] == "success"
             and row["head_sha"] == sha, "workflow")
    for k in ("frontend_origin", "backend_origin"):
        u = urlsplit(edition[k])
        need(u.scheme == "https" and u.hostname and u.netloc == u.hostname and
             edition[k] == "https://" + u.hostname, "origin")
    need(start < now < end, "time")
    return edition, run["id"], auth, start, end


def _deployment(edition):
    sha = edition["release_sha"]
    return {"ref": sha, "auto_merge": False,
            "required_contexts": list(edition["controls"]["required_contexts"]),
            "environment": "production", "production_environment": True,
            "transient_environment": False,
            "payload": {"artifact_schema": "nico.last_known_good.v1", "release_sha": sha,
                        **{k: edition[k] for k in ("release_identity_sha256",
                                                    "frontend_origin", "backend_origin")}}}


def compare(*, manifest, packets, reads, principal, reviews, checks_sha256,
            consumers_sha256, contexts, created=None, success=None):
    """Three protected issuer packets. Recheck before each separately authorized step.
    'created' and 'success' are original authenticated exchanges, never synthetic IDs.
    No network or permission-bearing return value. Any ambiguity means stop.
    """
    e, run, auth, start, end = _current(manifest, packets, reads, principal, reviews,
                                       checks_sha256, consumers_sha256, contexts)
    url = BASE + "/deployments"
    body = _deployment(e)
    result = {"authorized": False, "run": run, "authorization_sha256": auth}
    need(success is None or created is not None, "sequence")
    for kind, exchange in (("deployment", created), ("status", success)):
        if exchange is None:
            need(datetime.now(timezone.utc) < end, "expired")
            return dict(result, pending=kind, url=url, body=body)
        need(type(exchange["http"]) is int and exchange["url"] == url and exchange["method"] == "POST" and
             json.dumps(exchange["body"], sort_keys=True) == json.dumps(body, sort_keys=True) and exchange["http"] == 201 and
             proof._hex(exchange["exchange_sha256"], 64), "exchange")
        obj = exchange["object"]
        oid = obj["id"]
        need(proof._pos(oid) and obj["url"] == url + "/" + str(oid), "object")
        observed = reads[obj["url"]]
        for item in (obj, observed):
            _actor(item, e["controls"]["actor_id"])
            need(item["id"] == oid and item["url"] == obj["url"] and
                 item["repository_url"] == BASE and item["environment"] == "production"
                 and start < proof._ts(item["created_at"]) <= datetime.now(timezone.utc) < end,
                 "readback")
            if kind == "deployment":
                need(item["sha"] == e["release_sha"] and item["payload"] == body["payload"]
                     and item["transient_environment"] is False and
                     item["production_environment"] is True, "deployment")
            else:
                need(item["deployment_url"] == created["object"]["url"] and
                     item["state"] == "success" and item["log_url"] == body["log_url"]
                     and item["environment_url"] == e["frontend_origin"] and
                     proof._ts(created["object"]["created_at"]) <= proof._ts(item["created_at"]),
                     "status")
        need(obj["created_at"] == observed["created_at"], "timestamp")
        result[kind] = {"object_id": oid, "http": 201,
                        "exchange_sha256": exchange["exchange_sha256"]}
        if kind == "deployment":
            url = obj["url"] + "/statuses"
            if success is None:
                need(reads[url + "?per_page=1"] == [], "intervening_status")
            body = {"state": "success", "auto_inactive": False,
                    "environment": "production", "environment_url": e["frontend_origin"],
                    "log_url": "https://github.com/" + REPO + "/actions/runs/" + str(run)}
        else:
            need(reads[url + "?per_page=1"] == [observed] and
                 created["exchange_sha256"] != exchange["exchange_sha256"], "latest")
    return dict(result, pending="independent_protected_readback")
