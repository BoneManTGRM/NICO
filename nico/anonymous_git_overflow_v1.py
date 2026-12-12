"""Use spare source budget only in the same authorized local Git store."""
from io import BytesIO
import subprocess
import time

from nico.snapshot_execution_inputs import raw_input_record

# The byte budget and the active capture deadline still bound this batch.
_MAX_FILES = 640
_MAX_BYTES = 4 * 1024 * 1024
_FRAME = 128


def offer_existing_git_overflow(
    *, capture, client, paths, blob_ids, sizes, primary_bytes, total_source_bytes,
    read_bounded_local_git,
):
    """After the original batch, admit only uncaptured exact Python cohort bytes.
    The supplied bounded local reader must disable lazy fetch and replacements.
    No original profile changes and no body escapes the active stage capture.
    """
    spare = min(_MAX_BYTES, max(0, total_source_bytes - primary_bytes))
    planned, reserved = [], {}
    deadline = None
    for path in paths:
        if len(planned) >= _MAX_FILES:
            break
        oid, size = blob_ids[path], sizes[path]
        grant = capture.local_overflow_candidate(client=client, path=path, oid=oid, size=size)
        if grant is None:
            continue
        role, remaining_role, current_deadline = grant
        if time.monotonic() >= current_deadline:
            return
        if size + _FRAME > spare or reserved.get(role, 0) + size > remaining_role:
            continue
        reserved[role] = reserved.get(role, 0) + size
        spare -= size + _FRAME
        planned.append((path, oid, size))
        deadline = current_deadline if deadline is None else min(deadline, current_deadline)
    if not planned or deadline is None or time.monotonic() >= deadline:
        return
    try:
        raw = read_bounded_local_git(
            ("cat-file", "--batch"), limit=sum(size + _FRAME for _, _, size in planned),
            deadline=deadline, data=b"".join(oid.encode("ascii") + b"\n" for _, oid, _ in planned),
        )
    except (OSError, TimeoutError, ValueError, subprocess.SubprocessError):
        return
    stream = BytesIO(raw)
    verified = []
    for path, oid, size in planned:
        if time.monotonic() >= deadline:
            return
        oid_bytes = oid.encode("ascii")
        frame = stream.readline()
        if frame == oid_bytes + b" missing\n":
            continue
        if frame != oid_bytes + b" blob " + str(size).encode("ascii") + b"\n":
            return
        body = stream.read(size)
        if len(body) != size or stream.read(1) != b"\n":
            return
        if raw_input_record(body)["blob_sha"] == oid:
            verified.append((path, body))
    if stream.read(1) or time.monotonic() >= deadline:
        return
    for path, body in verified:
        capture.offer(client=client, path=path, data=body)
