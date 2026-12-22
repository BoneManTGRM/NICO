"""Attempt-local renderer timings only. Never a lease, completion or exit proof."""
from contextlib import contextmanager
from contextvars import ContextVar
import json
from time import monotonic_ns

_CLOCK = ContextVar("isolated_render_clock", default=None)
_NAMES = frozenset(("startup", "provider", "artifact_render", "localization", "pdf", "finalization", "handoff"))


def _mark(clock, name):
    path, totals, previous, last = clock
    now = monotonic_ns()
    totals[previous] += now - last
    clock[2:] = name, now
    # A killed child cannot flush a finally block. Replace only a whole snapshot.
    try:
        temporary = path.with_suffix(".tmp")
        temporary.write_text(json.dumps([totals, name, now]), encoding="ascii")
        temporary.replace(path)
    except OSError:
        pass  # Timing must never interrupt rendering or cleanup.


@contextmanager
def observe(path):
    clock = [path, dict.fromkeys(_NAMES, 0), "startup", monotonic_ns()]
    token = _CLOCK.set(clock)
    try:
        _mark(clock, "startup")
        yield
    finally:
        _CLOCK.reset(token)


@contextmanager
def phase(name, *, resume=True):
    clock = _CLOCK.get()
    if clock is None or name not in _NAMES:
        yield
        return
    previous = clock[2]
    _mark(clock, name)
    try:
        yield
    finally:
        if resume:
            _mark(clock, previous)


def snapshot(path):
    """Closed intervals only. Never assign time after the last mark to a dead child."""
    try:
        with path.open("rb") as stream:
            totals, name, last = json.loads(stream.read(1024))
        if (name not in _NAMES or type(totals) is not dict or totals.keys() != _NAMES
                or type(last) is not int or not 0 < last <= monotonic_ns()
                or any(type(v) is not int or not 0 <= v <= last for v in totals.values())
                or sum(totals.values()) > last):
            return {}
        return {"last_phase": name, "closed_ms": {k: v // 1_000_000 for k, v in totals.items()},
                "last_mark_ms": sum(totals.values()) // 1_000_000}
    except (OSError, ValueError, TypeError, RecursionError):
        return {}


def retained_clock(value):
    """Allow only known phase names and bounded timing counters on rewind."""
    if type(value) is not dict or type(value.get("last_phase")) is not str or value["last_phase"] not in _NAMES:
        return {}
    totals = value.get("closed_ms")
    if type(totals) is not dict or totals.keys() != _NAMES:
        return {}
    last = value.get("last_mark_ms")
    if any(type(v) is not int or not 0 <= v < 2**63 for v in (*totals.values(), last)):
        return {}
    if not 0 <= last - sum(totals.values()) < len(_NAMES):
        return {}
    return {"last_phase": value["last_phase"], "closed_ms": dict(totals), "last_mark_ms": last}
