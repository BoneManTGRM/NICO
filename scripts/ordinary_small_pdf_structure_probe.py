"""Private structural comparison for three synthetic small English outputs.
Inputs and PyPDF2-compatible parsing stay in memory. No artifacts or raw values are emitted.
This distinguishes selected extracted properties, not complete visual equality.
"""
from base64 import b64decode
from hashlib import sha256
from io import BytesIO
from pypdf import PdfReader

_EXPECTED_ORDER = ("production", "diagnostic", "staging")

def _bytes(snapshot):
    encoded = snapshot["pdf_base64"]
    if not isinstance(encoded, str) or not 0 < len(encoded) <= 4_000_000:
        raise ValueError("PDF_INPUT")
    raw = b64decode(encoded, validate=True)
    if not raw.startswith(b"%PDF-"):
        raise ValueError("PDF_INPUT")
    return raw

def _csv(snapshot):
    data = snapshot["evidence_csv"]
    if not isinstance(data, str) or not 0 < len(data) <= 500_000:
        raise ValueError("CSV_INPUT")
    return data.encode("utf-8")

def _parsed(raw, evidence):
    digest = sha256(evidence).hexdigest()
    pdf = PdfReader(BytesIO(raw), strict=True)
    if pdf.is_encrypted or not 0 < len(pdf.pages) <= 80:
        raise ValueError("PDF_INPUT")
    text = tuple(page.extract_text() for page in pdf.pages)
    if any(type(s) is not str or len(s) > 100_000 for s in text):
        raise ValueError("EXTRACTION_UNCERTAIN")
    # Remove only the digest token on a page with the expected manifest labels.
    # Whitespace inside a wrapped digest is not silently normalized.
    hits = [(i, s.count(digest)) for i, s in enumerate(text)
            if "Artifact" in s and "Filename" in s and "SHA-256" in s and digest in s]
    masked = None
    if len(hits) == 1 and hits[0][1] == 1 and sum(s.count(digest) for s in text) == 1:
        idx = hits[0][0]
        masked = tuple(s.replace(digest, "<EVIDENCE_CSV_DIGEST>", 1) if i == idx else s
                       for i, s in enumerate(text))
    geometry = tuple(
        (p.rotation, *tuple(v for box in (p.mediabox, p.cropbox) for v in box))
        for p in pdf.pages
    )
    return text, geometry, masked

def classify(snapshots, known_sha256):
    """Known pinned PDF digests supplied privately only for production and staging."""
    if set(snapshots) != set(_EXPECTED_ORDER) or set(known_sha256) != {"production", "staging"}:
        raise ValueError("SNAPSHOT_SET")
    loaded = {}
    for key in _EXPECTED_ORDER:
        raw = _bytes(snapshots[key])
        evidence = _csv(snapshots[key])
        if key in known_sha256 and sha256(raw).hexdigest() != known_sha256[key]:
            raise ValueError("BASELINE_NOT_REPRODUCED")
        loaded[key] = (raw, evidence, _parsed(raw, evidence))
    result = {}
    for key in ("production", "staging"):
        case, target = loaded["diagnostic"], loaded[key]
        at, ag, am = case[2]
        bt, bg, bm = target[2]
        result[key] = {
            "pdf_bytes_match": case[0] == target[0],
            "evidence_csv_matches": case[1] == target[1],
            "page_geometry_matches": ag == bg,
            "extracted_text_matches": at == bt,
            "manifest_digest_isolated": None if am is None or bm is None else am == bm,
        }
    return result

"""Synthetic test-process only. Do not import in production or persist observations."""
from contextlib import contextmanager
from re import fullmatch
from unittest.mock import patch

BOUNDARIES = ("premium_return", "sanitizer_input", "sanitizer_output", "composer_input")
_MAX_CALLS = 8

@contextmanager
def capture_boundaries(diagnostics):
    seen = {name: [] for name in BOUNDARIES}
    incomplete = set()
    original = diagnostics._record

    def capture(name, observation):
        if name in seen:
            if (type(observation) is not dict or type(observation.get("pages")) is not int
                    or type(observation.get("sha256")) is not str
                    or not fullmatch(r"[0-9a-f]{64}", observation["sha256"])
                    or len(seen[name]) >= _MAX_CALLS):
                incomplete.add(name)
            else:
                seen[name].append((observation["pages"], observation["sha256"]))
        original(name, observation)

    try:
        with patch.object(diagnostics, "_record", capture):
            yield seen, incomplete
    finally:
        # Caller must compare within privately nested scopes.
        for observations in seen.values():
            observations.clear()
        incomplete.clear()

def compare_boundaries(left, right):
    """Emit fixed labels and equality flags, retaining no observations."""
    lhs, lhs_incomplete = left
    rhs, rhs_incomplete = right
    output = {}
    for name in BOUNDARIES:
        a, b = lhs[name], rhs[name]
        output[name] = (a == b if name not in lhs_incomplete and name not in rhs_incomplete
                        and 0 < len(a) == len(b) <= _MAX_CALLS else None)
    return output

