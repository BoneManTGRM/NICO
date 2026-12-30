"""Strict protected publication readback for the post-promotion release gates.

This module validates evidence, never issues approval or grants a production
action. A commissioning pin must be supplied by the independently controlled
NICO publisher enrollment, not a workflow input, candidate environment,
commit status, or this module's own checkout. The default remains HOLD.
"""
from __future__ import annotations

import hashlib
import io
import json
import re
import zipfile
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any

REPOSITORY = "BoneManTGRM/NICO"
REPOSITORY_ID = 1282576027
OWNER_ID = 235159333
PROOF_PATHS = {
    "Frontend Production Release Proof": ".github/workflows/frontend-production-release-proof.yml",
    "Spanish Comprehensive Production Proof": ".github/workflows/spanish-comprehensive-production-proof.yml",
}
_MAX_ZIP = 2_000_000
_MAX_JSON = 250_000


class EvidenceDenied(ValueError):
    pass


def _need(condition: Any, code: str) -> None:
    if not condition:
        raise EvidenceDenied(code)


def _hex(value: Any, length: int) -> bool:
    return isinstance(value, str) and bool(re.fullmatch("[0-9a-f]{" + str(length) + "}", value)) and value != "0" * length


def _pos(value: Any) -> bool:
    return type(value) is int and value > 0


