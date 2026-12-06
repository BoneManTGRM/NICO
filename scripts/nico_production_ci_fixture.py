"""Pinned NICO source for the Spanish proof. Each fresh run requires its own commission."""

import argparse
from pathlib import Path


FIXTURE_TREE_SHA = "2b34a0dcd034e872c21142b4c742b63e80c08714"


def fixture_identity() -> tuple[str, str, str]:
    """Return the canonical URL, candidate commit and sole root of the fixture."""
    repository = "https://github.com/BoneManTGRM/NICO"
    revision = "faaa10b037eb58e4175561b96dadf0d929764df4"
    root = "0c9f332a86cf1ab7ac4e649c41f71d553f348c2c"
    return repository, revision, root


def pinned_snapshot_receipt(status: dict, run_id: str, commit: str) -> dict | None:
    """Read the completed native GitHub snapshot from the exact run's browser projection."""
    from nico.comprehensive_run_record import ACTIVE_STAGE_STATUSES
    from nico.repository_snapshot import repository_snapshot_id

    fixture_url, fixture_commit, _ = fixture_identity()
    assert run_id and commit == fixture_commit, "Unreviewed production fixture identity"
    assert status.get("run_id") == run_id, "Wrong visible run identity"
    if status.get("commit_sha"):
        assert status["commit_sha"] == fixture_commit, "Wrong visible fixture commit"
    record = status.get("record") or {}
    stage_id = "immutable_repository_snapshot"
    stage = (record.get("stage_results") or {}).get(stage_id)
    completed = stage_id in (record.get("completed_stages") or [])
    if stage is None or stage.get("status") in ACTIVE_STAGE_STATUSES:
        assert not completed and not status.get("terminal"), "Immutable source snapshot was never attached"
        return None

    assert completed and stage.get("status") == "complete", "Immutable source snapshot did not complete"
    assert stage.get("stage_id") == stage_id, "Incorrect snapshot stage"
    assert status.get("commit_sha") == stage.get("commit_sha") == fixture_commit, "Wrong snapshot stage commit"
    assert stage.get("run_id") == run_id, "Snapshot stage belongs to another run"
    repository = stage.get("repository")
    assert repository in (fixture_url, fixture_url.removeprefix("https://github.com/")), "Wrong snapshot repository"
    assert status.get("repository") == repository, "Snapshot stage and run repository differ"
    evidence = stage.get("evidence") or {}
    assert evidence.get("snapshot_id") == repository_snapshot_id(run_id, repository), "Wrong native GitHub snapshot ID"
    assert evidence.get("commit_sha") == fixture_commit, "Attached snapshot commit differs from the fixture"
    assert evidence.get("tree_sha") == FIXTURE_TREE_SHA, "Attached snapshot tree differs from the fixture"
    assert isinstance(evidence.get("captured_at"), str) and evidence["captured_at"], "Missing snapshot capture time"
    return {
        "run_id": stage["run_id"], "repository": repository,
        "snapshot_id": evidence["snapshot_id"], "commit_sha": evidence["commit_sha"],
        "tree_sha": evidence["tree_sha"], "captured_at": evidence["captured_at"],
    }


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