# worker-side snapshot: run once per pinned revision in a separate interpreter.
# Caller preflights configured network denial, identical runtime and fonts, and revision.
# Run through a bounded private result pipe, never console logging or artifact output.
import hashlib
import json

def private_witness(snapshot, boundaries):
    raw = _bytes(snapshot)
    evidence = _csv(snapshot)
    text, geometry, masked = _parsed(raw, evidence)

    def signature(value):
        data = json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode()
        return hashlib.sha256(data).hexdigest()

    seen, incomplete = boundaries
    return {
        "pdf": hashlib.sha256(raw).hexdigest(),
        "csv": hashlib.sha256(evidence).hexdigest(),
        "geometry": signature([[str(value) for value in page] for page in geometry]),
        "text": signature(text),
        "masked_text": None if masked is None else signature(masked),
        "boundaries": {
            key: [list(obs) for obs in seen[key]]
            if key not in incomplete and 0 < len(seen[key]) <= _MAX_CALLS else None
            for key in BOUNDARIES
        },
    }

def controller(witnesses, pinned_baselines):
    if set(witnesses) != {"production", "diagnostic", "staging"}:
        return {"status": "inconclusive"}
    if set(pinned_baselines) != {"production", "staging"}:
        return {"status": "inconclusive"}
    if any(witnesses[key]["pdf"] != pinned_baselines[key] for key in pinned_baselines):
        return {"status": "baseline-not-reproduced"}
    diff = {}
    for key in ("production", "staging"):
        x, y = witnesses["diagnostic"], witnesses[key]
        fields = {}
        for name in ("pdf", "csv", "geometry", "text", "masked_text"):
            fields[name] = None if x[name] is None or y[name] is None else x[name] == y[name]
        for name in BOUNDARIES:
            a, b = x["boundaries"][name], y["boundaries"][name]
            fields[name] = None if a is None or b is None or len(a) != len(b) else a == b
        diff[key] = fields
    return {"status": "compared", "equal": diff}

# Add to the previously prepared private reducer module. No launch on import.
def render_owned_small(*, observe_boundaries=True):
    from nico import pdf_cap_failure_diagnostics as diagnostics
    from nico.comprehensive_spanish_client_surface_localization_v86 import (
        install_comprehensive_spanish_client_surface_localization_v86,
    )
    from nico.phase17_canonical_artifact_rebuild_v1 import rebuild_client_artifacts
    from tests.test_v2_premium_report_renderer import _package
    from copy import deepcopy
    from contextlib import nullcontext

    install_comprehensive_spanish_client_surface_localization_v86()
    no_observation = ({name: [] for name in BOUNDARIES}, set())
    capture = capture_boundaries(diagnostics) if observe_boundaries else nullcontext(no_observation)
    with capture as seen:
        with diagnostics.pdf_cap_identity(None):
            first = rebuild_client_artifacts(deepcopy(_package("en")))
        witness = private_witness(first, seen)
        del first
    # Reproduce the exact prior render order. Never emit Spanish bytes or its witness.
    rebuild_client_artifacts(deepcopy(_package("es-MX")))
    repeated = rebuild_client_artifacts(deepcopy(_package("en")))
    if hashlib.sha256(_bytes(repeated)).hexdigest() != witness["pdf"]:
        raise ValueError("SAME_PROCESS_REPRODUCTION_FAILED")
    del repeated
    return witness


def write_private_worker_output(result_fd):
    """Emit only a bounded machine witness on a pre-opened private descriptor."""
    import os
    raw = json.dumps(render_owned_small(), sort_keys=True, separators=(",", ":")).encode("ascii")
    if len(raw) > 8192:
        raise ValueError("WITNESS_SIZE")
    with os.fdopen(result_fd, "wb", closefd=True) as f:
        f.write(raw)

# Private CLI entrypoint; no execution without a separate exact named approval.
import argparse
import os
from pathlib import Path
import re
import socket
import subprocess
import sys

ROOTS = {
    "production": "bb832500af802c18477fbc24eb6577930008a257",
    "diagnostic": "2aeaa8702e2f99a8f00706ebde5364eea1231a20",
    "staging": "164486315ffe153828874ae0598281c2233c02bd",
}
VERSIONS = {"reportlab": "5.1.0", "pillow": "13.0.0", "pypdf": "6.21.4"}

def require_runtime():
    from importlib.metadata import version
    if sys.version_info[:3] != (3, 11, 18):
        raise ValueError("PYTHON_VERSION")
    if any(version(name) != value for name, value in VERSIONS.items()):
        raise ValueError("PDF_VERSION")
    os_info = {}
    for line in Path("/etc/os-release").read_text(encoding="utf-8").splitlines():
        if "=" in line:
            key, value = line.split("=", 1)
            os_info[key] = value.strip('"')
    if os_info.get("ID") != "ubuntu" or os_info.get("VERSION_ID") != "24.04":
        raise ValueError("OS_VERSION")

def git_read(root, *args):
    result = subprocess.run(
        ["git", "--no-optional-locks", "-C", str(root), *args],
        stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        check=True, text=True, timeout=20,
        env={"PATH": "/usr/bin:/bin", "GIT_CONFIG_NOSYSTEM": "1",
             "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_NO_REPLACE_OBJECTS": "1"},
    )
    return result.stdout.strip()

