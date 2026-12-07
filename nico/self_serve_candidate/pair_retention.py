"""Private maintenance of one commissioned requester PDF pair."""
from datetime import UTC, datetime, timedelta
import json
import re
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .bilingual_seal import read_edition
from .issuer_policy import PositiveId
from .sealed_readback import SealedPdf


_VERIFIED = "physical_pair_verified_at_utc"
_OBSERVATION = "physical_pair_device_observation"
_OPENED = "opened_both_saved_editions_on_pilot_device"
_CLEANED = "physical_pair_cleaned_at_utc"


def verified_time(value: str) -> datetime:
    if type(value) is not str or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", value):
        raise ValueError("invalid_physical_verification_utc")
    return datetime.fromisoformat(value)


def check_retention(authority: dict) -> None:
    """Remove valid retention metadata before comparing the immutable grant identity."""
    if _CLEANED in authority:
        raise ValueError("requester_pair_unavailable")
    if _OBSERVATION in authority and (authority.pop(_OBSERVATION) != _OPENED or _VERIFIED not in authority):
        raise ValueError("invalid_physical_pair_observation")
    if _VERIFIED in authority:
        start = verified_time(authority.pop(_VERIFIED))
        now = datetime.now(UTC)
        if not start <= now < start + timedelta(hours=24):
            raise ValueError("requester_pair_unavailable")


