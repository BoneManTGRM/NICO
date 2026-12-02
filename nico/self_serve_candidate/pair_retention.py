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
_CLEANED = "physical_pair_cleaned_at_utc"


def verified_time(value: str) -> datetime:
    if type(value) is not str or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?Z", value):
        raise ValueError("invalid_physical_verification_utc")
    return datetime.fromisoformat(value)


def check_retention(authority: dict) -> None:
    """Remove valid retention metadata before comparing the immutable grant identity."""
    if _CLEANED in authority:
        raise ValueError("requester_pair_unavailable")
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
    editions: dict[Literal["en", "es-MX"], SavedEdition]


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
        if row is None or json.loads(row[2]) != seals:
            raise ValueError("retention_grant_mismatch")
        state, authority = row[0], json.loads(row[1])
        scope = {"app_id": receipt.app_id, "installation_id": receipt.installation_id,
                 "repository_id": receipt.repository_id}
        if (authority.get("issuer") != "nico" or authority.get("actor_id") != receipt.actor_id
                or authority.get("scope") != scope or authority.get("commit") != receipt.commit_sha
                or authority.get("run_id") != receipt.run_id or authority.get("revision") != receipt.revision
                or state not in ("active", "revoked")):
            raise ValueError("retention_grant_mismatch")
        # The service's UTC clock bounds the trusted operator's observation. A retry
        # must supply the same instant, including when the original acknowledgement was lost.
        now = datetime.now(UTC)
        if start > now or (_VERIFIED in authority and verified_time(authority[_VERIFIED]) != start):
            raise ValueError("verification_time_mismatch")
        if _CLEANED in authority and (_VERIFIED not in authority or state != "revoked"
                                      or not deadline <= verified_time(authority[_CLEANED]) <= now):
            raise ValueError("retention_cleanup_mismatch")
        if operation == "confirm":
            if _VERIFIED not in authority:
                _verify_retained_pair(cur, receipt)
                # Older workers reject the extra authority field, including on rollback.
                authority[_VERIFIED] = receipt.verified_at_utc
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