def _ts(value: Any) -> datetime:
    _need(isinstance(value, str) and bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", value)), "timestamp")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _object(pairs):
    result = {}
    for key, value in pairs:
        _need(key not in result, "duplicate_json_key")
        result[key] = value
    return result


def _exact(row: Any, names: set[str]) -> dict:
    _need(isinstance(row, dict) and set(row) == names, "schema_fields")
    return row


def _json_from_zip(raw: bytes, member: str) -> dict:
    _need(type(raw) is bytes and 0 < len(raw) <= _MAX_ZIP, "archive_limit")
    with zipfile.ZipFile(io.BytesIO(raw)) as z:
        entries = z.infolist()
        _need(len(entries) == 1 and entries[0].filename == member and
              not entries[0].is_dir() and 0 < entries[0].file_size <= _MAX_JSON and
              entries[0].flag_bits & 1 == 0, "archive_members")
        body = z.read(entries[0])
    _need(len(body) <= _MAX_JSON, "body_limit")
    value = json.loads(body, object_pairs_hook=_object,
                       parse_constant=lambda _: (_ for _ in ()).throw(EvidenceDenied("nonfinite_json")))
    _need(isinstance(value, dict), "body_object")
    return value


@dataclass(frozen=True)
class CommissionedIssuer:
    """Exact pin retained by an independent owner-approved authority.

    Construction is not authentication. Callers must obtain this pin through
    independent commissioning, and authenticated GitHub readbacks must be
    acquired from the exact repository (no candidate-supplied metadata).
    """
    issuer_sha: str
    issuer_tree: str
    issuer_ref: str
    workflow_id: int
    workflow_path: str
    run_id: int
    suite_id: int
    event: str
    admit_environment_id: int
    verdict_environment_id: int
    publication_job_ids: tuple[int, int, int, int]
    artifact_id: int
    artifact_name: str
    archive_sha256: str
    archive_size: int
    receipt_filename: str
    protection_readback_sha256: str
    expires_at: str


def read_protected_issuer(*, pin: CommissionedIssuer, run: dict, commit: dict,
                          reviews: list, jobs: list, artifact: dict, archive: bytes,
                          independently_acquired_protection_readback: bytes,
                          now: datetime) -> tuple[dict, str]:
    """Authenticate exact provider metadata/bytes against a trusted pin.

    The protection readback must already qualify owner-created enrollment,
    sealed ref, continuous protection for the issuance interval, zero bypasses,
    exact workflow source and independently controlled review. This module
    binds that externally verified record by its exact bytes; it cannot make
    a raw untrusted digest or asserted readback into a trusted commissioning.
    """
    _need(type(pin) is CommissionedIssuer and all(_hex(x,40) for x in (pin.issuer_sha,pin.issuer_tree))
          and pin.issuer_ref.startswith("release/ordinary-") and
          pin.workflow_path.startswith(".github/workflows/") and pin.event in {"push","workflow_dispatch"}
          and all(_pos(x) for x in (pin.workflow_id,pin.run_id,pin.suite_id,pin.admit_environment_id,
                                  pin.verdict_environment_id,pin.artifact_id,pin.archive_size,*pin.publication_job_ids))
          and len(set(pin.publication_job_ids)) == 4 and pin.admit_environment_id != pin.verdict_environment_id
          and _hex(pin.archive_sha256,64) and _hex(pin.protection_readback_sha256,64), "issuer_pin")
    _need(now.tzinfo is not None and now.astimezone(timezone.utc) < _ts(pin.expires_at), "issuer_expired")
    _need(type(independently_acquired_protection_readback) is bytes and
          _sha(independently_acquired_protection_readback) == pin.protection_readback_sha256, "protection_readback")
    _need(all(_pos(run.get(k)) for k in ("id","run_attempt","workflow_id","check_suite_id"))
          and run.get("id") == pin.run_id and run.get("run_attempt") == 1 and
          run.get("repository",{}).get("id") == REPOSITORY_ID and
          run.get("head_repository",{}).get("id") == REPOSITORY_ID and
          run.get("head_branch") == pin.issuer_ref and run.get("head_sha") == pin.issuer_sha
          and run.get("workflow_id") == pin.workflow_id and run.get("path") == pin.workflow_path
          and run.get("check_suite_id") == pin.suite_id and run.get("event") == pin.event
          and run.get("status") == "completed" and run.get("conclusion") == "success"
          and run.get("actor",{}).get("id") == OWNER_ID
          and run.get("triggering_actor",{}).get("id") == OWNER_ID, "issuer_run")
    _need(commit.get("sha") == pin.issuer_sha and commit.get("tree",{}).get("sha") == pin.issuer_tree, "issuer_tree")
    _need(type(reviews) is list and len(reviews) == 2, "review_count")
    required_envs = {pin.admit_environment_id, pin.verdict_environment_id}
    for review in reviews:
        env = review.get("environments")
        _need(review.get("state") == "approved" and review.get("user",{}).get("id") == OWNER_ID
              and review.get("user",{}).get("type") == "User" and type(env) is list and len(env) == 1
              and _pos(env[0].get("id")) and env[0].get("id") in required_envs, "owner_review")
        required_envs.remove(env[0]["id"])
    _need(not required_envs, "review_binding")
    _need(type(jobs) is list and len(jobs) == 4, "job_count")
    ordered = []
    for name, job_id in zip(("admit","readiness","record","readback"),pin.publication_job_ids,strict=True):
        matches = [j for j in jobs if j.get("id") == job_id]
        _need(len(matches) == 1, "job_identity")
        j = matches[0]
        _need(all(_pos(j.get(k)) for k in ("id","run_id","run_attempt"))
              and j.get("name") == name and j.get("head_sha") == pin.issuer_sha and
              j.get("run_id") == pin.run_id and j.get("run_attempt") == 1 and j.get("status") == "completed"
              and j.get("conclusion") == "success", "job_binding")
        begin, end = _ts(j.get("started_at")), _ts(j.get("completed_at"))
        _need(begin <= end <= now and (not ordered or ordered[-1][1] <= begin), "job_order")
        ordered.append((begin,end))
    _need(_pos(artifact.get("id")) and _pos(artifact.get("size_in_bytes"))
          and artifact.get("id") == pin.artifact_id and artifact.get("name") == pin.artifact_name
          and artifact.get("expired") is False and artifact.get("size_in_bytes") == pin.archive_size
          and artifact.get("digest") == "sha256:"+pin.archive_sha256
          and artifact.get("workflow_run",{}).get("id") == pin.run_id
          and artifact.get("workflow_run",{}).get("head_sha") == pin.issuer_sha, "artifact_binding")
    _need(ordered[2][0] <= _ts(artifact.get("created_at")) <= ordered[2][1]
          and len(archive) == pin.archive_size and _sha(archive) == pin.archive_sha256, "artifact_bytes")
    return _json_from_zip(archive,pin.receipt_filename), _sha(archive)


def _bounds(r: dict) -> tuple[datetime,datetime]:
    _exact(r,{"lower_utc","upper_utc"})
    lo,hi=_ts(r["lower_utc"]),_ts(r["upper_utc"])
    _need(lo<=hi,"invalid_bounds")
    return lo,hi


def _reference(row: dict, expected_sha: str, tree: str) -> None:
    _need(row.get("release_sha") == expected_sha and row.get("release_tree") == tree
          and _hex(row.get("receipt_sha256"),64), "receipt_identity")


def validate_promotion(payload: dict, *, release_sha: str, release_tree: str,
                       now: datetime) -> dict:
    """Validate the first, independently issued post-promotion receipt.

    Intended to be read before any live proof dispatch, not a deployment permit.
    Strict non-overlapping provider effective bounds qualify order; overlapping
    bounds hold pending independently verified causal dependency evidence.
    """
    _exact(payload,{"schema","repository","repository_id","release_sha","release_tree","approval",
                    "landed_verdict","safeguards","railway","vercel","issued_at","expires_at"})
    _need(payload["schema"]=="nico.protected_post_promotion.v1" and payload["repository"]==REPOSITORY
          and payload["repository_id"]==REPOSITORY_ID and _hex(release_sha,40) and _hex(release_tree,40)
          and payload["release_sha"]==release_sha and payload["release_tree"]==release_tree, "release_identity")
    approved = _exact(payload["approval"],{"owner_id","scope","release_sha","release_tree","receipt_sha256","effective"})
    _reference(approved,release_sha,release_tree)
    _need(approved["owner_id"]==OWNER_ID and approved["scope"]=="exact-railway-first-rollout", "rollout_owner")
    verdict = _exact(payload["landed_verdict"],{"release_sha","release_tree","receipt_sha256","run_id","attempt","effective"})
    _reference(verdict,release_sha,release_tree)
    _need(_pos(verdict["run_id"]) and _pos(verdict["attempt"]) and verdict["attempt"]==1,"landed_verdict")
    safe = _exact(payload["safeguards"],{"release_sha","release_tree","receipt_sha256","effective",
                            "requester_worker_closure","database_drainage","oauth_privacy","renderer_disposition"})
    _reference(safe,release_sha,release_tree)
    _need(all(_hex(safe[k],64) for k in ("requester_worker_closure","database_drainage","oauth_privacy","renderer_disposition")), "safeguard_receipt_bindings")
    railway = _exact(payload["railway"],{"release_sha","release_tree","receipt_sha256","deployment_id","verified",
                            "health","operational_readiness","scanner_readiness"})
    vercel = _exact(payload["vercel"],{"release_sha","release_tree","receipt_sha256","deployment_id","build_started","ready",
                            "production_alias_verified","deployment_ready"})
    for provider in (railway,vercel):
        _reference(provider,release_sha,release_tree)
        _need(isinstance(provider["deployment_id"],str) and 0<len(provider["deployment_id"])<=128
              and bool(re.fullmatch("[A-Za-z0-9_-]+",provider["deployment_id"])), "deployment_id")
    _need(all(railway[k] is True for k in ("health","operational_readiness","scanner_readiness"))
          and all(vercel[k] is True for k in ("production_alias_verified","deployment_ready")), "provider_readiness")
    events = [_bounds(verdict["effective"]),_bounds(safe["effective"]),_bounds(approved["effective"]),
              _bounds(railway["verified"]),_bounds(vercel["build_started"]),_bounds(vercel["ready"])]
    # Verdict and safeguards may complete in either order but both precede exact
    # rollout approval; all subsequent cross-provider effective bounds must be strict.
    _need(max(events[0][1],events[1][1]) < events[2][0] and
          all(a[1]<b[0] for a,b in zip(events[2:],events[3:])), "effective_order")
    issued, expires = _ts(payload["issued_at"]), _ts(payload["expires_at"])
    _need(events[-1][1] <= issued <= now < expires, "freshness")
    return {"release_sha":release_sha,"release_tree":release_tree,"proof_dispatch_not_before":issued,
            "expires_at":expires,"railway_deployment":railway["deployment_id"],
            "vercel_deployment":vercel["deployment_id"]}


def validate_final(payload: dict, *, promotion_payload: dict, promotion_digest: str,
                   release_sha: str, release_tree: str, now: datetime) -> dict[str,tuple[int,int,int]]:
    """Require an independently sealed final proof pair, not candidate green statuses."""
    predecessor=validate_promotion(promotion_payload,release_sha=release_sha,release_tree=release_tree,now=now)
    _exact(payload,{"schema","repository","repository_id","release_sha","release_tree","promotion_sha256",
                    "proofs","issued_at","expires_at"})
    _need(payload["schema"]=="nico.protected_proof_reconciliation.v1" and payload["repository"]==REPOSITORY
          and payload["repository_id"]==REPOSITORY_ID and payload["release_sha"]==release_sha
          and payload["release_tree"]==release_tree and _hex(promotion_digest,64)
          and payload["promotion_sha256"]==promotion_digest, "promotion_binding")
    proof=_exact(payload["proofs"],set(PROOF_PATHS));approved={};finished=[]
    for name,path in PROOF_PATHS.items():
        row=_exact(proof[name],{"workflow_id","path","run_id","attempt","suite_id","artifact_id",
                                "artifact_sha256","review_receipt_sha256","release_sha","release_tree",
                                "started","completed","mode"})
        _need(row["path"]==path and row["mode"]=="qualifying-production" and row["release_sha"]==release_sha
              and row["release_tree"]==release_tree and all(_pos(row[key]) for key in
              ("workflow_id","run_id","attempt","suite_id","artifact_id"))
              and all(_hex(row[key],64) for key in ("artifact_sha256","review_receipt_sha256")), "proof_identity")
        lo,hi=_bounds(row["started"]),_bounds(row["completed"])
        _need(predecessor["proof_dispatch_not_before"]<lo[0] and lo[1]<=hi[0], "proof_order")
        finished.append(hi[1])
        approved[name]=(row["workflow_id"],row["run_id"],row["attempt"])
    for key in ("workflow_id","run_id","suite_id","artifact_id","artifact_sha256"):
        _need(len({row[key] for row in proof.values()})==2,"duplicate_proof")
    issued,expires=_ts(payload["issued_at"]),_ts(payload["expires_at"])
    _need(max(finished)<=issued<=now<expires<=predecessor["expires_at"],"reconciliation_freshness")
    return approved


def read_commissioned_reconciliation(repository: str, sha: str) -> dict[str,tuple[int,int,int]] | None:
    # No independently commissioned issuer/receipt transport exists for the
    # future production rollout yet. Do not read candidate env, CLI, or statuses
    # as authority. The exact reader above is ready for the authorized adapter.
    # Replace this deliberately disabled binding only in a separately reviewed
    # commissioning change; no final proof receives credit merely by importing it.
    return None


def commissioned_record_packets(release_sha: str) -> tuple[dict, dict, dict, dict] | None:
    """Disabled until independent enrollment supplies authenticated readbacks.

    Promotion, final pair, recording authorization and independent readback.
    Each packet contains the arguments to read_protected_issuer except now.
    Never take pins or observations from the candidate or dispatch inputs.
    """
    return None


def validate_record_authority(manifest: dict, *, packets: tuple, now: datetime, get) -> tuple:
    """Check the exact edition before recording and again on independent readback.

    For the protected issuer only. External commissioning supplies the three
    trusted packets. This pure validation never consumes or issues authority.
    """
    sha = manifest["release_sha"]
    _need(manifest["repository"] == REPOSITORY and _hex(sha, 40)
          and manifest["main_head_sha"] == sha and manifest["release_ready"] is True
          and manifest["last_known_good_eligible"] is True, "release_scope")
    _need(type(packets) is tuple and len(packets) == 3, "record_transport")
    (promotion, pd), (final, fd), (approval, ad) = (
        read_protected_issuer(now=now, **packet) for packet in packets
    )
    _need(len({pd, fd, ad}) == 3 and len({p["pin"].run_id for p in packets}) == 3, "receipt_reuse")
    tree = promotion["release_tree"]
    approved = validate_final(final, promotion_payload=promotion, promotion_digest=pd,
                              release_sha=sha, release_tree=tree, now=now)
    proofs = _exact(manifest["reconciled_proofs"], set(PROOF_PATHS))
    for name, ids in approved.items():
        row = proofs[name]
        _need(row["path"] == PROOF_PATHS[name] and row["head_sha"] == sha and
              (row["workflow_id"], row["id"], row["run_attempt"]) == ids, "proof_drift")

    identity = manifest["release_identity_sha256"]
    front, back = manifest["frontend"]["origin"], manifest["backend"]["origin"]
    _need(_hex(identity, 64), "identity")
    edition = dict(repository=REPOSITORY, repository_id=REPOSITORY_ID, owner_id=OWNER_ID,
                   scope="record-one-production-edition", release_sha=sha, release_tree=tree,
                   release_identity_sha256=identity, frontend_origin=front, backend_origin=back,
                   reconciliation_sha256=fd)
    # Only an independently authenticated approval may supply the exact writer
    # principal and nonempty provider check set. No default, env or dispatch pin.
    controls = _exact(approval["controls"], {"actor_id", "actor_type", "app_id", "required_contexts",
                                             "checks_sha256", "consumers_sha256", "auto_merge", "auto_inactive"})
    contexts = controls["required_contexts"]
    _need(_pos(controls["actor_id"]) and (
        (controls["actor_type"] == "User" and controls["app_id"] is None)
        or (controls["actor_type"] == "Bot" and _pos(controls["app_id"])))
        and controls["auto_merge"] is False and controls["auto_inactive"] is False
        and type(contexts) is list and contexts and all(type(c) is str and c and c == c.strip() for c in contexts)
        and contexts == sorted(set(contexts)) and _hex(controls["checks_sha256"], 64)
        and _hex(controls["consumers_sha256"], 64), "writer_controls")
    edition["controls"] = controls
    writer = approval["writer_run_id"]
    _need(_pos(writer) and type(approval["writer_attempt"]) is int, "writer_run")
    base = "https://api.github.com/repos/" + REPOSITORY
    run = get(base + "/actions/runs/" + str(writer))
    _need(run["repository"]["id"] == run["head_repository"]["id"] == REPOSITORY_ID
          and run["id"] == writer and _pos(run["run_attempt"]) and run["run_attempt"] == 1
          and run["actor"]["id"] == run["triggering_actor"]["id"] == OWNER_ID
          and run["event"] in {"push", "workflow_dispatch"} and _pos(run["workflow_id"])
          and run["head_branch"].startswith("release/ordinary-")
          and run["path"].startswith(".github/workflows/") and _hex(run["head_sha"], 40)
          and run["head_sha"] != sha, "independent_writer")
    _need(approval == dict(edition, schema="nico.protected_lkg_authorization.v2",
                           writer_run_id=writer, writer_attempt=1, writer_sha=run["head_sha"],
                           writer_ref=run["head_branch"], writer_workflow_id=run["workflow_id"],
                           writer_workflow_path=run["path"],
                           issued_at=approval["issued_at"], expires_at=approval["expires_at"]),
          "writer_authority")
    _need(_ts(final["issued_at"]) < _ts(approval["issued_at"]) <= now
          < _ts(approval["expires_at"]) <= _ts(final["expires_at"]), "approval_interval")
    _need(writer not in {p["pin"].run_id for p in packets}
          and writer not in {ids[1] for ids in approved.values()}, "writer_reuse")
    return edition, run, ad, _ts(approval["issued_at"]), _ts(approval["expires_at"])


def verify_recorded_edition(manifest: dict, *, get) -> dict:
    """GET-only confirmation. An eligible proof pair cannot create a record."""
    sha = manifest["release_sha"]
    packets = commissioned_record_packets(sha)
    _need(type(packets) is tuple and len(packets) == 4, "record_transport")
    now = datetime.now(timezone.utc)
    edition, run, ad, authorized, expires = validate_record_authority(
        manifest, packets=packets[:3], now=now, get=get)
    _need(run["status"] == "completed" and run["conclusion"] == "success", "writer_result")
    writer = run["id"]
    tree, identity = edition["release_tree"], edition["release_identity_sha256"]
    front, back = edition["frontend_origin"], edition["backend_origin"]
    record, rd = read_protected_issuer(now=now, **packets[3])
    _need(len({p["pin"].run_id for p in packets} | {writer}) == 5
          and len({p["pin"].archive_sha256 for p in packets}) == 4, "receipt_reuse")
    did, sid = record["deployment_id"], record["status_id"]
    # Readback cannot infer creation flags or HTTP status from final GETs.
    # The independent issuer must also authenticate both original exchanges.
    exchanges = _exact(record["creation"], {"deployment", "status"})
    for stage, oid in (("deployment", did), ("status", sid)):
        event = _exact(exchanges[stage], {"http", "object_id", "exchange_sha256"})
        _need(type(event["http"]) is int and event["http"] == 201
              and _pos(event["object_id"]) and event["object_id"] == oid
              and _hex(event["exchange_sha256"], 64), "creation_unconfirmed")
    _need(exchanges["deployment"]["exchange_sha256"] != exchanges["status"]["exchange_sha256"],
          "exchange_reuse")
    _need(_pos(did) and _pos(sid) and record == dict(
        edition, schema="nico.protected_lkg_readback.v2", creation=exchanges, authorization_sha256=ad,
        deployment_id=did, status_id=sid, issued_at=record["issued_at"], expires_at=record["expires_at"]),
        "edition")
    base = "https://api.github.com/repos/" + REPOSITORY
    commit = get(base + "/git/commits/" + sha)
    _need(commit["sha"] == sha and commit["tree"]["sha"] == tree, "tree")
    url = base + "/deployments/" + str(did)
    deployment = get(url)
    payload = dict(artifact_schema="nico.last_known_good.v1", release_sha=sha,
                   release_identity_sha256=identity, frontend_origin=front, backend_origin=back)
    _need(deployment["url"] == url and deployment["repository_url"] == base
          and _pos(deployment["id"]) and deployment["id"] == did
          and deployment["sha"] == sha and deployment["environment"] == "production"
          and deployment["production_environment"] is True
          and deployment["transient_environment"] is False
          and deployment["payload"] == payload, "deployment")
    statuses = get(url + "/statuses?per_page=1")
    _need(isinstance(statuses, list) and len(statuses) == 1, "latest_status")
    status = statuses[0]
    exact_status = get(url + "/statuses/" + str(sid))
    controls = edition["controls"]
    for obj in (deployment, status, exact_status):
        creator = obj["creator"]
        _need(_pos(creator["id"]) and creator["id"] == controls["actor_id"]
              and creator["type"] == controls["actor_type"], "creator")
        app = obj.get("performed_via_github_app")
        if app is not None:
            _need(_pos(app["id"]) and app["id"] == controls["app_id"], "writer_app")
    _need(exact_status == status, "status_drift")
    _need(_pos(status["id"]) and status["id"] == sid and status["state"] == "success"
          and status["url"] == url + "/statuses/" + str(sid)
          and status["log_url"] == f"https://github.com/{REPOSITORY}/actions/runs/{writer}"
          and status["deployment_url"] == url and status["repository_url"] == base
          and status["environment"] == "production" and status["environment_url"] == front, "status")
    _need(get(base + "/git/ref/heads/main")["object"]["sha"] == sha, "main_drift")
    end = datetime.now(timezone.utc)
    _need(authorized < _ts(deployment["created_at"]) <= _ts(status["created_at"])
          < _ts(record["issued_at"]) <= now <= end < _ts(record["expires_at"])
          <= expires and all(end < _ts(p["pin"].expires_at) for p in packets),
          "record_interval")
    return {"status": "recorded", "deployment_id": did, "deployment_status_id": sid,
            "release_identity_sha256": identity, "receipt_sha256": rd}
