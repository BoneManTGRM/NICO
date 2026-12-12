"""Stage-local assembly from real analyzer observations; never a source of authority."""
from __future__ import annotations

from nico.canonical_complexity_union_v1 import (
    AuthoritativeSourceInventory,
    ProductionMeasurementBatch,
    ProductionObservation,
    _inventory,
    _PRODUCTION_METHODS,
)
from nico.exact_source_python_measurement_v1 import CapturedBlob, _digest, _identifier
from nico.repository_profile_coverage_v1 import (
    PROTECTED_COMPILER_KEY, successful_coverage_paths, verify_protected_compiler_profile,
)


def assemble_production_measurements(
    authority: AuthoritativeSourceInventory,
    *,
    stage_id: str,
    source_texts: dict[str, str],
    measured: dict,
    profile: dict,
    observed_inputs: dict[str, str],
) -> ProductionMeasurementBatch:
    """Call before the stage persists anything.

    The stage verifies the admitted requester and source transport, then owns
    the analyzer's observer and passes its private dictionary here. Do not use
    a dictionary loaded from a report or cache. The union must re-hash against
    the authoritative Git tree. Do not persist this batch or return it outside
    the originating evidence stage.
    """
    _, members, _, tree_digest = _inventory(authority)
    version = measured.get("analyzer_version")
    paths = measured.get("analyzed_source_paths")
    if (not _identifier(stage_id) or type(source_texts) is not dict
            or type(version) is not str or version not in _PRODUCTION_METHODS
            or type(profile) is not dict or type(observed_inputs) is not dict
            or type(paths) is not list or len(paths) > len(members)
            or any(type(path) is not str for path in paths)
            or paths != sorted(set(paths)) or type(measured.get("files_analyzed")) is not int
            or len(paths) != measured["files_analyzed"]):
        raise ValueError("same_stage_analyzer_membership_invalid")
    # Review-only lexical results can coexist with verified Python or C/C++.
    # Join the same filtered population the profile and input observer use.
    paths = sorted(successful_coverage_paths(measured, set(paths)))
    if set(paths) != set(observed_inputs) or paths != profile.get("analyzed_source_paths"):
        raise ValueError("same_stage_analyzer_observation_required")
    # The profile hash retained by the stage also carries compiler provenance.
    verify_protected_compiler_profile(profile, required=True)
    if profile.get(PROTECTED_COMPILER_KEY) != measured.get(PROTECTED_COMPILER_KEY):
        raise ValueError("same_stage_protected_compiler_proof_mismatch")
    observations = []
    for path in paths:
        member = members.get(path)
        text = source_texts.get(path)
        if (member is None or member[1] != "production"
                or member[0].mode not in {"100644", "100755"} or type(text) is not str
                or len(text) > member[0].size):
            raise ValueError("exact_production_member_required")
        try:
            data = text.encode("utf-8", errors="strict")
        except UnicodeError as exc:
            raise ValueError("production_utf8_input_required") from exc
        if len(data) != member[0].size:
            raise ValueError("production_input_size_mismatch")
        observations.append(ProductionObservation(
            CapturedBlob(path, member[0].oid, data), observed_inputs[path], "analyzed",
        ))
    return ProductionMeasurementBatch(
        authority.binding, stage_id, tree_digest, _digest(profile), version, tuple(observations),
    )