def require_checkout(root, revision):
    if git_read(root, "rev-parse", "--show-toplevel") != str(root):
        raise ValueError("CHECKOUT_ROOT")
    if git_read(root, "rev-parse", "HEAD") != revision:
        raise ValueError("CHECKOUT_REVISION")
    if (git_read(root, "status", "--porcelain=v1", "--untracked-files=all")
            or git_read(root, "clean", "-ndx")):
        raise ValueError("CHECKOUT_DIRTY_OR_IGNORED")

def validate_witness(item):
    labels = {"pdf", "csv", "geometry", "text", "masked_text", "boundaries"}
    def digest(value):
        return isinstance(value, str) and bool(re.fullmatch(r"[0-9a-f]{64}", value))
    if type(item) is not dict or set(item) != labels:
        raise ValueError("WITNESS_FIELDS")
    if any(not digest(item[key]) for key in ("pdf", "csv", "geometry", "text")):
        raise ValueError("WITNESS_DIGEST")
    if item["masked_text"] is not None and not digest(item["masked_text"]):
        raise ValueError("WITNESS_DIGEST")
    bounds = item["boundaries"]
    if type(bounds) is not dict or set(bounds) != set(BOUNDARIES):
        raise ValueError("WITNESS_BOUNDARIES")
    for calls in bounds.values():
        if calls is None:
            continue
        if type(calls) is not list or not 1 <= len(calls) <= _MAX_CALLS:
            raise ValueError("WITNESS_CALLS")
        for one in calls:
            if (type(one) is not list or len(one) != 2 or type(one[0]) is not int
                    or not 0 < one[0] <= 80 or not digest(one[1])):
                raise ValueError("WITNESS_BOUNDARY_CALL")
    return item

def worktree_result(root, role, isolated_home):
    revision = ROOTS[role]
    require_checkout(root, revision)
    host_namespace = os.readlink("/proc/self/ns/net")
    env = {
        "PATH": "/usr/local/bin:/usr/bin:/bin", "HOME": str(isolated_home),
        "LC_ALL": "C.UTF-8", "TZ": "UTC",
        "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": "/dev/null",
        "GIT_NO_REPLACE_OBJECTS": "1",
    }
    fd = os.memfd_create("private-pdf-comparison", os.MFD_CLOEXEC)
    try:
        cmd = ["/usr/bin/unshare", "--user", "--map-current-user", "--net", "--",
               sys.executable, "-I", "-B", str(Path(__file__).resolve()),
               "--worker", role, str(root), host_namespace, str(fd)]
        subprocess.run(cmd, cwd=str(root), env=env, pass_fds=(fd,), timeout=300,
                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True)
        if not 0 < os.fstat(fd).st_size <= 8192:
            raise ValueError("PRIVATE_OUTPUT_SIZE")
        os.lseek(fd, 0, os.SEEK_SET)
        item = json.loads(os.read(fd, 8193).decode("ascii"))
        return validate_witness(item)
    finally:
        os.close(fd)

def run_exact_comparison(directories, baseline_sha256):
    from tempfile import TemporaryDirectory
    require_runtime()
    with TemporaryDirectory(prefix="owned-pdf-compare-") as scratch:
        witnesses = {}
        for role in ROOTS:
            home = Path(scratch) / role
            home.mkdir(mode=0o700)
            witnesses[role] = worktree_result(
                Path(directories[role]).resolve(strict=True), role, home
            )
        return controller(witnesses, baseline_sha256)

def worker_main(argv):
    role, directory, external_namespace, descriptor = argv
    root = Path(directory).resolve(strict=True)
    if os.readlink("/proc/self/ns/net") == external_namespace:
        raise ValueError("NETWORK_NAMESPACE_NOT_ISOLATED")
    if any(name != "lo" for _, name in socket.if_nameindex()):
        raise ValueError("UNEXPECTED_NETWORK_INTERFACE")
    require_checkout(root, ROOTS[role])
    require_runtime()
    sys.path.insert(0, str(root))
    write_private_worker_output(int(descriptor))

def main():
    if len(sys.argv) == 6 and sys.argv[1] == "--worker":
        worker_main(sys.argv[2:])
        return
    cli = argparse.ArgumentParser()
    for role in ROOTS:
        cli.add_argument("--" + role, required=True)
    cli.add_argument("--production-golden", required=True)
    cli.add_argument("--staging-golden", required=True)
    opts = vars(cli.parse_args())
    baselines = {role: opts[role+"_golden"] for role in ("production", "staging")}
    if any(not re.fullmatch(r"[0-9a-f]{64}", digest) for digest in baselines.values()):
        raise ValueError("BASELINE_IDENTITY")
    result = run_exact_comparison({role: opts[role] for role in ROOTS}, baselines)
    print(json.dumps(result, sort_keys=True))

if __name__ == "__main__":
    try:
        main()
    except Exception:
        if "--worker" not in sys.argv:
            print('{"status":"preflight-or-comparison-held"}')
        raise SystemExit(1) from None
