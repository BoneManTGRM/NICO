"""Dormant isolated retained-review renderer; no routes, assessments or schema setup."""
from __future__ import annotations

import base64
from dataclasses import asdict
from contextlib import contextmanager, nullcontext
from threading import Event, Thread
import hashlib
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from nico.review_pdf_preparation_deadline_v1 import DeadlineGuard
from nico.review_pdf_artifact_policy_v1 import artifact_mode, validate_headers, LOCALIZED, SOURCE

from nico.comprehensive_final_report_process_worker_v1 import (
    _atomic_json, terminate_process, _PROCESS_GROUP_ATTR,
)


_CONNECTION_ATTEMPTS = 0


def validate_result(result, identity, *, parse_pdf=True):
    from pypdf import PdfReader
    if not isinstance(result, dict) or set(result) != {'pdf_base64', 'headers', 'identity', 'validated_page_count'}:
        raise ValueError('review_pdf_invalid_result')
    if result['identity'] != asdict(identity):
        raise ValueError('review_pdf_worker_identity_invalid')
    headers = result['headers']
    expected = {
        'x-nico-run-id': identity.run_id,
        'x-nico-commit-sha': identity.commit_sha,
        'x-nico-report-language': identity.language,
        'x-nico-canonical-truth-sha256': identity.canonical_truth_sha256,
        'x-nico-assessment-rerun': 'false',
        'x-nico-approval-status': 'pending_human_approval',
        'x-nico-client-delivery-allowed': 'false',
        'x-nico-delivery-status': 'blocked_pending_human_approval',
    }
    if (not isinstance(headers, dict) or any(headers.get(k) != v for k, v in expected.items())
            or headers.get('x-nico-accepted-pdf-sha256')):
        raise ValueError('review_pdf_result_binding_invalid')
    validate_headers(headers, identity.artifact_mode)
    encoded = result['pdf_base64']
    if not isinstance(encoded, str) or len(encoded) > 64 * 1024 * 1024:
        raise ValueError('review_pdf_result_size_invalid')
    pdf = base64.b64decode(encoded, validate=True)
    digest = hashlib.sha256(pdf).hexdigest()
    if (not pdf.startswith(b'%PDF') or headers.get('x-nico-pdf-sha256') != digest
            or headers.get('x-nico-artifact-sha256') != digest):
        raise ValueError('review_pdf_checksum_invalid')
    if identity.artifact_mode == SOURCE and digest != identity.source_artifact_sha256:
        raise ValueError('review_pdf_frozen_source_checksum_invalid')
    if type(result['validated_page_count']) is not int or result['validated_page_count'] < 1:
        raise ValueError('review_pdf_validation_missing')
    if not parse_pdf:
        return pdf, digest
    reader = PdfReader(io.BytesIO(pdf), strict=True)
    if reader.is_encrypted or len(reader.pages) != result['validated_page_count']:
        raise ValueError('review_pdf_pages_invalid')
    # Force parsing/extraction of every page; no abbreviated PDF is assembled here.
    for page in reader.pages:
        page.extract_text()
    return pdf, digest


_MAX_COVERAGE_FRAME = 4096


def _check_worker_coverage(status, identity, projection):
    from nico.generated_coverage_export_binding_v1 import GeneratedCoverageExport, _KEY
    from nico.source_table_export_binding import _encoded

    canonical = status["reports"]["json"]
    if projection is None:
        if identity.artifact_mode == LOCALIZED and _KEY in canonical:
            raise ValueError("review_pdf_private_coverage_handoff_required")
        return
    if type(projection) is not GeneratedCoverageExport:
        raise ValueError("review_pdf_private_coverage_handoff_invalid")
    payload = projection.payload()
    scope = payload["binding"]
    if (identity.artifact_mode != LOCALIZED
            or any(scope.get(key) != getattr(identity, key)
                   for key in ("run_id", "repository", "commit_sha", "customer_id", "project_id"))
            or status["reports"].get("canonical_truth_sha256") != identity.canonical_truth_sha256
            or status["reports"].get("pdf_sha256") != identity.source_artifact_sha256
            or _encoded(canonical.get(_KEY)) != _encoded(payload)):
        raise ValueError("review_pdf_private_coverage_handoff_mismatch")


@contextmanager
def _coverage_child_arguments(status, identity, projection):
    """Hand an already restored, exact projection only to our own child.

    The inherited pipe, not a self-hash or JSON in the spool, is the authority
    channel. No capability is persisted or inherited by another process.
    """
    _check_worker_coverage(status, identity, projection)
    if projection is None:
        yield [], {}
        return
    if os.name != "posix":
        raise ValueError("review_pdf_private_coverage_channel_unavailable")
    from nico.source_table_export_binding import _encoded

    frame = _encoded({"job_id": identity.job_id, "projection": projection.payload()})
    reader, writer = os.pipe()
    try:
        try:
            if len(frame) > min(_MAX_COVERAGE_FRAME, os.fpathconf(writer, "PC_PIPE_BUF")):
                raise ValueError("review_pdf_private_coverage_frame_too_large")
            if os.write(writer, frame) != len(frame):
                raise ValueError("review_pdf_private_coverage_frame_short_write")
        finally:
            os.close(writer)
        yield [str(reader)], {"pass_fds": (reader,)}
    finally:
        os.close(reader)


