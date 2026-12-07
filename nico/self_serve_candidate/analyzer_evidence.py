"""Read-time execution evidence for private automated requester reports."""
from collections.abc import Mapping

from nico.comprehensive_client_readiness_v59 import _tool
from nico.comprehensive_scanner_inventory_v1 import _scanner_metadata
from nico.self_serve_candidate.github_source_identity import assessment_binding, source_verified
from nico.self_serve_candidate.scanner_dispatch import accepted_repository, scan_id as reserved_scan_id
from nico.snapshot_execution_inputs import requester_inventory_binding
from nico.self_serve_candidate.source_scope import ordinary_source_verified
from nico.storage import STORE
from nico.v2_scanner_reconciliation import KNOWN_SCANNERS, declared_commit_values, explicit_execution_deficit


_COMPLETE = {"complete", "completed", "completed_clean", "completed_no_findings", "completed_with_findings",
             "passed", "success", "verified_complete"}
_EXCLUDED = {"not_applicable", "not_required", "inapplicable"}


def _rows(section, key):
    values = section.get(key, [])
    if not isinstance(values, list) or not all(isinstance(row, Mapping) for row in values):
        raise ValueError("scanner_population_invalid")
    indexed = {}
    for row in values:
        aliases = {_tool(row[k]) for k in ("scanner_name", "scanner", "tool", "analyzer") if row.get(k)}
        name = _tool(row)
        if aliases and aliases != {name}:
            raise ValueError("scanner_name_mismatch")
        indexed[name] = row
    if len(indexed) != len(values) or not indexed.keys() <= KNOWN_SCANNERS:
        raise ValueError("scanner_population_invalid")
    return indexed


def _states(row):
    return {str(row[key]).lower().replace("-", "_") for key in ("state", "status") if key in row}


def _succeeded(row, *, verified_capture=False):
    verified = [row[key] for key in ("verified", "verified_complete", "verified_for_this_report") if key in row]
    states = _states(row)
    if "execution_state" in row:
        states.add(str(row["execution_state"]).casefold().replace("-", "_"))
    return (bool(states) and states <= _COMPLETE
            and row.get("completed") is not False and (verified_capture or bool(verified))
            and all(value is True for value in verified)
            and row.get("source_checkout_verified") is not False and not explicit_execution_deficit(row))


def _retained_scan(scan_id):
    # Comprehensive reservations and scanner receipts use distinct storage adapters.
    # A healthy reservation store cannot qualify the scanner service's memory fallback.
    if not STORE.persistence_available:
        return None
    return STORE.get("scanner_runs", scan_id)


def _bound_rows(record, canonical, reservation):
    identity = record["identity"]
    if any(canonical.get("identity", {}).get(k) != identity[k] for k in ("run_id", "repository", "commit_sha")):
        return None
    stages = record["stage_results"]
    dep = stages.get("dependency_security_static_analysis", {})
    triage = stages.get("deep_scanner_triage", {})
    scanner = dep.get("scanner", {})
    references = {section["scan_id"] for section in (dep, scanner, triage, triage.get("scanner_triage", {}))
                  if section.get("scan_id")}
    expected_scan_id = reserved_scan_id(reservation["request_sha256"])
    if references != {expected_scan_id}:
        return None
    scan_id = expected_scan_id
    # A browser projection and an in-process worker cache may outlive a revoked or replaced receipt.
    scan = _retained_scan(scan_id)
    if (not isinstance(scan, Mapping) or scan.get("scan_id") != scan_id
            or scan.get("status") != "complete" or scan.get("snapshot_match") is not True
            or any(not identity.get(k) or scan.get(k) != identity[k]
                   for k in ("run_id", "repository", "customer_id", "project_id"))
            or any(scan.get(k) != identity["commit_sha"] for k in ("snapshot_commit_sha", "actual_commit_sha"))):
        return None
    snapshot = stages["immutable_repository_snapshot"]["snapshot"]
    source = snapshot["requester_source"]
    if (scan.get("requester_execution") != "started" or not scan.get("requester_execution_started_at")
            or scan.get("snapshot_id") != snapshot["snapshot_id"] or snapshot.get("provider_access_observed") is not True
            or scan.get("requester_source") != source or scan.get("verified_checkout_source") != source):
        return None
    if accepted_repository(identity, reservation) != source["repository_id"]:
        return None
    manifest = stages["repository_and_delivery_evidence"]["repository_evidence"]["execution_input_manifest"]
    inventory = requester_inventory_binding(manifest, identity["commit_sha"], snapshot["tree_sha"])
    if scan.get("requester_inventory") != inventory:
        return None
    binding = assessment_binding(source, expected_scan_id, snapshot["snapshot_id"], identity["customer_id"],
                                 identity["project_id"], inventory)
    sections = (canonical, canonical.get("assessment", {}))
    populations = [_rows(section, key) for section in sections for key in (
        "requested_scanner_records", "scanner_execution_records", "not_applicable_scanner_records")]
    declared = set().union(*populations)
    if not declared:
        return None
    stage_rows = _rows(dep, "scanner_execution_records")
    observations = _rows(scan, "scanner_results")
    from nico.snapshot_scanner_worker import REQUESTER_PARENT_ANALYZERS

    expected = REQUESTER_PARENT_ANALYZERS
    if (sorted(scan.get("tools_requested", [])) != sorted(expected) or set(observations) != set(expected)
            or set(stage_rows) != set(expected) or declared != set(expected) or scan.get("cpp_worker_child")):
        return None
    reference = "scanner_runs/" + scan_id
    if any(row.get("evidence_reference") != reference or row.get("scan_id") != scan_id
           for row in stage_rows.values()):
        return None
    requested = set(observations)
    for section in (*sections, scanner, scan, *(value.get("live_scanner_evidence", {}) for value in sections)):
        if any(section.get(key) for key in ("timed_out_tools", "unavailable_tools", "failed_tools", "skipped_tools")):
            return None
        for key in ("requested_analyzers", "applicable_analyzers", "tools_requested"):
            if key in section:
                if not isinstance(section[key], list):
                    return None
                requested.update(_tool(tool) for tool in section[key])
    if declared != requested:
        return None
    return scan, binding, observations, [*populations, stage_rows]


