from copy import deepcopy

import pytest

from scripts.ordinary_architecture_intake import inspect_packet, template


def _example():
    packet = template()
    for name in ("rubric", "study", "approval"):
        for key in packet[name]:
            packet[name][key] = "a" * 64 if key.endswith("_sha256") else key
    for index, split in enumerate(("calibration", "holdout")):
        row = packet[split][0]
        row.update(case_id=split, repository="example/" + split, commit_sha=str(index+1)*40, tree_sha=str(index+3)*40)
        row["opportunities"] = [
            dict(id=str(i), rule="rule", reference=label, adjudicated=label, observed=observed,
                 reason="test disposition")
            for i, (label, observed) in enumerate((
                ("violation", "conforming"), ("conforming", "violation"), ("unknown", "unknown"),
                ("excluded", "unknown"), ("violation", "unknown"), ("violation", "violation"),
                ("unknown", "conforming"), ("conforming", "unknown"),
            ))
        ]
    packet["approval"]["packet_sha256"] = inspect_packet(packet)["packet_sha256"]
    return packet


def test_template_exposes_missing_evidence_and_cannot_approve_anything():
    result = inspect_packet(template())
    assert result["issues"]
    assert not result["scoring_authorized"]


def test_counts_missed_violations_without_swallowing_unknowns_or_exclusions():
    packet = _example()
    before = deepcopy(packet)
    result = inspect_packet(packet)
    assert result["issues"] == []
    assert not result["scoring_authorized"]
    assert "score" not in result
    assert packet == before
    for split in ("calibration", "holdout"):
        counts = result["counts"][split]
        assert counts["opportunities"] == 8
        assert counts["missed_violations"] == 2
        assert counts["false_passes"] == counts["false_positives"] == counts["excluded"] == 1
        assert counts["unsupported_passes"] == 1
        assert counts["abstentions"] == 3
        assert counts["adjudicated_opportunities"] == 5
        assert counts["unknown_reference"] == 2
        assert counts["detected_violations"] == 1


@pytest.mark.parametrize("defect", [
    "leaked_tree", "duplicate_opportunity", "no_holdout", "self_review", "self_approval",
    "unknown_label", "missing_reason", "stale_approval", "invalid_digest", "undeclared_grade",
])
def test_incomplete_packets_are_identified_even_if_the_digest_is_updated(defect):
    packet = _example()
    case = packet["holdout"][0]
    if defect == "leaked_tree":
        case["tree_sha"] = packet["calibration"][0]["tree_sha"]
    elif defect == "duplicate_opportunity":
        case["opportunities"].append(case["opportunities"][0])
    elif defect == "no_holdout":
        packet["holdout"] = []
    elif defect == "self_review":
        packet["study"]["adjudicator"] = packet["study"]["reference_reviewer"]
    elif defect == "self_approval":
        packet["approval"]["authority"] = packet["study"]["producer"].upper()
    elif defect == "unknown_label":
        case["opportunities"][0]["adjudicated"] = "pass"
    elif defect == "missing_reason":
        case["opportunities"][3]["reason"] = ""
    elif defect == "stale_approval":
        packet["rubric"]["version"] += "-updated"
    elif defect == "invalid_digest":
        packet["study"]["holdout_results_sha256"] = "not an artifact"
    elif defect == "undeclared_grade":
        packet["score"] = 100
    if defect != "stale_approval":
        packet["approval"]["packet_sha256"] = inspect_packet(packet)["packet_sha256"]
    result = inspect_packet(packet)
    assert result["issues"] and result["scoring_authorized"] is False


@pytest.mark.parametrize("label", ["unknown", "excluded"])
def test_holdout_without_a_known_reference_population_stays_open(label):
    packet = _example()
    for row in packet["holdout"][0]["opportunities"]:
        row.update(reference=label, adjudicated=label, observed="unknown")
    packet["approval"]["packet_sha256"] = inspect_packet(packet)["packet_sha256"]
    result = inspect_packet(packet)
    assert result["issues"] and result["scoring_authorized"] is False
    assert not result["counts"]["holdout"]["adjudicated_opportunities"]
