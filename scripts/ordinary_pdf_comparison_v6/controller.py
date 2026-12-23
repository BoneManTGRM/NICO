"""Private two-phase comparison core; no standalone execution entry point."""
import base64
import json
from hashlib import sha256
import re

from guarded_launcher import GuardedHold, LAUNCH_HOLDS
from reduce_reports import ANCHORS, first_boundary, missing_revision

ROLES = ("production", "staging", "current")
PROCESSES = ROLES + ("historical_copy",)
STRUCTURAL_KEYS = frozenset({
    "inputs", "scanners", "coverage", "scores", "binding", "record_digest",
    "record_index", "entry", "identity_bound",
    "pdf_b64", "filename", "size_bytes", "digest", "csv_b64",
    "pages", "outlines", "stream_hashes", "native_set", "native_indices",
})
HEX64 = re.compile(r"[a-f0-9]{64}", re.ASCII)
MAX_RECEIPT = 12 * 1024 * 1024
MAX_BYTES = 2 * 1024 * 1024


def _unique_object(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError("duplicate-field")
        obj[key] = value
    return obj


def _is_hex64(value):
    return type(value) is str and bool(HEX64.fullmatch(value))


def _decode(item, field):
    encoded = item.pop(field)
    if type(encoded) is not str or len(encoded) > 4 * ((MAX_BYTES + 2) // 3):
        raise ValueError("transport-size")
    value = base64.b64decode(encoded, validate=True)
    if not 0 < len(value) <= MAX_BYTES:
        raise ValueError("artifact-size")
    return value


def decode_receipt(raw, mode):
    if mode not in {"baseline", "structural"}:
        raise ValueError("receipt-mode")
    if type(raw) is not bytes or not 0 < len(raw) <= MAX_RECEIPT:
        raise ValueError("receipt-size")
    item = json.loads(raw.decode("ascii"), object_pairs_hook=_unique_object)
    wanted = {"pdf_b64", "native_set", "native_indices", "inputs"} if mode == "baseline" else STRUCTURAL_KEYS
    if type(item) is not dict or item.keys() != wanted:
        raise ValueError("receipt-fields")
    item["pdf"] = _decode(item, "pdf_b64")
    if not item["pdf"].startswith(b"%PDF-"):
        raise ValueError("receipt-not-pdf")
    if not _is_hex64(item["native_set"]) or not _is_hex64(item["inputs"]):
        raise ValueError("receipt-native-set")
    if mode == "baseline":
        return item
    if (not all(_is_hex64(item[k]) for k in ("scanners", "coverage", "scores", "record_digest", "entry"))
            or item["binding"] not in ("bound", "withheld", "unknown")
            or type(item["identity_bound"]) is not bool
            or type(item["record_index"]) is not int or not 0 <= item["record_index"] < 1000):
        raise ValueError("receipt-state")
    item["csv_bytes"] = _decode(item, "csv_b64")
    if (type(item["pages"]) is not list or len(item["pages"]) != 22
            or any(type(p) is not str or len(p) > 250000 for p in item["pages"])
            or sum(map(len, item["pages"])) > 1024 * 1024):
        raise ValueError("receipt-pages")
    streams = item["stream_hashes"]
    if type(streams) is not list or len(streams) != 22 or not all(map(_is_hex64, streams)):
        raise ValueError("receipt-streams")
    outlines = item["outlines"]
    if (type(outlines) is not list or len(outlines) > 500 or any(
        type(row) is not list or len(row) != 3
        or type(row[0]) is not int or not 0 <= row[0] <= 12
        or type(row[1]) is not str or len(row[1]) > 1024
        or type(row[2]) is not int or not 0 <= row[2] < 22
        for row in outlines
    )):
        raise ValueError("receipt-outlines")
    if not _is_hex64(item["digest"]):
        raise ValueError("receipt-digest")
    return item


def _catalog(manifest):
    # IDs are fixed by immutable inputs before any child runs. Include both
    # origin and pinned bytes so two separately mounted copies stay distinct.
    if not 0 < len(manifest) <= 4096:
        raise ValueError("native-catalog-size")
    paths = tuple(sorted(manifest))
    labels = tuple("N" + sha256(
        name.encode("utf-8") + b"\0" + bytes.fromhex(manifest[name])
    ).hexdigest()[:16] for name in paths)
    if len(set(labels)) != len(paths):
        raise ValueError("native-catalog-collision")
    return paths, labels


def _members(row, paths):
    indices = row.pop("native_indices")
    if (type(indices) is not list or not 0 < len(indices) <= len(paths)
            or any(type(i) is not int or not 0 <= i < len(paths) for i in indices)
            or indices != sorted(set(indices))):
        raise ValueError("native-indices")
    # Reconstruct the original V16 digest. Never accept an independent hint.
    encoded = "\n".join(paths[i] for i in indices).encode("ascii")
    if sha256(encoded).hexdigest() != row["native_set"]:
        raise ValueError("native-indices-digest")
    return frozenset(indices)


def _drift(phase, members, labels):
    # No child string, address, path, common object or whole-set digest leaves.
    different = sorted(set.union(*map(set, members.values())) -
                       set.intersection(*map(set, members.values())))
    return {
        "status": "held", "stage": "native-closure-drift", "phase": phase,
        "truncated": len(different) > 32,
        "differences": [
            {"id": labels[i], "present_in": [r for r in PROCESSES if i in members[r]]}
            for i in different[:32]
        ],
    }


def run_comparison(launch, manifest):
    """Use only the exact approved launcher, with isolated fresh processes.

    The launcher must enforce absolute deadline, bounded pipes, exact mounts
    and identity, cleanup, no logs/artifacts, and no execution without approval.
    Never forward exceptions from the launcher or from private receipt parsing.
    """
    stage = "historical-controls"
    try:
        paths, labels = _catalog(manifest)
        members = {}
        baselines = {}
        inputs = {}
        baseline_native = set()
        for role in PROCESSES:
            stage = "historical-launch"
            raw = launch(role, "baseline")
            stage = "historical-receipt"
            receipt = decode_receipt(raw, "baseline")
            members[role] = _members(receipt, paths)
            baseline_native.add(receipt["native_set"])
            data = receipt["pdf"]
            if role in ANCHORS and sha256(data).hexdigest() != ANCHORS[role]:
                return {"status": "held", "stage": "historical-anchor-mismatch", "control": role}
            if role == "production":
                encoded = base64.b64encode(data)
                if (len(encoded) != 185972 or sha256(encoded).hexdigest() !=
                        "24aac15654a63f0cea6cdd040eff6c2f043b3a67e39f2185209f599d741c75d1"):
                    return {"status": "held", "stage": "historical-base64-mismatch"}
            baselines[role] = data
            inputs[role] = receipt["inputs"]
        if len(baseline_native) != 1 or len(set(members.values())) != 1:
            return _drift("baseline", members, labels)
        stage = "structural-replay"
        members = {}
        snapshots = {}
        structural_native = set()
        for role in PROCESSES:
            stage = "structural-launch"
            raw = launch(role, "structural")
            stage = "structural-receipt"
            row = decode_receipt(raw, "structural")
            members[role] = _members(row, paths)
            structural_native.add(row.pop("native_set"))
            if row["inputs"] != inputs[role] or row["pdf"] != baselines[role]:
                return {"status": "held", "stage": "structural-replay-mismatch", "control": role}
            row["structural_pdf"] = row.pop("pdf")
            row["baseline_pdf"] = baselines[role]
            snapshots[role] = row
        if len(structural_native) != 1 or len(set(members.values())) != 1:
            return _drift("structural", members, labels)
        # Require equivalent inputs across mounts, including insertion order
        # and all three EN/es-MX/EN calls, before interpreting output.
        for group in (("staging", "current"),
                      ("production", "historical_copy")):
            if len({snapshots[r]["inputs"] for r in group}) != 1:
                return {"status": "held", "stage": "fixture-input-drift"}
        stage = "private-evidence-reducer"
        reference = snapshots["staging"]
        current = first_boundary(snapshots["current"], reference)
        policy = missing_revision(snapshots["production"], snapshots["historical_copy"])
        passed = current == "exact-match" and policy == "withheld"
        return {"status": "compared" if passed else "held",
                "current_bound": current,
                "missing_revision": policy}
    except GuardedHold as held:
        result = {"status": "held", "stage": held.stage if held.stage in LAUNCH_HOLDS else stage}
        if role in PROCESSES:
            result["control"] = role
        return result
    except Exception:
        return {"status": "held", "stage": stage}