def analyzers_allow_issuance(record, canonical, reservation):
    """A failed or missing analyzer can yield neither an edition nor a download."""
    try:
        if not source_verified(record) or not ordinary_source_verified(record, canonical):
            return False
        bound = _bound_rows(record, canonical, reservation)
        if bound is None:
            return False
        scan, binding, observations, populations = bound
        commit = record["identity"]["commit_sha"]
        completed = False
        for name, raw in observations.items():
            rows = [population[name] for population in populations if name in population]
            observed = _scanner_metadata(raw, scan=scan, commit=commit, requester_assessment=binding)
            artifact = observed["raw_artifact"]
            if (not observed["source_identity_verified"] or artifact.get("availability") != "verified"
                    or artifact.get("storage_backend") != "postgres"
                    or raw.get("raw_artifact_retention_complete") is not True):
                # A filesystem cache can support diagnostics, not prove that the
                # same private observation survives a worker or replica change.
                return False
            excluded = observed["applicability_observation_verified"]
            # The NICO pilot is commissioned for all nine parent analyzers. An
            # applicability receipt cannot stand in for one of those executions.
            if excluded and binding["repository_id"] == 1282576027 and binding["repository"] == "BoneManTGRM/NICO":
                return False
            for row in rows:
                digests = {d for d in (row.get("raw_artifact_sha256"), row.get("raw_artifact", {}).get("sha256"))
                           if d is not None}
                if (declared_commit_values(row) != {commit} or digests != {artifact["sha256"]}
                        or row.get("exact_commit_match") is False or row.get("scan_id", scan["scan_id"]) != scan["scan_id"]
                        or row.get("evidence_reference", "scanner_runs/" + scan["scan_id"]) != "scanner_runs/" + scan["scan_id"]
                        or any(key in row and row[key] != scan[key]
                               for key in ("run_id", "repository", "customer_id", "project_id"))):
                    return False
                if excluded:
                    if (row.get("applicable") is not False or row.get("completed") is True
                            or row.get("applicability_state", "not_applicable") != "not_applicable"
                            or not _states(row) or not _states(row) <= _EXCLUDED
                            or (row.get("applicability_evidence") or {}).get("inventory_sha256")
                            != observed.get("applicability_inventory_sha256")):
                        return False
                elif not _succeeded(row) or row.get("applicable") is False:
                    return False
            if excluded:
                if (raw.get("applicable") is not False or not _states(raw) or not _states(raw) <= _EXCLUDED
                        or raw.get("completed") is True or raw.get("verified_for_this_report") is True):
                    return False
            else:
                if name == "typescript" and artifact.get("requester_typescript_observation_verified") is not True:
                    return False
                valid_exit = observed["returncode_valid"] is True or observed["exit_code"] == 0
                if (not _succeeded(raw, verified_capture=True) or not valid_exit
                        or raw.get("applicable") is False or observed["output_capture_complete"] is not True
                        or observed["execution_observed"] is not True or raw.get("current_run") is not True):
                    return False
                completed = True
        return completed
    except (AttributeError, KeyError, TypeError, ValueError):
        return False
