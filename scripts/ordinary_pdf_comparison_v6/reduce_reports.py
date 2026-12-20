"""Trusted private reducer. Public output must come from the fixed-key result only."""
from hashlib import sha256
import csv
import io
import re

GROUPS = {
    "scanner_candidate": "scanner_candidates",
    "source_risk_observation_summary": "source_risk_summary",
    "source_security_assurance": "source_assurance",
    "authorization_evidence": "authorization",
    "source_risk_observation": "source_risk_observations",
    "scanner_applicability_execution": "scanner_execution",
    "release_provenance": "release_provenance",
}
FIELDS = {
    "evidence": "evidence",
    "evidence_digest_sha256": "evidence_digest",
    "raw_payload_retention_state": "retention_state",
    "evidence_status": "evidence_status",
}

def _index(raw):
    if not isinstance(raw, bytes) or not 0 < len(raw) <= 2 * 1024 * 1024:
        raise ValueError("csv-budget")
    reader = csv.DictReader(io.StringIO(raw.decode("utf-8"), newline=""))
    fields = tuple(reader.fieldnames or ())
    if not fields or len(fields) > 64 or len(set(fields)) != len(fields):
        raise ValueError("csv-shape")
    order = []
    rows = {}
    for number, row in enumerate(reader, start=1):
        if number > 1000 or None in row or any(v is None for v in row.values()):
            raise ValueError("csv-shape")
        kind = row.get("record_type") or "scanner_candidate"
        group = GROUPS.get(kind, "other")
        identity = (row.get("candidate_id") if group == "scanner_candidates"
                    else row.get("canonical_pointer"))
        if not identity or len(identity) > 1024:
            raise ValueError("csv-row-identity")
        key = (group, identity)
        if key in rows:
            raise ValueError("csv-row-duplicate")
        rows[key] = row
        order.append(key)
    return fields, order, rows

def summarize_difference(left, right):
    """Return only predefined group/field equality; never identity or contents."""
    if left == right:
        return {"status": "identical"}
    a_cols, a_order, a_rows = _index(left)
    b_cols, b_order, b_rows = _index(right)
    result = {"status": "different", "header_equal": a_cols == b_cols,
              "row_order_equal": a_order == b_order, "groups": {}}
    for group in sorted({*GROUPS.values(), "other"}):
        a_keys = {key for key in a_rows if key[0] == group}
        b_keys = {key for key in b_rows if key[0] == group}
        comparable = a_keys == b_keys and a_cols == b_cols
        row = {"population_equal": a_keys == b_keys}
        for field, label in FIELDS.items():
            row[label + "_equal"] = (all(a_rows[k][field] == b_rows[k][field] for k in a_keys)
                                    if comparable and field in a_cols else None)
        other_fields = set(a_cols) - FIELDS.keys()
        row["other_fields_equal"] = (
            all(a_rows[k][f] == b_rows[k][f] for k in a_keys for f in other_fields)
            if comparable else None
        )
        result["groups"][group] = row
    return result

FILENAME = re.compile(r"nico-[A-Za-z0-9._-]{1,128}-evidence\.csv", re.ASCII)
PLACEHOLDER = "<bound-evidence-csv-digest>"
ANCHORS = {
    "production": "13b8ac54713fce18d667d79ec8dd2eeec8aca75b36257cb92668733714754d1c",
    "staging": "436c2fed79ea9e02d8f65441169a28c6039eac3e7f425ba451eff54e9d5da729",
}

def capture_csv_binding(report):
    """Called in the closed runtime, never echo the report or exception details."""
    csv_text = report.get("evidence_csv")
    manifest = report.get("artifact_manifest")
    if type(csv_text) is not str or type(manifest) is not dict:
        raise ValueError("comparison-retained-artifacts")
    rows = manifest.get("artifacts")
    if type(rows) is not list or not 0 < len(rows) <= 40:
        raise ValueError("comparison-manifest-shape")
    entries = [item for item in rows if type(item) is dict
               and item.get("artifact_type") == "evidence_csv"]
    raw = csv_text.encode("utf-8")
    digest = sha256(raw).hexdigest()
    if (len(entries) != 1 or not 0 < len(raw) <= 2 * 1024 * 1024
            or report.get("evidence_csv_sha256") != digest):
        raise ValueError("comparison-csv-identity")
    entry = entries[0]
    if (entry.get("digest_status") != "retained" or entry.get("sha256") != digest
            or type(entry.get("size_bytes")) is not int or entry["size_bytes"] != len(raw)
            or type(entry.get("filename")) is not str or not FILENAME.fullmatch(entry["filename"])):
        raise ValueError("comparison-csv-manifest-binding")
    return {"csv_bytes": raw, "filename": entry["filename"],
            "size_bytes": len(raw), "digest": digest}


