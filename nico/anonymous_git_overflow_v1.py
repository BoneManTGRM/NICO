"""One bounded local batch shared by authorized coverage and Architecture."""
from io import BytesIO
import subprocess
import time

from nico.snapshot_execution_inputs import raw_input_record

_MAX_FILES = 640
_MAX_BYTES = 4 * 1024 * 1024
_FRAME = 128


def balance_text_selection(*, candidates, source_paths, selected, overflow, inventory, total_source_bytes):
    """Use existing text slots before the one local continuation.

    Prefer the largest eligible overflow test inputs. Only move YAML that the
    same-tree direct workflow reader already covers. Never displace a priority
    manifest, change the production population or spend another overflow batch.
    """
    from nico.exact_source_python_measurement_v1 import _role
    from nico.hosted_assessment import MAX_TEXT_FILES
    from nico.ordinary_workflow_receipt import MAX_WORKFLOW_BYTES, MAX_WORKFLOW_FILES, workflow_path

    direct = sorted(p for p in inventory if workflow_path(p))
    if len(direct) > MAX_WORKFLOW_FILES:
        return (), ()
    text = candidates[:MAX_TEXT_FILES]
    sources = set(source_paths)
    choices = set(candidates) - selected
    movable = [p for p in reversed(text) if p in direct and inventory[p]["size"] <= MAX_WORKFLOW_BYTES]
    free = MAX_TEXT_FILES - len(set(text) - sources)
    candidates_by_size = sorted(
        (p for p in overflow if p in choices and _role(p) == "ci_python"),
        key=lambda p: (-inventory[p]["size"], p),
    )
    pending = sum(inventory[p]["size"] + _FRAME for p in overflow)
    # Charge all local workflow reads to the original total, including their
    # frames. A smaller configured budget can only reduce the available set.
    total = (sum(inventory[p]["size"] for p in selected) + pending
             + sum(inventory[p].get("size", 0) + _FRAME for p in direct if p not in selected))
    if total > total_source_bytes:
        return (), ()
    promote, defer = [], []
    for path in candidates_by_size:
        if len(overflow) - len(promote) <= _MAX_FILES and pending <= _MAX_BYTES:
            break
        if len(promote) >= free:
            if len(defer) == len(movable):
                break
            defer.append(movable[len(defer)])
        promote.append(path)
        pending -= inventory[path]["size"] + _FRAME
    return tuple(promote), tuple(defer)


def _read_objects(requested, deadline, read_bounded_local_git):
    """Fail the batch on framing errors. Never resume at an uncertain offset."""
    if not requested:
        return {}
    raw = read_bounded_local_git(
        ("cat-file", "--batch"), limit=sum(size + _FRAME for size in requested.values()),
        deadline=deadline, data=b"".join(oid.encode("ascii") + b"\n" for oid in requested),
    )
    stream = BytesIO(raw)
    verified = {}
    for oid, size in requested.items():
        if time.monotonic() >= deadline:
            raise TimeoutError
        frame = stream.readline()
        if frame == oid.encode("ascii") + b" missing\n":
            continue
        if frame != f"{oid} blob {size}\n".encode("ascii"):
            raise ValueError("unexpected_blob_header")
        body = stream.read(size)
        if len(body) != size or stream.read(1) != b"\n":
            raise ValueError("truncated_blob")
        if raw_input_record(body)["blob_sha"] == oid:
            verified[oid] = body
    if stream.read(1):
        raise ValueError("unexpected_blob_trailer")
    return verified


def offer_existing_git_overflow(
    *, capture, client, paths, blob_ids, sizes, primary_bytes, total_source_bytes,
    read_bounded_local_git, architecture_paths=(), primary_objects=None,
    observe_architecture=None, acquisition_deadline=None,
):
    """Preserve coverage's admission order and role ceilings. Architecture may
    use those frames and the *remaining* capacity, never a second batch.
    """
    spare = min(_MAX_BYTES, max(0, total_source_bytes - primary_bytes))
    def outcome(status, eligible=0, offered=0):
        return {"status": status, "planned_coverage_frames": eligible,
                "offered_coverage_frames": offered}

    planned, reserved = {}, {}
    deadline = acquisition_deadline
    for path in paths:
        if len(planned) >= _MAX_FILES:
            break
        oid, size = blob_ids[path], sizes[path]
        grant = capture.local_overflow_candidate(client=client, path=path, oid=oid, size=size)
        if grant is None:
            continue
        role, remaining_role, current_deadline = grant
        if time.monotonic() >= current_deadline:
            return outcome("deadline")
        if size + _FRAME > spare or reserved.get(role, 0) + size > remaining_role:
            continue
        reserved[role] = reserved.get(role, 0) + size
        spare -= size + _FRAME
        planned[path] = oid
        deadline = current_deadline if deadline is None else min(deadline, current_deadline)

    coverage = set(planned)
    architecture = set()
    if observe_architecture is not None:
        # Even if no Python cohort was eligible, require the same live lease,
        # client and admitted tree. The caller checks full inventory membership.
        authorized_until = capture.local_overflow_deadline(client=client)
        if authorized_until is not None:
            deadline = authorized_until if deadline is None else min(deadline, authorized_until)
            for path in architecture_paths:
                if time.monotonic() >= deadline:
                    return outcome("deadline", len(coverage))
                if path not in planned:
                    cost = sizes[path] + _FRAME
                    if len(planned) >= _MAX_FILES or cost > spare:
                        continue
                    spare -= cost
                    planned[path] = blob_ids[path]
                architecture.add(path)
    if not planned or deadline is None:
        return outcome("no_candidates")
    if time.monotonic() >= deadline:
        return outcome("deadline", len(coverage))

    # Multiple paths can have identical content. Count each against the file
    # and analysis budgets but request each absent object at most once.
    available = primary_objects or {}
    requested = {oid: sizes[path] for path, oid in planned.items() if oid not in available}
    read_failed = False
    try:
        verified = _read_objects(requested, deadline, read_bounded_local_git)
    except (OSError, TimeoutError, ValueError, subprocess.SubprocessError):
        verified = {}
        read_failed = True
    if time.monotonic() >= deadline:
        return outcome("read_failed" if read_failed else "deadline", len(coverage))
    supplemental = {}
    offered = 0
    for path, oid in planned.items():
        body = verified.get(oid, available.get(oid))
        if body is None or len(body) != sizes[path]:
            continue
        if path in coverage:
            capture.offer(client=client, path=path, data=body)
            offered += 1
        if path in architecture:
            supplemental[path] = body
    if architecture and time.monotonic() < deadline:
        observe_architecture(supplemental, architecture - supplemental.keys())
    if read_failed:
        return outcome("read_failed", len(coverage), offered)
    if not coverage:
        return outcome("no_candidates")
    if offered != len(coverage):
        return outcome("unavailable_frames", len(coverage), offered)
    return outcome("offered", len(coverage), offered)
