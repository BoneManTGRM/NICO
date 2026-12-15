"""Process-local declared Python v1 data. No production approval or release."""
from dataclasses import asdict
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from secrets import token_hex
import subprocess
from tempfile import TemporaryDirectory

from tests.test_source_architecture_profile_evidence import git_tree_fixture

from nico import declared_python_measurement_v1 as measure
from nico import declared_python_policy_v1 as policy
from nico.exact_source_python_measurement_v1 import RunBinding

git = measure.git
scope = measure.scope
HARNESS = "scripts/tests/import_acceptance.py"
_TEST_OWNER = "github:999999999999999999"
_CONFIG = "import nico.local_runtime_config\n"
_GOVERNANCE = "import nico.local_governance_service\n"
_STORE = "import nico.local_store\n"
_REQUIRED = _CONFIG + _GOVERNANCE + _STORE
_CI = """name: CI
on: [push, pull_request]
jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: actions/setup-python@v5
        with:
          python-version: '3.12'
      - run: python -m compileall -q nico
      - run: python -m unittest discover -s tests
"""


def _snapshot(directory, files):
    # Give each call its own parent so we retain the helper's object store.
    directory.mkdir()
    tree = git_tree_fixture(directory, files)
    checkout, = directory.iterdir()
    author = {"NAME": "Offline fixture", "EMAIL": "offline@example.invalid",
              "DATE": "2001-01-01T00:00:00Z"}
    env = {**git._ENV, **{f"GIT_{role}_{k}": v for role in ("AUTHOR", "COMMITTER")
                          for k, v in author.items()}}
    commit = subprocess.check_output(
        git._command(checkout, "commit-tree", tree[0], "-m", "Offline test snapshot"),
        env=env, stdin=subprocess.DEVNULL,
    ).decode("ascii").strip()
    inventory = git.read_inventory(checkout, commit, tree[0])
    measure.require(inventory[scope._WITNESS] == ("100644", scope._WITNESS_BLOB))
    return checkout, commit, tree, inventory


def _qualification(directory, files, rules):
    # Fresh synthetic sources only. Freeze all expectations before either reader
    # sees any case, including the one-use fifth vector generated for this test.
    vectors = {
        "conforming": (_REQUIRED, ["pass"] * 4),
        "forbidden": ("import nico.cli\n" + _REQUIRED, ["violation", "pass", "pass", "pass"]),
        "missing_required": (_CONFIG + _STORE, ["pass", "pass", "violation", "pass"]),
        "uncertain": ("from nico import cli\n" + _REQUIRED, ["unresolved", "pass", "pass", "pass"]),
        "holdout": (f"# {token_hex(16)}\n" + _STORE + _CONFIG + _GOVERNANCE, ["pass"] * 4),
    }
    cases, stores = {}, {}
    for role, (source, expected) in vectors.items():
        store, commit, tree, inventory = _snapshot(directory / role, {**files, measure.SOURCE: source})
        stores[role] = store
        cases[role] = dict(commit_sha=commit, tree_sha=tree[0], source_blob=inventory[measure.SOURCE][1],
                           source_sha256=sha256(source.encode()).hexdigest(), expected=expected,
                           witness_blob=inventory[scope._WITNESS][1], untouched=role == "holdout")
    freeze = git._encode(dict(version=policy.VERSION, repository=git._NICO, cases=cases,
                              population_sha256=measure.population(rules), evaluator_sha256=policy.evaluator_digest(),
                              frozen_at=datetime.now(UTC).isoformat()))
    pin = sha256(freeze).hexdigest()
    results = {}
    for role, case in cases.items():
        store = stores[role]
        inventory = git.read_inventory(store, case["commit_sha"], case["tree_sha"])
        members = {p for p, (mode, _) in inventory.items() if mode != "040000"}
        bodies = dict(git.read_members(store, inventory, members))
        raw = bodies[measure.SOURCE]
        measure.require(sha256(raw).hexdigest() == case["source_sha256"])
        modules = {p for p in bodies if p.endswith(".py")}
        primary = list(measure._primary(raw, rules, modules, None))
        counter = measure._secondary(raw, rules)
        measure.require(primary == counter and [r["outcome"] for r in primary] == case["expected"])
        results[role] = dict(primary=[r["outcome"] for r in primary],
                             countercheck=[r["outcome"] for r in counter],
                             primary_sites_sha256=git._digest(primary), countercheck_sites_sha256=git._digest(counter),
                             complete=set(bodies) == members,
                             evidence_sha256=git._digest([pin, case, git.inventory_digest(inventory), primary, counter]))
    validation = git._encode(dict(freeze_sha256=pin, cases=results, evaluated_at=datetime.now(UTC).isoformat()))
    return policy.Qualification(freeze, pin, validation, sha256(validation).hexdigest())


def declared_inputs(monkeypatch, tmp_path, identity, *, requester_schema=None):
    """Only the opt-in PostgreSQL proof may bind a disposable report store."""
    report_store = None
    if requester_schema is not None:
        from scripts.postgres_self_serve_candidate_proof import fixture_report_store
        report_store = fixture_report_store(requester_schema)

    assert policy._ADOPTED is None and policy._QUALIFIED is None
    components, rules = scope._local_scan_scope()
    witness = Path(__file__).resolve().parents[1] / scope._WITNESS
    files = {scope._WITNESS: witness.read_bytes().decode(), "nico/__init__.py": "",
             ".github/workflows/ci.yml": _CI,
             HARNESS: "assert len([1]) == 1\nassert len([]) == 0\n",
             **{rule["target"]: f'def {Path(rule["target"]).stem}():\n    return True\n' for rule in rules}}
    with TemporaryDirectory(dir=tmp_path) as directory:
        support = _qualification(Path(directory), files, rules)
    qualification = policy._qualified(support)
    files[measure.SOURCE] = _REQUIRED + "\ndef scan():\n    return nico.local_store.local_store()\n"
    store, commit, tree, inventory = _snapshot(tmp_path / "declared-run", files)
    context = {k: identity[k] for k in ("run_id", "evidence_ledger_id", "customer_id", "project_id")}
    context.update(repository=git._NICO, commit_sha=commit)
    run = RunBinding(**context, snapshot_tree_sha=tree[0])
    now = datetime.now(UTC)
    expires = now + timedelta(hours=1)
    header = dict(version=scope.policy.VERSION, profile=scope.policy.PROFILE, authority=_TEST_OWNER,
                  policy_id=scope._POLICY_ID, policy_version="v1", repository=run.repository,
                  commit_sha=commit, tree_sha=tree[0], components=components, complete=True,
                  valid_from=now.isoformat(), valid_until=expires.isoformat(), rule_count=len(rules))
    declaration = b"\n".join(git._encode(row) for row in (header, *rules))
    pins = dict(declaration_sha256=sha256(declaration).hexdigest(), inventory_sha256=git.inventory_digest(inventory),
                source_sha256=sha256(files[measure.SOURCE].encode()).hexdigest(), qualification_sha256=qualification)
    scope_fields = ["offline-test-only", asdict(run), _TEST_OWNER, expires.isoformat(), pins]
    if report_store is not None:
        scope_fields.append(["nico_1917_proof", requester_schema])
    decision = git._digest(scope_fields)
    selected = policy.Adoption(run=run, git_store=store, report_store=report_store, owner=_TEST_OWNER,
                               declaration=declaration, decision_sha256=decision, expires_at=expires, **pins)
    monkeypatch.setattr(policy, "_QUALIFIED", support)
    monkeypatch.setattr(policy, "_ADOPTED", selected)
    policy._current(selected)
    return context, files, tree