def _bound_text(snapshot):
    raw, filename, size, digest, pages = (
        snapshot[k] for k in ("csv_bytes", "filename", "size_bytes", "digest", "pages")
    )
    if (type(raw) is not bytes or not 0 < len(raw) <= 2 * 1024 * 1024
            or type(size) is not int or size != len(raw) or type(filename) is not str
            or not FILENAME.fullmatch(filename) or sha256(raw).hexdigest() != digest
            or len(pages) != 22 or any(type(p) is not str or len(p) > 250000
                                       or PLACEHOLDER in p for p in pages)):
        raise ValueError("comparison-binding")
    # Exact unique row, allowing spaces and LF between the three cells only.
    # Reflowed digests, duplicate labels, and unknown extraction order are unclassified.
    row = re.compile(r"(?m)^([ ]*evidence_csv[ \n]+" + re.escape(filename)
                     + r"[ \n]+)(" + digest + r")(?=[ ]*$)")
    hits = [(i, m) for i, page in enumerate(pages) for m in row.finditer(page)]
    if len(hits) != 1 or sum(p.count(digest) for p in pages) != 1:
        return None
    i, m = hits[0]
    if "Client Artifact Manifest" not in pages[i]:
        return None
    start, end = m.span(2)
    return tuple(p if j != i else p[:start] + PLACEHOLDER + p[end:]
                 for j, p in enumerate(pages))

def compare(snapshots):
    roles = {"production", "diagnostic", "staging"}
    if set(snapshots) != roles:
        raise ValueError("comparison-roles")
    for role, item in snapshots.items():
        a, b = (item[k] for k in ("baseline_pdf", "structural_pdf"))
        if (type(a) is not bytes or type(b) is not bytes
                or not 0 < len(a) <= 2 * 1024 * 1024 or a != b):
            raise ValueError("comparison-replay")
        if role in ANCHORS and sha256(a).hexdigest() != ANCHORS[role]:
            raise ValueError("comparison-historical-anchor")
    normalized = {role: _bound_text(item) for role, item in snapshots.items()}
    candidate = snapshots["diagnostic"]
    result = {}
    for role in ("production", "staging"):
        control = snapshots[role]
        ca, co = normalized["diagnostic"], normalized[role]
        result[role] = {
            "pdf_bytes_equal": candidate["baseline_pdf"] == control["baseline_pdf"],
            "page_text_equal": tuple(candidate["pages"]) == tuple(control["pages"]),
            "page_text_equal_except_bound_csv_digest": None if ca is None or co is None else ca == co,
            "outline_equal": candidate["outlines"] == control["outlines"],
            "drawing_streams_equal": candidate["stream_hashes"] == control["stream_hashes"],
            "csv_changes": summarize_difference(candidate["csv_bytes"], control["csv_bytes"]),
        }
    return result


