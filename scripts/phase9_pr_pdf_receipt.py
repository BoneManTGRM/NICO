"""Write only measured, synthetic fixture metadata for successful workflow checks."""
import hashlib
import io
import json
import os
from pathlib import Path
import re
import sys

from pypdf import PdfReader

GROUPS = {
    "spanish": ("phase9-synthetic-spanish-proof", ["nico-es-MX-synthetic-draft.pdf"]),
    "parity": ("owned-parity-pdf-proof", [f"{s}-{l}.pdf" for s in ("small", "rich", "phase9") for l in ("en", "es-MX")]),
    "seven-row": ("owned-seven-row-pdf-proof", ["en.pdf", "es-MX.pdf"]),
}


def read_proof(path):
    if path.is_symlink() or not path.is_file() or not 0 < path.stat().st_size <= 1_000_000:
        raise ValueError("invalid local proof file")
    return json.loads(path.read_bytes())


def expected_measurements(group, folder, name, revision):
    if group == "spanish":
        proof = read_proof(folder / "build-proof.json")
        if (proof["schema"] != "nico.phase9.synthetic-spanish-pdf-proof.v1"
                or proof["checkout_sha"] != revision
                or proof["workflow_run_id"] != os.environ["GITHUB_RUN_ID"]
                or proof["workflow_run_attempt"] != os.environ["GITHUB_RUN_ATTEMPT"]
                or proof["repository"] != os.environ["GITHUB_REPOSITORY"]
                or proof["report_language"] != "es-MX"
                or proof["synthetic_fixture"] is not True
                or proof["client_delivery_allowed"] is not False
                or proof["report_finality"] != "automated_draft"):
            raise ValueError("unexpected synthetic worker proof")
        return proof["pdf_sha256"], proof["pdf_size_bytes"], proof["pdf_pages"]
    if group == "parity":
        proof = read_proof(folder / "receipt.json")
        if proof["schema"] != "nico.owned-parity-pdf-proof.v1":
            raise ValueError("unexpected parity proof")
        row = proof["fixtures"][Path(name).stem]
        return row["pdf_sha256"], row["length_bytes"], row["page_count"]
    proof = read_proof(folder / Path(name).with_suffix(".json"))
    if proof["checkout_sha"] != revision or proof["locale"] != Path(name).stem:
        raise ValueError("unexpected review proof")
    return proof["pdf_sha256"], proof["pdf_size_bytes"], proof["pages"]


def emit(group, revision):
    if not re.fullmatch(r"[a-f0-9]{40}", revision):
        raise ValueError
    folder, names = GROUPS[group]
    rows = []
    for name in names:
        p = Path(folder) / name
        if p.parent.is_symlink() or p.is_symlink() or not p.is_file() or not 0 < p.stat().st_size <= 100_000_000:
            raise ValueError
        data = p.read_bytes()
        pages = len(PdfReader(io.BytesIO(data), strict=True).pages)
        if not data.startswith(b"%PDF-") or not 0 < pages <= 5000:
            raise ValueError
        digest = hashlib.sha256(data).hexdigest()
        expected_hash, expected_size, expected_pages = expected_measurements(group, p.parent, name, revision)
        if (type(expected_size) is not int or type(expected_pages) is not int
                or (digest, len(data), pages) != (expected_hash, expected_size, expected_pages)):
            raise ValueError("retained PDF differs from the verified fixture")
        rows.append(dict(fixture=name, sha256=digest, pages=pages, bytes=len(data)))
    target = Path(os.environ["RUNNER_TEMP"]) / ("phase9-pr-receipt-" + group)
    target.mkdir(mode=0o700, exist_ok=False)
    with (target / "check.json").open("x") as f:
        json.dump(dict(schema="nico.synthetic-pr-pdf.v1", revision=revision, fixtures=rows), f, separators=(",", ":"))


if __name__ == "__main__":
    emit(sys.argv[1], os.environ["PHASE9_REVISION"])
