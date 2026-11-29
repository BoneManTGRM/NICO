"""Immutable, owner-controlled GitHub source for NICO's production report proofs."""

import argparse
from pathlib import Path


def fixture_identity() -> tuple[str, str, str]:
    """Return the canonical URL, tested commit and sole root of the fixture."""
    repository = "https://github.com/BoneManTGRM/tgrm-sim-demo"
    revision = "397116eee5d9d837c1963cbd01297ccec5698c02"
    root = "45844ea26825512419e3133745bb7011ec44352c"
    return repository, revision, root


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--github-env", type=Path, required=True)
    args = parser.parse_args()
    repository, commit, _ = fixture_identity()
    with args.github_env.open("a", encoding="utf-8") as environment:
        environment.write(f"NICO_PRODUCTION_SMOKE_REPOSITORY={repository}\n")
        environment.write(f"NICO_PRODUCTION_FIXTURE_SHA={commit}\n")


if __name__ == "__main__":
    main()
