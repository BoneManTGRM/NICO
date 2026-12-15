"""Verify the same committed start for recovery, new delivery and final proof."""
from dataclasses import asdict
from datetime import UTC, datetime

from nico import declared_python_comparison_v2 as c
from nico import declared_python_policy_v2 as policy
from nico import declared_python_qualification_v2 as qualification
from nico import declared_python_release_v2 as release
from nico.controlled_intake_v2 import Approval, _FIELD, start_scope


def require_delivery_start(hold, store):
    """Use the release's intake reader. The report writer needs no new privileges."""
    selected = policy._ADOPTED
    c.require(type(selected) is policy.Adoption and selected.report_store is store
              and policy._hold(selected) == hold, "wrong release or reservation")
    policy.current(selected)
    approval = Approval(hold, selected.decision_sha256, selected.deployed_commit_sha,
                        selected.deployed_tree_sha, selected.expires_at)
    row = selected.intake_store.load_public_intake(hold.run_id)
    c.require(row and type(row.get("payload")) is dict, "missing accepted intake")
    require_committed_start(selected, approval, row["payload"].get("_v2_start"))
    return selected.decision_sha256


def require_committed_start(selected, approval, start):
    """Check historical receipts without renewing a grant or locking review rows."""
    try:
        hold = approval.hold
        store = selected.intake_store
        scope = start_scope(approval)
        root = c.digest(c.encode([release.START, hold.run_id]))
        expiry = datetime.fromisoformat(start["expires_at"])
        archive = qualification._RETAINED
        c.require(selected is policy._ADOPTED and store._dialect == "postgres"
                  and type(archive) is qualification.Retained and archive.plan_sha256 == release.PLAN
                  and type(start) is dict and start.keys() == {
                      "scope", "grant_id", "expires_at", "qualification_receipt"}
                  and expiry.tzinfo is UTC and expiry.isoformat() == start["expires_at"]
                  and start["scope"] == scope and c.identifier(start["grant_id"])
                  and c.identifier(hold.pins.qualification_sha256), "invalid start")
        # policy.current authenticated the archive. Bind the final link to
        # the exact qualification in this approval, without opening it again.
        chain = release._chain(3, archive.events)
        chain.append(c.digest(c.encode([release.ROOT, chain[-1], release.STEPS[-1],
                                        hold.pins.qualification_sha256])))
        c.require(start["qualification_receipt"] == chain[-1], "wrong qualification")
        accepted = {**asdict(approval), "expires_at": approval.expires_at.isoformat()}
        # Rejoin both the adopted hold and its start in the same snapshot. Decisions
        # persist after session and live grant pruning. Only the original
        # recording time must precede expiry.
        with store._connection() as conn:
            cur = conn.cursor()
            cur.execute("""SELECT h.root,h.head,h.position_index,d.previous,d.receipt,d.phase,d.claim,
                                  d.recorded_at < d.expires_at AND d.recorded_at <= s.recorded_at
                           FROM nico_review_heads h JOIN nico_review_decisions d USING (root)
                           JOIN nico_review_decisions s ON s.root=%s AND s.receipt=%s
                           JOIN nico_comprehensive_intake_reservations i ON i.run_id=%s
                           WHERE h.root IN (%s,%s) AND s.grant_id=%s AND s.expires_at=%s
                             AND s.recorded_at < %s AND s.recorded_at <= clock_timestamp()
                             AND i.status='accepted' AND i.attempt_count=1
                             AND i.request_sha256=%s AND i.accepted_commit_sha=%s
                             AND (i.payload -> %s::text) = %s::jsonb
                             AND i.payload->'_v2_start'=%s::jsonb
                           LIMIT 7""",
                        (root, scope, hold.run_id, release.ROOT, root, start["grant_id"], expiry,
                         approval.expires_at, hold.request_sha256, hold.commit_sha,
                         _FIELD, c.encode(accepted).decode("ascii"), c.encode(start).decode("ascii")))
            rows = cur.fetchall()
        expected = {(root, scope, 1, root, scope, release.START, True, True)}
        previous = release.ROOT
        for phase, receipt in zip(release.STEPS, chain, strict=True):
            expected.add((release.ROOT, chain[-1], len(chain), previous, receipt, phase, False, True))
            previous = receipt
        c.require(len(rows) == len(expected) and set(rows) == expected
                  and archive is qualification._RETAINED and selected is policy._ADOPTED
                  and datetime.now(UTC) < approval.expires_at, "wrong committed decisions")
    except Exception:
        raise ValueError("committed start receipt unavailable") from None