def capture_state(report):
    """Private projections of the final canonical evidence. Never log values."""
    import json

    def digest(value):
        return sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                 allow_nan=False, separators=(",", ":")).encode()).hexdigest()

    canonical = report["json"]
    assessment = canonical["assessment"]
    records = canonical["requested_scanner_records"]
    (index, bandit), = [(i, r) for i, r in enumerate(records) if r["scanner_name"] == "bandit"]
    identity = canonical["identity"]
    if identity["commit_sha"] != "7" * 40:
        raise ValueError("identity")
    state = "unknown"
    if (bandit.get("commit_sha") == identity["commit_sha"]
            and all(bandit.get(k) is True for k in ("completed", "verified", "exact_commit_match"))
            and not bandit.get("source_binding_unverified")):
        state = "bound"
    elif (not bandit.get("commit_sha") and bandit.get("source_binding_unverified") is True
          and bandit.get("status") == "incomplete"
          and all(bandit.get(k) is False for k in ("completed", "verified", "exact_commit_match"))
          and not any(r["scanner_name"] == "bandit" for r in assessment["completed_scanner_records"])):
        state = "withheld"
    scanners = [records, canonical["scanner_execution_records"],
                canonical["not_applicable_scanner_records"]]
    coverage = [assessment["scanner_execution_summary"], assessment["scanner_applicability_summary"],
                canonical.get("evidence_health_summary")]
    scores = [{k: v for k, v in source.items() if "score" in k}
              for source in (canonical, assessment)]
    scores.extend([assessment["technical_score"], assessment["canonical_evidence_adjusted_score"],
                   assessment["maturity_signal"]["score"],
                   [{k: section.get(k) for k in ("id", "status", "score", "presented_score")}
                    for section in assessment["sections"]]])
    entry, = [r for r in report["artifact_manifest"]["artifacts"]
              if r["artifact_type"] == "evidence_csv"]
    return {"scanners": digest(scanners), "coverage": digest(coverage), "scores": digest(scores),
            "binding": state, "record_digest": digest(bandit), "record_index": index,
            "entry": digest(entry), "identity_bound": all(
                entry[k] == identity[k] for k in ("commit_sha", "run_id"))}


def _visible(row):
    # Accept only a unique retained digest in its own ordered manifest row.
    # Wrapping is permitted for identification only. Page equality stays literal.
    pages = ["".join(page.split()) for page in row["pages"]]
    token = "evidence_csv" + row["filename"] + row["digest"]
    return (sum(p.count(row["digest"]) for p in pages) == 1
            and any("ClientArtifactManifest" in p and token in p
                    and p.index("ClientArtifactManifest") < p.index(token) for p in pages))


def _evidence(row):
    import json
    _, _, rows = _index(row["csv_bytes"])
    record = rows["scanner_execution", "/requested_scanner_records/" + str(row["record_index"])]
    value = json.loads(record["evidence"])
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False,
                         allow_nan=False, separators=(",", ":")).encode()
    return (record["evidence_status"] == "retained_canonical_evidence"
            and sha256(encoded).hexdigest() == row["record_digest"] == record["evidence_digest_sha256"])


def first_boundary(left, right):
    """Compare to immutable staging. Never normalize either PDF or its text."""
    pair = (left, right)
    if any(r["binding"] != "bound" for r in pair):
        return "bound-revision-policy"
    for key in ("scanners", "coverage", "scores"):
        if left[key] != right[key]:
            return "canonical-" + key
    try:
        if not all(_evidence(r) for r in pair):
            return "scanner-evidence-binding"
    except (KeyError, ValueError, TypeError, csv.Error):
        return "scanner-evidence-unclassified"
    if left["csv_bytes"] != right["csv_bytes"]:
        return "serialized-evidence"
    if not all(_manifest(r) for r in pair):
        return "manifest-binding"
    if left["entry"] != right["entry"]:
        return "manifest-entry"
    if not all(_visible(r) for r in pair):
        return "manifest-text-unclassified"
    for key, label in (("pages", "page-text"), ("outlines", "outline"),
                       ("stream_hashes", "drawing-streams"), ("baseline_pdf", "pdf-bytes")):
        if left[key] != right[key]:
            return label
    return "exact-match"


def _manifest(row):
    return (row["identity_bound"] and sha256(row["csv_bytes"]).hexdigest() == row["digest"]
            and len(row["csv_bytes"]) == row["size_bytes"]
            and type(row["filename"]) is str and FILENAME.fullmatch(row["filename"]) is not None)


def missing_revision(production, current):
    """Independent negative control. An unbound success must never earn credit."""
    if current["binding"] != "withheld":
        return "missing-revision-policy"
    if current["scanners"] == production["scanners"]:
        return "missing-revision-state"
    try:
        if not _evidence(current) or not _manifest(current):
            return "missing-revision-evidence"
    except (KeyError, ValueError, TypeError, csv.Error):
        return "missing-revision-unclassified"
    return "withheld"