def _read_worker_projection(fd, status, identity):
    """Decode only the anonymous descriptor explicitly inherited from parent."""
    import stat
    from nico.generated_coverage_export_binding_v1 import GeneratedCoverageExport, _BINDING, _KEY
    from nico.source_table_export_binding import _encoded

    if fd < 3 or not stat.S_ISFIFO(os.fstat(fd).st_mode):
        raise ValueError("review_pdf_private_coverage_channel_invalid")
    with os.fdopen(fd, "rb") as channel:
        data = channel.read(_MAX_COVERAGE_FRAME + 1)
    if not 0 < len(data) <= _MAX_COVERAGE_FRAME:
        raise ValueError("review_pdf_private_coverage_frame_size_invalid")
    frame = json.loads(data)
    if type(frame) is not dict or set(frame) != {"job_id", "projection"} or frame["job_id"] != identity.job_id:
        raise ValueError("review_pdf_private_coverage_frame_mismatch")
    payload = frame["projection"]
    if (type(payload) is not dict or payload.get("schema") != _KEY
            or type(payload.get("binding")) is not dict or set(payload["binding"]) != set(_BINDING)
            or type(payload.get("rows")) is not list or len(payload["rows"]) != 7
            or any(type(row) is not list or len(row) != 2 or type(row[0]) is not str
                   or type(row[1]) not in (str, int, float) for row in payload["rows"])):
        raise ValueError("review_pdf_private_coverage_payload_invalid")
    projection = GeneratedCoverageExport(
        tuple(payload["binding"][name] for name in _BINDING),
        tuple(tuple(row) for row in payload["rows"]),
    )
    if _encoded(projection.payload()) != _encoded(payload):
        raise ValueError("review_pdf_private_coverage_payload_changed")
    _check_worker_coverage(status, identity, projection)
    return projection


def child_build(context, *, verifying=None, _coverage_fd=None):
    import sqlite3
    import psycopg
    import socket
    def forbidden_connection(*args, **kwargs):
        global _CONNECTION_ATTEMPTS
        _CONNECTION_ATTEMPTS += 1
        raise RuntimeError('review_pdf_child_connection_forbidden')
    sqlite3.connect = psycopg.connect = socket.create_connection = forbidden_connection
    # This full entrypoint supplies the existing production locale wrapper chain.
    # Parent strips database configuration before this fresh interpreter starts.
    from nico.api import specialist_ship_ready_bootstrap  # noqa: F401
    from nico.comprehensive_same_run_locale_report_v1 import build_same_run_locale_pdf_response
    mode = artifact_mode(context['status'], context['language'])
    if mode != context['identity']['artifact_mode']:
        raise ValueError('review_pdf_worker_artifact_mode_changed')
    from nico.review_pdf_preparation_jobs_v1 import PreparationIdentity
    identity = PreparationIdentity(**context['identity'])
    if identity.language != context['language']:
        raise ValueError("review_pdf_private_coverage_locale_mismatch")
    projection = (None if _coverage_fd is None
                  else _read_worker_projection(_coverage_fd, context['status'], identity))
    _check_worker_coverage(context['status'], identity, projection)
    if projection is None:
        scope = nullcontext()
    else:
        from nico.generated_coverage_render_scope_v1 import generated_coverage_authority
        scope = generated_coverage_authority(projection)
    with scope as authority:
        response = build_same_run_locale_pdf_response(context['status'], context['language'])
        if projection is not None:
            original = authority.finalized_source_ranges.get(identity.language)
            if original is None:
                raise ValueError("review_pdf_private_coverage_renderer_not_bound")
            # Reuse exact already-verified bytes; recheck only a changed wrapper output.
            if hashlib.sha256(response.body).hexdigest() != original.artifact_sha256:
                from nico.generated_coverage_pdf_boundary_v1 import CoveragePageRequest, _validated_range
                from nico.generated_coverage_render_scope_v1 import _exact_profile

                canonical = context['status']["reports"]["json"]
                profile = _exact_profile(canonical, projection.payload()).profile
                checked = _validated_range(
                    response.body, CoveragePageRequest(projection, profile, identity.language),
                )
                if checked.projection_sha256 != original.projection_sha256:
                    raise ValueError("review_pdf_private_coverage_artifact_changed")
    response.headers['x-nico-review-pdf-artifact-mode'] = mode
    if mode == SOURCE and 'x-nico-localized-artifact-approval-invalidated' not in response.headers:
        response.headers['x-nico-localized-artifact-approval-invalidated'] = 'false'
    if verifying is not None:
        verifying()
    from pypdf import PdfReader
    pages = len(PdfReader(io.BytesIO(response.body), strict=True).pages)
    result = {'pdf_base64': base64.b64encode(response.body).decode('ascii'),
              'headers': dict(response.headers), 'identity': context['identity'],
              'validated_page_count': pages}
    validate_result(result, identity)
    if _CONNECTION_ATTEMPTS:
        raise RuntimeError('review_pdf_child_connection_attempted')
    return result


