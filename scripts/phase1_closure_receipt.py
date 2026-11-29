"""Bind private runner-local PDF checks to independently verified GitHub Actions artifacts."""
import argparse
from datetime import datetime
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import subprocess
from time import monotonic, sleep
from zipfile import ZipFile

if __package__:
    from . import unified_acceptance_receipt_v1 as unified
    from .comprehensive_production_run_handoff_v1 import require_canonical_json_digest
else:
    import unified_acceptance_receipt_v1 as unified
    from comprehensive_production_run_handoff_v1 import require_canonical_json_digest

PHASE12 = "NICO-COMPREHENSIVE-PHASE-1-COMPLETE"
FOUR_PHASE = "NICO-COMPREHENSIVE-FOUR-PHASE-ENGINEERING-COMPLETE"
TWO_SERVICE = "NICO Two-Service Production Acceptance"
GREEN_WATCH = "NICO Production Acceptance Green Watch"
PRIVATE_STEP = "Bind and verify the original four-phase report privately"
LIVE_JOB = "Observe one completed deployed run twice"
RECEIPT = "private-binding-receipt.json"


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def instant(value):
    when = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    require(when.utcoffset() is not None, "GitHub timestamp lacks offset")
    return when


def git_api(path, *, binary=False):
    # gh follows GitHub's authenticated artifact redirect without exposing credentials.
    repository = os.environ["GITHUB_REPOSITORY"]
    command = ["gh", "api", f"repos/{repository}/{path}"]
    result = subprocess.run(command, check=True, capture_output=True, timeout=45).stdout
    return result if binary else json.loads(result)


def archive_record(run, sha, name):
    doc = git_api(f"actions/runs/{run}/artifacts?name={name}&per_page=100")
    matches = [x for x in doc["artifacts"] if x["name"] == name]
    require(len(matches) == 1 and doc["total_count"] == 1, "exact archive missing or ambiguous")
    item = matches[0]
    require(item["expired"] is False and type(item["id"]) is int and item["id"] > 0
            and type(item["size_in_bytes"]) is int and item["size_in_bytes"] > 0
            and re.fullmatch(r"sha256:[0-9a-f]{64}", item["digest"]), "unavailable or undigested archive")
    require(item["workflow_run"]["id"] == run and item["workflow_run"]["head_sha"] == sha, "wrong archive source run")
    return {key: item[key] for key in ("id", "name", "digest", "size_in_bytes")}


def artifact_bytes(record, filename):
    require(0 < record["size_in_bytes"] <= 16384, "oversized public receipt archive")
    body = git_api(f"actions/artifacts/{record['id']}/zip", binary=True)
    require(len(body) == record["size_in_bytes"] and "sha256:" + sha256(body).hexdigest() == record["digest"],
            "downloaded archive identity mismatch")
    with ZipFile(BytesIO(body)) as archive:
        entries = archive.infolist()
        require(len(entries) == 1 and entries[0].filename == filename and entries[0].file_size <= 8192,
                "unexpected receipt archive members")
        return archive.read(entries[0])


def current_contexts(statuses, marker, backend, repository, unified_run):
    bound = {"NICO Mobile Restart Production Proof", "NICO iOS WebKit Paint Proof",
             "NICO Spanish Comprehensive Production Proof", TWO_SERVICE, GREEN_WATCH}
    required = ["Vercel", backend, "NICO Mobile Restart Production Proof", "NICO iOS WebKit Paint Proof",
                "NICO Spanish Comprehensive Production Proof", TWO_SERVICE, GREEN_WATCH]
    observed = {}
    for name in required:
        rows = [x for x in statuses if x.get("context") == name and
                (name not in bound or str(x.get("description") or "").startswith(marker + " "))]
        if rows:
            item = max(rows, key=lambda x: (x["created_at"], x["id"]))
            observed[name] = {k: item.get(k) for k in ("state", "description", "target_url", "created_at", "updated_at", "id")}
        else:
            observed[name] = {"state": "missing"}
    own_target = f"https://github.com/{repository}/actions/runs/{unified_run}"
    if observed[TWO_SERVICE]["state"] == "success":
        require(observed[TWO_SERVICE]["target_url"] == own_target, "acceptance status belongs to another Unified run")
    return observed


