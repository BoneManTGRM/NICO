"""Two static readers of the pinned Git population. No application import from a case."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import platform
import sys
import unicodedata

from nico import declared_python_comparison_v2 as contract
from nico import declared_python_measurement_v1 as measure
from scripts import ordinary_first_party_conformance_v1 as preview

git = measure.git
SOURCE = measure.SOURCE
WITNESS = measure.scope._WITNESS
BASE = "f1731f9ca5629b5a068144d7508b38f77c141d8b"
TREE = "9b853a2423758a08b86a001f85f54a3da112d645"
POPULATION = "d001d108689486948a2462d3dd084eb91c4f135ef4caf192e2cd45d9fffff1f3"


def runtime():
    return dict(python=platform.python_version(), implementation=platform.python_implementation(),
                unicode=unicodedata.unidata_version)


def rules():
    _, rows = measure.scope._local_scan_scope()
    contract.require(measure.population(rows) == POPULATION
                     and tuple(r["rule"] for r in rows) == contract.RULES, "declared scope changed")
    return rows


def readers():
    """Content pins for the actual entry points, shared scope and import resolution."""
    common = (sys.modules[__name__], contract, measure, git, measure.scope, measure.scope.policy)
    primary = (preview, measure.direct, measure.direct.boundary,
               measure.direct.evaluator, measure.direct.projection)
    paths = {}
    pins = {}
    for label, modules in (("primary", primary), ("countercheck", (measure.lexical,))):
        for mod in (*common, *modules):
            paths[mod.__name__] = contract.digest(Path(mod.__file__).read_bytes())
        inputs = {mod.__name__: paths[mod.__name__] for mod in (*common, *modules)}
        pins[label] = git._digest([contract.POLICY, label, POPULATION, inputs])
    return dict(reader_sha256=pins, files=paths, runtime=runtime(), population_sha256=POPULATION)


@dataclass(frozen=True, repr=False)
class Source:
    data: bytes
    modules: frozenset[str]
    identity: dict


def read_source(store: Path, case, base):
    """Check commit, all Git trees, package members and witness before claiming absence."""
    commit, tree = case["commit_sha"], case["tree_sha"]
    inventory = git.read_inventory(store, commit, tree)
    if commit == BASE:
        contract.require(tree == TREE and base is None, "wrong original tree")
    else:
        raw = git._git(store, "cat-file", "commit", commit)
        git._verify("commit", commit, raw)
        parents = [line[7:] for line in raw.split(b"\n\n", 1)[0].splitlines() if line.startswith(b"parent ")]
        # Changing this file changes only the file entry and its parent tree.
        contract.require(parents == [BASE.encode()] and base is not None
                         and inventory.keys() == base.keys()
                         and inventory[SOURCE][0] == base[SOURCE][0]
                         and {p for p in base if inventory[p] != base[p]} == {"nico", SOURCE},
                         "controlled change outside source")
    modules = frozenset(path for path, item in inventory.items()
                        if path.endswith(".py") and git._group(path, *item) == "components")
    body, members = measure.members(store, inventory, rules(), modules, {"ambiguous": []})
    source = members[SOURCE]
    contract.require(case["witness_blob"] == members[WITNESS]["blob"]
                     and case["source_blob"] == source["blob"]
                     and case["source_sha256"] == source["sha256"], "source or witness changed")
    identity = {key: case[key] for key in ("commit_sha", "tree_sha", "source_blob",
                                           "source_sha256", "witness_blob", "origin")}
    identity.update(inventory_sha256=git.inventory_digest(inventory), members=members)
    return Source(body, modules, identity), inventory


def _canonical(rows):
    return contract.sites([dict(id=r["rule"], outcome=r["outcome"], direct_lines=r["lines"],
                                uncertain_lines=r["uncertain_lines"], dynamic_lines=r["dynamic_lines"])
                           for r in rows])


def evaluate(source: Source):
    """Each reader must finish on the same complete bytes. No inferred empty site list."""
    contract.require(contract.digest(source.data) == source.identity["source_sha256"], "stale reader input")
    primary = _canonical(measure._primary(source.data, rules(), source.modules, None))
    countercheck = _canonical(measure._secondary(source.data, rules()))
    return dict(source.identity, complete=True, primary=primary, countercheck=countercheck)
