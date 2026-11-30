"""Shared size-balanced assignment for CI test execution and tool preparation."""
from pathlib import Path


def assign_shards(files, total):
    if total < 1:
        raise ValueError("Expected at least one test shard")
    buckets = [[] for _ in range(total)]
    loads = [0 for _ in range(total)]
    for path in sorted(files, key=lambda path: (-path.stat().st_size, str(path))):
        index = min(range(total), key=lambda i: (loads[i], i))
        buckets[index].append(path)
        loads[index] += path.stat().st_size
    return buckets, loads


def needs_semgrep(paths):
    required = {
        Path("tests/test_staged_semgrep_rules.py"),
        Path("tests/test_staged_semgrep_workflow.py"),
    }
    return not required.isdisjoint(paths)