def status_snapshot(acceptance, sha, run, attempt, source, *, wait):
    require(acceptance["release_sha"] == sha and acceptance["status"] == "passed", "unbound acceptance")
    spanish = int(acceptance["source_workflow_run_id"])
    spanish_attempt = int(acceptance["source_workflow_run_attempt"])
    require(spanish > 0 and spanish_attempt > 0, "missing Spanish source")
    marker = f"source:{spanish}:{spanish_attempt}"
    repository = os.environ["GITHUB_REPOSITORY"]
    deadline = monotonic() + wait
    while True:
        records = git_api(f"commits/{sha}/status?per_page=100")
        require(records["sha"] == sha, "wrong status commit")
        observed = current_contexts(records["statuses"], marker, os.environ["NICO_PRODUCTION_BACKEND_STATUS_CONTEXT"], repository, run)
        states = {label: row["state"] for label, row in observed.items()}
        if all(state == "success" for state in states.values()):
            break
        require(not any(state in ("failure", "error") for label, state in states.items() if label != GREEN_WATCH),
                "a causal source-bound production context failed")
        require(monotonic() < deadline, "current release contexts did not pass before the deadline")
        sleep(min(20, max(0, deadline-monotonic())))
    return {"artifact_schema": "nico.phase1-current-head-status.v1", "repository": repository, "commit_sha": sha,
            "source_workflow_run_id": run, "source_workflow_run_attempt": attempt,
            "spanish_source_workflow_run_id": spanish, "spanish_source_workflow_run_attempt": spanish_attempt,
            "spanish_source_binding": marker.removeprefix("source:"), "required_contexts": list(observed),
            "contexts": observed, "source_acceptance_artifact": source,
            "captured_at": datetime.now().astimezone().isoformat()}


def positive_count(number):
    return type(number) is int and number > 0


def evidence(sha, run, attempt, acceptance, source, snapshot, reports):
    require(set(reports) == {"source", "phase12", "four_phase"}, "incomplete private PDF evidence")
    for receipt in reports.values():
        require(set(receipt) == {"sha256", "pages"} and re.fullmatch(r"[a-f0-9]{64}", receipt["sha256"])
                and positive_count(receipt["pages"]) and receipt["pages"] <= 100000, "invalid private PDF evidence")
    original, phase12, final = (reports[name] for name in ("source", "phase12", "four_phase"))
    require(original["sha256"] == acceptance["english_pdf_sha256"], "retained PDF digest changed")
    require(phase12["pages"] >= original["pages"] + 3 and final["pages"] > phase12["pages"]
            and len({x["sha256"] for x in reports.values()}) == 3, "missing completion pages")
    require(re.fullmatch(r"[a-f0-9]{64}", acceptance["canonical_truth_sha256"]) and
            re.fullmatch(r"[a-f0-9]{40}", acceptance["assessed_commit_sha"]), "missing canonical report binding")
    status = snapshot["contexts"][TWO_SERVICE]
    require(positive_count(status["id"]) and re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}Z", status["created_at"]),
            "invalid acceptance status identity")
    return {"schema": "nico.private_four_phase_binding.v1", "release_sha": sha, "workflow_run_id": run,
            "workflow_run_attempt": attempt, "spanish_source": snapshot["spanish_source_binding"],
            "acceptance_status_id": status["id"], "acceptance_checks_passed_at": status["created_at"],
            "assessed_commit_sha": acceptance["assessed_commit_sha"], "canonical_truth_sha256": acceptance["canonical_truth_sha256"],
            "run_id": acceptance["run_id"], "acceptance_archive": source, "reports": reports, "human_review_required": True, "client_delivery_allowed": False}