class SavedEdition(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    sha256: Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
    size: Annotated[int, Field(gt=4, le=16 * 1024 * 1024)]


class PhysicalPairReceipt(BaseModel):
    """The operator obtains these seals from both physically saved and opened files."""
    model_config = ConfigDict(extra="forbid", strict=True)
    run_id: Annotated[str, Field(pattern=r"^comprun_5251[0-9a-f]{28}$", max_length=40)]
    revision: Annotated[int, Field(gt=0, lt=2**31)]
    actor_id: PositiveId
    app_id: PositiveId
    installation_id: PositiveId
    repository_id: PositiveId
    commit_sha: Annotated[str, Field(pattern=r"^[0-9a-f]{40}$", max_length=40)]
    verified_at_utc: str
    physical_observation: Literal["opened_both_saved_editions_on_pilot_device"] | None = None
    editions: dict[Literal["en", "es-MX"], SavedEdition]


def _same_json(actual, expected):
    # Python equality treats boolean and floating-point IDs as matching integers.
    return json.dumps(actual, sort_keys=True) == json.dumps(expected, sort_keys=True)


def _verify_retained_pair(cur, receipt):
    for locale, seal in receipt.editions.items():
        if read_edition(cur, dialect="postgres", run_id=receipt.run_id, revision=receipt.revision,
                        locale=locale, expected=SealedPdf(seal.sha256, seal.size)) is None:
            raise ValueError("retained_edition_mismatch")


def maintain_pair(connect, receipt: PhysicalPairReceipt, *, operation: Literal["confirm", "expire"]):
    """Operator-only Postgres transaction. A download response cannot call this path."""
    if operation not in ("confirm", "expire") or set(receipt.editions) != {"en", "es-MX"}:
        raise ValueError("exact_pair_required")
    start = verified_time(receipt.verified_at_utc)
    deadline = start + timedelta(hours=24)
    seals = {locale: seal.model_dump() for locale, seal in receipt.editions.items()}
    if seals["en"]["sha256"] == seals["es-MX"]["sha256"]:
        raise ValueError("exact_pair_required")
    key = (receipt.run_id, receipt.revision)
    with connect() as conn, conn.cursor() as cur:
        if conn.autocommit:
            raise ValueError("transaction_required")
        cur.execute("""SELECT state, authority_json, seals_json FROM nico_self_serve_report_grants
                       WHERE run_id=%s AND revision=%s FOR UPDATE""", key)
        row = cur.fetchone()
        if row is None or not _same_json(json.loads(row[2]), seals):
            raise ValueError("retention_grant_mismatch")
        state, authority = row[0], json.loads(row[1])
        scope = {"app_id": receipt.app_id, "installation_id": receipt.installation_id,
                 "repository_id": receipt.repository_id}
        expected = {"issuer": "nico", "actor_id": receipt.actor_id, "scope": scope,
                    "commit": receipt.commit_sha, "run_id": receipt.run_id, "revision": receipt.revision}
        if (state not in ("active", "revoked") or not isinstance(authority, dict)
                or not _same_json({key: authority.get(key) for key in expected}, expected)):
            raise ValueError("retention_grant_mismatch")
        # The service's UTC clock bounds the trusted operator's observation. A retry
        # must supply the same instant, including when the original acknowledgement was lost.
        now = datetime.now(UTC)
        if start > now or (_VERIFIED in authority and verified_time(authority[_VERIFIED]) != start):
            raise ValueError("verification_time_mismatch")
        if _CLEANED in authority and (_VERIFIED not in authority or state != "revoked"
                                      or not deadline <= verified_time(authority[_CLEANED]) <= now):
            raise ValueError("retention_cleanup_mismatch")
        if _OBSERVATION in authority and (authority[_OBSERVATION] != _OPENED or _VERIFIED not in authority):
            raise ValueError("invalid_physical_pair_observation")
        if operation == "confirm":
            if _VERIFIED not in authority:
                # A withdrawn grant cannot establish a new delivery clock.
                # Previously confirmed receipts remain idempotent after cleanup.
                if state != "active":
                    raise ValueError("retention_grant_inactive")
                if receipt.physical_observation != _OPENED:
                    raise ValueError("pilot_device_observation_required")
                # A first physical-verification clock requires a current native
                # grant. Older, already verified pairs keep their cleanup path.
                from .report_store import RequesterReportStore

                store = RequesterReportStore(connect, dialect="postgres")
                run = store._bound(cur, receipt.run_id)
                grant = store._grant(cur, run, lock=True)
                if (run.revision != receipt.revision or not grant or grant.state != "active"
                        or grant.seals != {lang: SealedPdf(seal.sha256, seal.size) for lang, seal in receipt.editions.items()}):
                    raise ValueError("retention_grant_mismatch")
                _verify_retained_pair(cur, receipt)
                # Older workers reject the extra authority field, including on rollback.
                authority[_VERIFIED] = receipt.verified_at_utc
                authority[_OBSERVATION] = receipt.physical_observation
                cur.execute("""UPDATE nico_self_serve_report_grants SET authority_json=%s
                               WHERE run_id=%s AND revision=%s""", (json.dumps(authority), *key))
        else:
            if _VERIFIED not in authority or now < deadline:
                raise ValueError("pair_cleanup_not_due")
            cur.execute("""SELECT locale, digest, size FROM nico_self_serve_retained_editions
                           WHERE run_id=%s AND revision=%s FOR UPDATE""", key)
            retained = {lang: {"sha256": digest, "size": size} for lang, digest, size in cur.fetchall()}
            if _CLEANED in authority:
                if retained:
                    raise ValueError("retained_pair_reappeared")
            else:
                if retained != seals:
                    raise ValueError("retained_pair_mismatch")
                # Read the original bytes under both edition locks. Stale matching
                # digest columns alone do not establish which files would be deleted.
                _verify_retained_pair(cur, receipt)
                authority[_CLEANED] = now.isoformat().replace("+00:00", "Z")
                cur.execute("""UPDATE nico_self_serve_report_grants SET state='revoked', authority_json=%s
                               WHERE run_id=%s AND revision=%s""", (json.dumps(authority), *key))
                for locale, seal in receipt.editions.items():
                    cur.execute("""DELETE FROM nico_self_serve_retained_editions
                                   WHERE run_id=%s AND revision=%s AND locale=%s AND digest=%s AND size=%s""",
                                (*key, locale, seal.sha256, seal.size))
                    if cur.rowcount != 1:
                        raise ValueError("retained_pair_changed")
    result = {"verified_at_utc": authority[_VERIFIED], "expires_at_utc": deadline.isoformat().replace("+00:00", "Z")}
    if _CLEANED in authority:
        result["cleaned_at_utc"] = authority[_CLEANED]
    return result



def corroborate_pair(connect, receipt: PhysicalPairReceipt) -> dict[str, str]:
    """Observe private expiry state without fetching PDF bytes or changing anything."""
    from dataclasses import asdict
    from .report_store import RequesterReportStore

    if set(receipt.editions) != {"en", "es-MX"}:
        raise ValueError("exact_pair_required")
    start = verified_time(receipt.verified_at_utc)
    deadline = start + timedelta(hours=24)
    seals = {locale: seal.model_dump() for locale, seal in receipt.editions.items()}
    if seals["en"]["sha256"] == seals["es-MX"]["sha256"]:
        raise ValueError("exact_pair_required")
    key = (receipt.run_id, receipt.revision)

    def require_exact_json(actual, expected):
        if not _same_json(actual, expected):
            raise ValueError("retention_binding_mismatch")

    store = RequesterReportStore(connect, dialect="postgres", pilot=False)
    # This selects an explicit REPEATABLE READ READ ONLY PostgreSQL transaction.
    # Use exactly the production read binding, without taking any row locks.
    with store._transaction(write=False) as cur:
        now = datetime.now(UTC)
        run = store._bound(cur, receipt.run_id)
        if (run.revision < receipt.revision or run.actor_id != receipt.actor_id
                or run.scope.app_id != receipt.app_id
                or run.scope.installation_id != receipt.installation_id
                or run.scope.repository_id != receipt.repository_id
                or run.commit != receipt.commit_sha):
            raise ValueError("retention_run_mismatch")
        cur.execute("""SELECT state, authority_json, seals_json FROM nico_self_serve_report_grants
                       WHERE run_id=%s AND revision=%s""", key)
        row = cur.fetchone()
        if row is None:
            raise ValueError("retention_grant_mismatch")
        state, authority = row[0], json.loads(row[1])
        require_exact_json(json.loads(row[2]), seals)
        if not isinstance(authority, dict) or authority.pop("issuer", None) != "nico":
            raise ValueError("retention_grant_mismatch")
        # Old grants can still be corroborated and cleaned against their exact
        # seals. This maintenance path never conveys issuance or download rights.
        if "report_evidence" in authority:
            from nico.comprehensive_client_delivery_contract_v1 import canonical_sha256
            from .report_evidence import VERSION

            commitment = authority.pop("report_evidence")
            if (not isinstance(commitment, dict) or commitment.get("version") != VERSION
                    or commitment.get("editions_sha256") != canonical_sha256(seals)):
                raise ValueError("retention_grant_mismatch")
        if _VERIFIED not in authority or verified_time(authority.pop(_VERIFIED)) != start or now < start:
            raise ValueError("verification_time_mismatch")
        if _OBSERVATION in authority and authority.pop(_OBSERVATION) != _OPENED:
            raise ValueError("invalid_physical_pair_observation")
        cleaned_at = verified_time(authority.pop(_CLEANED)) if _CLEANED in authority else None
        expected = asdict(run)
        if run.revision != receipt.revision:
            # Only read back completed cleanup for an older revision. The original
            # locked grant is the historical record, not a replacement authority.
            historical_integrity = authority.get("integrity")
            if (state != "revoked" or cleaned_at is None or type(historical_integrity) is not str
                    or not re.fullmatch(r"[0-9a-f]{64}", historical_integrity)):
                raise ValueError("retention_run_mismatch")
            expected.update(revision=receipt.revision, integrity=historical_integrity,
                            status="review_required", terminal=True)
        elif run.status != "review_required" or run.terminal is not True:
            raise ValueError("retention_run_mismatch")
        require_exact_json(authority, expected)
        cur.execute("""SELECT locale, digest, size FROM nico_self_serve_retained_editions
                       WHERE run_id=%s AND revision=%s""", key)
        rows = cur.fetchall()
        result = {"checked_at_utc": now.isoformat().replace("+00:00", "Z"),
                  "verified_at_utc": start.isoformat().replace("+00:00", "Z"),
                  "expires_at_utc": deadline.isoformat().replace("+00:00", "Z")}
        if cleaned_at is None:
            if state != "active" or len(rows) != 2:
                raise ValueError("retained_pair_mismatch")
            retained = {locale: {"sha256": digest, "size": size} for locale, digest, size in rows}
            require_exact_json(retained, seals)
            result["phase"] = "active_before_deadline" if now < deadline else "expired_pending_cleanup"
        else:
            # The revoked, exact-revision grant must survive as the no-reissue tombstone.
            if state != "revoked" or not deadline <= cleaned_at <= now or rows:
                raise ValueError("retention_cleanup_mismatch")
            result["phase"] = "exact_pair_cleaned"
            result["cleaned_at_utc"] = cleaned_at.isoformat().replace("+00:00", "Z")
    return result