@contextmanager
def _owned_directory(guard, state):
    directory = tempfile.TemporaryDirectory(prefix='nico-review-pdf-')
    state['temporary_files_cleanup_confirmed'] = False
    try:
        yield directory.name
    finally:
        def cleanup():
            # A bounded-call timeout is not physical file-operation completion.
            while not guard.idle() or not state.get('physical_worker_exit_confirmed', True):
                Event().wait(.02)
            directory.cleanup()
            state['temporary_files_cleanup_confirmed'] = True
        if guard.idle() and state.get('physical_worker_exit_confirmed', True):
            cleanup()
        else:
            Thread(target=cleanup, daemon=True, name='nico-review-private-file-cleanup').start()


def run_worker(status, identity, *, stop, heartbeat, state, max_seconds, verified_coverage=None):
    if not 0 < max_seconds <= 900:
        raise ValueError('review_pdf_worker_budget_invalid')
    env = {k: v for k, v in os.environ.items() if not (
        k.startswith('PG') or k in {'DATABASE_URL', 'DATABASE_PRIVATE_URL', 'POSTGRES_URL',
            'POSTGRES_PRIVATE_URL', 'RAILWAY_DATABASE_URL', 'RAILWAY_POSTGRES_URL'})}
    env.update(NICO_DISABLE_POSTGRES='true', NICO_ENABLE_SQLITE_DURABLE_STORAGE='false',
               NICO_REQUIRE_DURABLE_ASSESSMENT_STORAGE='false')
    process = None
    started = time.monotonic()
    guard = DeadlineGuard(max_seconds, stop, clock=time.monotonic)
    state.setdefault("pending_guards", []).append(guard)
    with _owned_directory(guard, state) as directory:
        root = Path(directory)
        try:
            guard.call(_atomic_json, root / 'input.json', {'status': status, 'language': identity.language, 'identity': asdict(identity)})
            guard.check()
            if stop.is_set():
                raise RuntimeError('review_pdf_cancelled')
            state['physical_worker_exit_confirmed'] = False
            with _coverage_child_arguments(status, identity, verified_coverage) as (extra, pass_fd):
                process = subprocess.Popen([sys.executable, '-m', __name__, str(root), *extra],
                    stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                    env=env, close_fds=True, start_new_session=os.name == 'posix', **pass_fd)
            if os.name == 'posix':
                setattr(process, _PROCESS_GROUP_ATTR, process.pid)
            last_heartbeat = 0.
            while process.poll() is None:
                now = time.monotonic()
                if stop.is_set() or now - started >= max_seconds:
                    raise RuntimeError('review_pdf_cancelled_or_expired')
                if now - last_heartbeat >= 5:
                    phase_path = root / 'phase.json'
                    if (phase_path.exists() and phase_path.stat().st_size < 200
                            and json.loads(phase_path.read_text()) == {'phase': 'verifying'}):
                        guard.call(heartbeat, phase='verifying', timeout=5)
                    else:
                        guard.call(heartbeat, timeout=5)
                    last_heartbeat = now
                stop.wait(.1)
            if stop.is_set() or time.monotonic() - started >= max_seconds:
                raise RuntimeError('review_pdf_cancelled_or_expired')
            if process.returncode != 0:
                raise RuntimeError('review_pdf_builder_failed')
            output = root / 'output.json'
            if output.stat().st_size > 65 * 1024 * 1024:
                raise ValueError('review_pdf_result_size_invalid')
            return guard.call(lambda: json.loads(output.read_text()))
        finally:
            guard.stop.set()
            state['physical_worker_exit_confirmed'] = False
            state['physical_worker_exit_confirmed'] = process is None or terminate_process(process)
            if not state['physical_worker_exit_confirmed']:
                raise RuntimeError('review_pdf_worker_termination_unconfirmed')


if __name__ == '__main__':
    if len(sys.argv) not in (2, 3):
        raise SystemExit("invalid private review worker arguments")
    root = Path(sys.argv[1])
    inherited_coverage_fd = int(sys.argv[2]) if len(sys.argv) == 3 else None
    _atomic_json(root / 'output.json', child_build(json.loads((root / 'input.json').read_text()),
        verifying=lambda: _atomic_json(root / 'phase.json', {'phase': 'verifying'}),
        _coverage_fd=inherited_coverage_fd))