def encoded_receipt(value):
    return (json.dumps(value, sort_keys=True, separators=(",", ":")) + "\n").encode("ascii")


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def verify_attempt(attempt_doc, jobs, sha, run, attempt):
    require(attempt_doc["id"] == run and attempt_doc["run_attempt"] == attempt and attempt_doc["head_sha"] == sha
            and attempt_doc["head_branch"] == "main" and attempt_doc["event"] == "workflow_run"
            and attempt_doc["path"] == ".github/workflows/two-service-production-acceptance.yml"
            and attempt_doc["status"] == "completed" and attempt_doc["conclusion"] == "success",
            "Unified source attempt did not complete successfully")
    matching = [job for job in jobs["jobs"] if job["name"] == LIVE_JOB]
    require(len(matching) == 1, "missing or ambiguous Unified proof job")
    job = matching[0]
    require(job["run_id"] == run and job["run_attempt"] == attempt and job["head_sha"] == sha
            and job["status"] == "completed" and job["conclusion"] == "success", "wrong or failed Unified job")
    ordered = ["Require passing live evidence contract", "Upload validated production acceptance receipt",
               "Publish successful production acceptance status", PRIVATE_STEP]
    last = 0
    for name in ordered:
        steps = [step for step in job["steps"] if step["name"] == name]
        require(len(steps) == 1 and steps[0]["status"] == "completed" and steps[0]["conclusion"] == "success"
                and steps[0]["number"] > last and instant(steps[0]["completed_at"]) <= instant(job["completed_at"]),
                "required private proof or publication step did not pass")
        last = steps[0]["number"]
    require(instant(job["completed_at"]) <= instant(attempt_doc["updated_at"]), "invalid completed-attempt chronology")
    return job


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("capture", "receipt", "verify"))
    mode = parser.parse_args().mode
    sha = os.environ["RELEASE_SHA"]
    if mode == "verify":
        run, attempt = int(os.environ["SOURCE_RUN_ID"]), int(os.environ["SOURCE_RUN_ATTEMPT"])
    else:
        run, attempt = int(os.environ["GITHUB_RUN_ID"]), int(os.environ["GITHUB_RUN_ATTEMPT"])
    require(re.fullmatch(r"[a-f0-9]{40}", sha) and run > 0 and attempt > 0, "invalid source identity")
    key = f"{sha}-{run}-{attempt}"
    source = archive_record(run, sha, f"unified-production-acceptance-{key}")
    root = Path("bound-report")
    status_path = root / "current-head-status.json"
    acceptance = unified.decode_receipt(artifact_bytes(source, unified.FILENAME))
    require(acceptance["release_sha"] == sha and acceptance["workflow_run_id"] == str(run)
            and acceptance["workflow_run_attempt"] == str(attempt), "wrong Unified receipt release or attempt")
    if mode == "verify":
        attempt_doc = git_api(f"actions/runs/{run}/attempts/{attempt}")
        job = verify_attempt(attempt_doc, git_api(f"actions/runs/{run}/attempts/{attempt}/jobs?per_page=100"), sha, run, attempt)
        closure = archive_record(run, sha, f"private-four-phase-binding-{key}")
        receipt_bytes = artifact_bytes(closure, RECEIPT)
        receipt = json.loads(receipt_bytes)
        status = status_snapshot(acceptance, sha, run, attempt, source, wait=0)
        expected = evidence(sha, run, attempt, acceptance, source, status, receipt["reports"])
        require(receipt_bytes == encoded_receipt(expected)
                and instant(receipt["acceptance_checks_passed_at"]) <= instant(job["completed_at"]),
                "private receipt does not bind current source evidence")
        write_json(root / "verified-closure.json", {**expected, "closure_archive": closure, "job_id": job["id"],
                   "job_completed_at": job["completed_at"], "completed_attempt_updated_at": attempt_doc["updated_at"]})
        return
    if mode == "capture":
        private = Path("audit-results/two-service-live-artifacts")
        pdf = (private / "pass-2-comprehensive.pdf").read_bytes()
        canonical = json.loads((private / "pass-2-comprehensive.json").read_bytes())
        identity = canonical["identity"]
        require(pdf.startswith(b"%PDF-") and len(pdf) > 1000 and sha256(pdf).hexdigest() == acceptance["english_pdf_sha256"]
                and identity["run_id"] == acceptance["run_id"] and identity["commit_sha"] == acceptance["assessed_commit_sha"],
                "private report does not match the verified Unified receipt")
        require_canonical_json_digest(canonical, acceptance["canonical_truth_sha256"])
        expected_digest = os.environ["UPLOADED_ACCEPTANCE_DIGEST"].removeprefix("sha256:")
        require(str(source["id"]) == os.environ["UPLOADED_ACCEPTANCE_ID"] and source["digest"] == "sha256:" + expected_digest,
                "source archive differs from this job's upload")
        status = status_snapshot(acceptance, sha, run, attempt, source, wait=60*60)
        posted = json.loads((Path(os.environ["RUNNER_TEMP"]) / "nico-acceptance-success.json").read_bytes())
        require(posted["state"] == "success" and posted["context"] == TWO_SERVICE and
                (posted["id"], posted["created_at"]) == (status["contexts"][TWO_SERVICE]["id"], status["contexts"][TWO_SERVICE]["created_at"]),
                "acceptance checks timestamp does not belong to this job attempt")
        write_json(status_path, status)
        with Path(os.environ["GITHUB_OUTPUT"]).open("a") as out:
            for key, label in (("mobile", "NICO Mobile Restart Production Proof"), ("ios", "NICO iOS WebKit Paint Proof"),
                               ("spanish", "NICO Spanish Comprehensive Production Proof"), ("green_watch", GREEN_WATCH)):
                target = status["contexts"][label]["target_url"]
                match = re.fullmatch(r"https://github\.com/" + re.escape(os.environ["GITHUB_REPOSITORY"]) + r"/actions/runs/([1-9]\d*)", target)
                require(match, "invalid proof target URL")
                print(f"{key}_run_id={match[1]}", file=out)
            print(f"artifact_id={source['id']}\nartifact_name={source['name']}\nartifact_digest={source['digest']}", file=out)
            print(f"checks_passed_at={status['contexts'][TWO_SERVICE]['created_at']}", file=out)
        return
    from pypdf import PdfReader
    status = json.loads(status_path.read_bytes())
    require(status["source_acceptance_artifact"] == source, "source archive changed between checks and binding")
    manifest = json.loads((root / (FOUR_PHASE + ".manifest.json")).read_bytes())
    reports = {}
    paths = (("source", Path("audit-results/two-service-live-artifacts/pass-2-comprehensive.pdf"), "source_report"),
             ("phase12", root / (PHASE12 + ".pdf"), "phase12_bound_report"),
             ("four_phase", root / (FOUR_PHASE + ".pdf"), "final_report"))
    for name, path, prefix in paths:
        pdf = path.read_bytes()
        digest, pages = sha256(pdf).hexdigest(), len(PdfReader(BytesIO(pdf)).pages)
        require(manifest[prefix + "_sha256"] == digest and manifest[prefix + "_page_count"] == pages,
                "private PDF differs from verified binder manifest")
        reports[name] = {"sha256": digest, "pages": pages}
    public = Path(os.environ["RUNNER_TEMP"]) / "nico-four-phase-receipt"
    public.mkdir(mode=0o700, exist_ok=False)
    with (public / RECEIPT).open("xb") as stream:
        stream.write(encoded_receipt(evidence(sha, run, attempt, acceptance, source, status, reports)))


if __name__ == "__main__":
    main()
