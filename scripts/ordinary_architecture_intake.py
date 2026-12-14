"""Check the shape and internal consistency of a private Architecture review packet.

No API, scoring or authorization integration. Digests are references for independent
reviewers to resolve and authenticate, never proof of identity or approval.
"""
import argparse
import hashlib
import json
from pathlib import Path
import re

SCHEMA = "nico.ordinary-architecture-intake.v1"
SPLITS = ("calibration", "holdout")
LABELS = ("conforming", "violation", "unknown", "excluded")
OUTCOMES = {
    ("violation", "violation"): "detected_violations",
    ("violation", "conforming"): "false_passes",
    ("conforming", "violation"): "false_positives",
    ("conforming", "conforming"): "confirmed_conforming",
}


def template():
    def case():
        return {"case_id": "", "repository": "", "commit_sha": "", "tree_sha": "",
                "opportunities": [{"id": "", "rule": "", "reference": "", "adjudicated": "",
                                   "observed": "", "reason": ""}]}

    return {
        "schema": SCHEMA,
        "rubric": {"id": "", "version": "", "rubric_sha256": "", "opportunity_definition_sha256": "",
                   "scoring_method_sha256": "", "acceptance_criteria_sha256": ""},
        "study": {"producer": "", "reference_reviewer": "", "adjudicator": "",
                  "independent_reference_set_sha256": "", "adjudication_sha256": "",
                  "calibration_results_sha256": "", "holdout_protocol_sha256": "", "holdout_results_sha256": ""},
        **{split: [case()] for split in SPLITS},
        "approval": {"authority": "", "packet_sha256": "", "decision_document_sha256": ""},
    }


def inspect_packet(packet: dict) -> dict:
    issues = []
    schema = template()
    counts = {}

    def fields(value, shape, path):
        if not isinstance(value, dict):
            issues.append(f"{path} must be an object")
            return {}
        if value.keys() != shape.keys():
            issues.append(f"{path} fields differ from the template")
        for key, item in shape.items():
            text = value.get(key)
            if key == "reason" or not isinstance(item, str):
                continue
            if not isinstance(text, str) or not text.strip():
                issues.append(f"{path}.{key} required")
            elif key.endswith(("_sha256", "_sha")):
                length = 64 if key.endswith("_sha256") else 40
                if not re.fullmatch(f"[a-f0-9]{{{length}}}", text):
                    issues.append(f"{path}.{key} invalid digest")
        return value

    def rows(value, path):
        if isinstance(value, list) and value:
            return value
        issues.append(f"{path} requires records")
        return []

    packet = fields(packet, schema, "packet")
    if packet.get("schema") != SCHEMA:
        issues.append("Unsupported schema")
    fields(packet.get("rubric"), schema["rubric"], "rubric")
    study = fields(packet.get("study"), schema["study"], "study")
    approval = fields(packet.get("approval"), schema["approval"], "approval")
    parties = [study.get(k) for k in ("producer", "reference_reviewer", "adjudicator")] + [approval.get("authority")]
    if len({str(name).strip().casefold() for name in parties}) != len(parties):
        issues.append("Review, adjudication and approval must be independent of each other and the producer")

    seen = set()
    for split in SPLITS:
        totals = dict.fromkeys((*OUTCOMES.values(), "opportunities", "unknown_reference",
                               "adjudicated_opportunities", "missed_violations", "abstentions",
                               "unsupported_passes", "excluded", "reference_disagreements"), 0)
        counts[split] = totals
        shape = schema[split][0]
        for index, row in enumerate(rows(packet.get(split), split)):
            path = f"{split}[{index}]"
            case = fields(row, shape, path)
            for key in ("case_id", "commit_sha", "tree_sha"):
                identity = (key, str(case.get(key)).strip())
                if identity in seen:
                    issues.append(f"{path}.{key} reused across cases")
                seen.add(identity)
            ids = set()
            for n, item in enumerate(rows(case.get("opportunities"), path + ".opportunities")):
                location = f"{path}.opportunities[{n}]"
                item = fields(item, shape["opportunities"][0], location)
                oid = str(item.get("id")).strip()
                if oid in ids:
                    issues.append(f"{location} duplicate opportunity")
                    continue
                ids.add(oid)
                ref, label, observed = (item.get(k) for k in ("reference", "adjudicated", "observed"))
                if ref not in LABELS or label not in LABELS or observed not in LABELS[:-1]:
                    issues.append(f"{location} unsupported label")
                    continue
                reason = item.get("reason")
                if not isinstance(reason, str) or (not reason.strip() and
                        (ref != label or label in ("excluded", "unknown") or observed == "unknown")):
                    issues.append(f"{location} disposition reason required")
                totals["opportunities"] += 1
                totals["reference_disagreements"] += int(ref != label)
                if label == "excluded":
                    totals["excluded"] += 1
                    continue
                # These counters overlap. A false pass misses a breach, as does
                # abstaining on one. Neither unknowns nor exclusions are passes.
                totals["abstentions"] += int(observed == "unknown")
                totals["missed_violations"] += int(label == "violation" and observed != "violation")
                if label == "unknown":
                    totals["unknown_reference"] += 1
                    totals["unsupported_passes"] += int(observed == "conforming")
                    continue
                totals["adjudicated_opportunities"] += 1
                if observed != "unknown":
                    totals[OUTCOMES[label, observed]] += 1
        if not totals["adjudicated_opportunities"]:
            issues.append(f"{split} has no known, in-scope reference outcomes")

    evidence = {k: v for k, v in packet.items() if k != "approval"}
    digest = hashlib.sha256(json.dumps(evidence, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()
    if approval.get("packet_sha256") != digest:
        issues.append("Independent decision must reference this exact packet digest")
    return {"packet_sha256": digest, "issues": issues, "counts": counts,
            "scoring_authorized": False, "status": "independent_verification_required"}


def _unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError("Duplicate JSON field")
    return dict(pairs)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    args = parser.add_mutually_exclusive_group(required=True)
    args.add_argument("--template", action="store_true")
    args.add_argument("--check", type=Path, metavar="PACKET")
    options = parser.parse_args()
    if options.template:
        print(json.dumps(template(), indent=2))
        return 0
    try:
        packet = json.loads(options.check.read_text(encoding="utf-8"), object_pairs_hook=_unique)
        result = inspect_packet(packet)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    print(json.dumps(result, indent=2))
    return int(bool(result["issues"]))


if __name__ == "__main__":
    raise SystemExit(main())
