"""Private two-phase comparison core; no standalone execution entry point."""
import base64
import json
from hashlib import sha256
import re

from guarded_launcher import GuardedHold, LAUNCH_HOLDS
from reduce_reports import ANCHORS, compare

ROLES = ("production", "staging", "diagnostic")
STRUCTURAL_KEYS = frozenset({
    "pdf_b64", "filename", "size_bytes", "digest", "csv_b64",
    "pages", "outlines", "stream_hashes", "native_set", "native_indices", "yaml_probe",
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
    wanted = {"pdf_b64", "native_set", "native_indices", "yaml_probe"} if mode == "baseline" else STRUCTURAL_KEYS
    if type(item) is not dict or item.keys() != wanted:
        raise ValueError("receipt-fields")
    item["pdf"] = _decode(item, "pdf_b64")
    if not item["pdf"].startswith(b"%PDF-"):
        raise ValueError("receipt-not-pdf")
    if not _is_hex64(item["native_set"]):
        raise ValueError("receipt-native-set")
    if mode == "baseline":
        return item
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


def _probe(row, indices, labels):
    fields = row.pop("yaml_probe")
    if type(fields) is not list or len(fields) != 3:
        raise ValueError("probe-shape")
    site, window, usage = fields
    if (site not in ("absent", "other", "controls", "receipt", "snapshot", "installer", "init")
            or window not in ("absent", "setup", "rich", "render", "unknown")
            or type(usage) is not int or not 0 <= usage <= 7
            or (site == "absent") != (window == "absent")
            or (site == "absent" and usage != 0)):
        raise ValueError("probe-fields")
    mapped = any(labels[i] == "N67782b6553c6cea2" for i in indices)
    if mapped != (site != "absent"):
        raise ValueError("probe-origin")
    flags = ("configuration", "workflow-compose", "other-parser")
    return {"site": site, "window": window,
            "calls": [name for i, name in enumerate(flags) if usage & (1 << i)]}


def _drift(phase, members, labels, probes):
    # No child string, address, path, common object or whole-set digest leaves.
    different = sorted(set.union(*map(set, members.values())) -
                       set.intersection(*map(set, members.values())))
    return {
        "status": "held", "stage": "native-closure-drift", "phase": phase,
        "truncated": len(different) > 32,
        "yaml_probe": {r: probes[r] for r in ROLES},
        "differences": [
            {"id": labels[i], "present_in": [r for r in ROLES if i in members[r]]}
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
        members, probes = {}, {}
        baselines = {}
        baseline_native = set()
        for role in ROLES:
            stage = "historical-launch"
            raw = launch(role, "baseline")
            stage = "historical-receipt"
            receipt = decode_receipt(raw, "baseline")
            members[role] = _members(receipt, paths)
            probes[role] = _probe(receipt, members[role], labels)
            baseline_native.add(receipt["native_set"])
            data = receipt["pdf"]
            if role in ANCHORS and sha256(data).hexdigest() != ANCHORS[role]:
                return {"status": "held", "stage": "historical-anchor-mismatch", "control": role}
            baselines[role] = data
        if len(baseline_native) != 1 or len(set(members.values())) != 1:
            return _drift("baseline", members, labels, probes)
        stage = "structural-replay"
        members, probes = {}, {}
        snapshots = {}
        structural_native = set()
        for role in ROLES:
            stage = "structural-launch"
            raw = launch(role, "structural")
            stage = "structural-receipt"
            row = decode_receipt(raw, "structural")
            members[role] = _members(row, paths)
            probes[role] = _probe(row, members[role], labels)
            structural_native.add(row.pop("native_set"))
            if row["pdf"] != baselines[role]:
                return {"status": "held", "stage": "structural-replay-mismatch", "control": role}
            row["structural_pdf"] = row.pop("pdf")
            row["baseline_pdf"] = baselines[role]
            snapshots[role] = row
        if len(structural_native) != 1 or len(set(members.values())) != 1:
            return _drift("structural", members, labels, probes)
        stage = "private-evidence-reducer"
        return {"status": "compared", "fixture": "small-en", "sqlite": "verified",
                "historical_controls": "both-matched", "relations": compare(snapshots)}
    except GuardedHold as held:
        result = {"status": "held", "stage": held.stage if held.stage in LAUNCH_HOLDS else stage}
        if role in ROLES:
            result["control"] = role
        return result
    except Exception:
        return {"status": "held", "stage": stage}
