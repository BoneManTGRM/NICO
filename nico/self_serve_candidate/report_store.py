"""Transactional grants for immutable, recipient-bound automated PDF editions."""
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
import json
import re

from nico.comprehensive_client_delivery_contract_v1 import canonical_sha256
from nico.comprehensive_run_record import restore_comprehensive_run_record
from nico.comprehensive_run_store import _decode_json_object_payload, _decode_run_payload
from nico.comprehensive_review_decision_v1 import report_package_from_record

from .analyzer_evidence import analyzers_allow_issuance
from .bilingual_seal import RetainedEdition, read_edition, stage_bilingual
from .download_binding import DownloadSnapshot, DownloadUnavailable, Edition, Grant, Principal
from .pair_retention import _CLEANED, _VERIFIED, check_retention
from .provider_download import RepositoryScope
from .report_evidence import original_report_evidence
from .run_identity import is_requester_run_id
from .sealed_readback import SealedPdf

LOCALES = ("en", "es-MX")
GRANT_SCHEMA = """CREATE TABLE nico_self_serve_report_grants (
    run_id TEXT NOT NULL, revision INTEGER NOT NULL CHECK (revision > 0),
    state TEXT NOT NULL CHECK (state IN ('prepared','active','revoked')),
    authority_json TEXT NOT NULL, seals_json TEXT NOT NULL,
    PRIMARY KEY (run_id, revision)
)"""
# EXPLAIN (without ANALYZE) only plans the statements. This verifies both
# column names and the unique keys that prevent conflicting grants/editions.
REPORT_SCHEMA_CHECKS = (
    """EXPLAIN INSERT INTO nico_self_serve_retained_editions
       (run_id, revision, locale, digest, size, content)
       VALUES (NULL, NULL, NULL, NULL, NULL, NULL)
       ON CONFLICT (run_id, revision, locale) DO NOTHING""",
    """EXPLAIN INSERT INTO nico_self_serve_report_grants
       (run_id, revision, state, authority_json, seals_json)
       VALUES (NULL, NULL, NULL, NULL, NULL)
       ON CONFLICT (run_id, revision) DO NOTHING""",
)

_SELECT_RUN = """SELECT r.repository, r.commit_sha, r.customer_id, r.project_id, r.revision,
                        r.integrity_sha256, r.status, r.terminal, i.payload
                 FROM nico_comprehensive_runs r JOIN nico_comprehensive_intake_reservations i
                   ON r.run_id=i.run_id AND r.commit_sha=i.accepted_commit_sha
                 WHERE i.status='accepted' AND r.run_id=?"""
_SELECT_GRANT = """SELECT state, authority_json, seals_json FROM nico_self_serve_report_grants
                   WHERE run_id=? AND revision=?"""
# A previous requester grant may receive its physical receipt after activation.
# A revision change within the assessment cannot open another automatic pair.
_OTHER_FINAL_GRANT = """SELECT 1 FROM nico_self_serve_report_grants prior
                        WHERE prior.run_id={run_id} AND prior.revision<>{revision}
                          AND prior.state IN ('active','revoked') LIMIT 1"""
_PREPARE = """INSERT INTO nico_self_serve_report_grants
              (run_id, revision, state, authority_json, seals_json) VALUES (?,?,'prepared',?,?)"""
_ACTIVATE = """UPDATE nico_self_serve_report_grants SET state='active'
               WHERE run_id=? AND revision=? AND state='prepared'"""
_REVOKE = """UPDATE nico_self_serve_report_grants SET state='revoked' WHERE run_id=? AND revision=?"""


@dataclass(frozen=True)
class BoundRun:
    run_id: str
    actor_id: int
    scope: RepositoryScope
    repository: str
    commit: str
    request_digest: str
    revision: int
    integrity: str
    status: str
    terminal: bool

    @property
    def principal(self):
        return Principal("https://github.com", str(self.actor_id))


@dataclass(frozen=True)
class _StoredGrant:
    state: str
    seals: dict[str, SealedPdf]
    evidence: dict | None
    replaceable: bool


@dataclass(frozen=True)
class _AuthorizedSnapshot:
    store: "RequesterReportStore"
    run: BoundRun

    def read_active(self, principal, edition):
        return self.store.read_active(principal, edition, expected=self.run)


class RequesterReportStore:
    def __init__(self, connect, *, dialect, pilot=False):
        if dialect not in ("postgres", "sqlite"):
            raise ValueError("unsupported requester storage")
        self._connect = connect
        self.pilot = pilot
        self._native_issuer = "nico-pilot" if pilot else "nico"
        self.dialect = dialect
        self.p = "%s" if dialect == "postgres" else "?"

    @contextmanager
    def _transaction(self, *, write=False):
        with closing(self._connect()) as conn, closing(conn.cursor()) as cur:
            if getattr(conn, "autocommit", False) is True:
                raise ValueError("report storage requires transactions")
            try:
                if self.dialect == "sqlite":
                    cur.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                elif not write:
                    cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                yield cur
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    def verify_schema(self):
        # Web boot must not create, migrate, or issue artifacts.
        with self._transaction() as cur:
            for check in REPORT_SCHEMA_CHECKS:
                cur.execute(check)
                cur.fetchall()

    def verify_run_schema(self):
        with self._transaction() as cur:
            cur.execute((_SELECT_RUN + " LIMIT 0").replace("?", self.p), ("",))

    def _bound(self, cur, run_id, *, lock=False):
        if not is_requester_run_id(run_id):
            raise DownloadUnavailable()
        # Serialize issuance against canonical revision changes and other issuers.
        suffix = " FOR UPDATE OF r, i" if lock and self.dialect == "postgres" else ""
        cur.execute((_SELECT_RUN + suffix).replace("?", self.p), (run_id,))
        row = cur.fetchone()
        if row is None:
            raise DownloadUnavailable()
        intake = _decode_json_object_payload(row[8])
        binding = intake.get("requester_binding")
        if not isinstance(binding, dict) or binding.get("pilot", False) is not self.pilot:
            raise DownloadUnavailable()
        actor, app, installation, repo = (binding.get(k) for k in (
            "actor_id", "app_id", "installation_id", "repository_id"))
        request_digest = binding.get("request_sha256")
        if (any(type(n) is not int or n <= 0 for n in (actor, app, installation, repo))
                or type(request_digest) is not str or not re.fullmatch(r"sha256:[0-9a-f]{64}", request_digest)
                or not re.fullmatch(r"[0-9a-f]{40}", row[1]) or binding.get("source_commit") != row[1]
                or intake.get("run_id") != run_id or intake.get("provider") != "github"
                or intake.get("repository") != row[0]
                or intake.get("customer_id") != row[2] or row[2] != f"github-user-{actor}"
                or intake.get("project_id") != row[3] or row[3] != f"github-repository-{repo}"):
            raise DownloadUnavailable()
        return BoundRun(run_id, actor, RepositoryScope(repo, installation, app), row[0], row[1],
                        request_digest, row[4], row[5], row[6], bool(row[7]))

    def bound_run(self, run_id, principal):
        with self._transaction() as cur:
            run = self._bound(cur, run_id)
            if run.principal != principal:
                raise DownloadUnavailable()
            return run

    def candidate_page(self, policy, after):
        # Enumerate only terminal accepted runs in the issuer's delegated scope.
        prior_final = _OTHER_FINAL_GRANT.format(run_id="r.run_id", revision="r.revision")
        # Include older native grants only for fresh preparation. JSON decoding,
        # identity, retention and authorization are checked on the locked row.
        lookup = "strpos" if self.dialect == "postgres" else "instr"
        no_old_clock_or_commitment = " AND ".join(
            f"""{lookup}(g.authority_json, '"{key}"')=0""" for key in ("report_evidence", _VERIFIED, _CLEANED))
        historical = "" if self.pilot else f" OR (g.state='active' AND {no_old_clock_or_commitment})"
        statement = f"""SELECT r.run_id, g.state, g.authority_json FROM nico_comprehensive_runs r
                       JOIN nico_comprehensive_intake_reservations i
                         ON i.run_id=r.run_id AND i.accepted_commit_sha=r.commit_sha
                       LEFT JOIN nico_self_serve_report_grants g
                         ON g.run_id=r.run_id AND g.revision=r.revision
                       WHERE i.status='accepted' AND r.status='review_required' AND r.terminal
                         AND r.customer_id=? AND r.project_id=? AND r.commit_sha=COALESCE(?,r.commit_sha) AND r.run_id>?
                         AND r.run_id MATCHES ? AND (g.state IS NULL OR g.state='prepared'{historical})
                         AND NOT EXISTS ({prior_final})
                       ORDER BY r.run_id LIMIT 17"""
        with self._transaction() as cur:
            # Filter the cursor population in SQL, before LIMIT. An unrelated
            # legacy or malformed run must never become the next requester cursor.
            comparison, pattern = (("~", r"^comprun_5251[0-9a-f]{28}$") if self.dialect == "postgres"
                                   else ("GLOB", "comprun_5251" + "[0-9a-f]" * 28))
            cur.execute(statement.replace("MATCHES", comparison).replace("?", self.p), (
                f"github-user-{policy.recipient_actor_id}", f"github-repository-{policy.repository_id}",
                policy.commit_sha, after or "", pattern))
            rows = cur.fetchall()
            candidates = []
            for run_id, state, authority_json in rows[:16]:
                try:
                    if state == "active":
                        authority = json.loads(authority_json)
                        if (not isinstance(authority, dict) or authority.get("issuer") != self._native_issuer
                                or {"report_evidence", _VERIFIED, _CLEANED}.intersection(authority)):
                            continue
                    run = self._bound(cur, run_id)
                except (DownloadUnavailable, TypeError, ValueError):
                    continue
                if policy.matches(run):
                    candidates.append({"run_id": run_id, "repository": run.repository,
                                       "revision": run.revision, "commit_sha": run.commit})
            return {"runs": candidates, "next_after": rows[15][0] if len(rows) > 16 else None}

    def _issuer_run(self, cur, record, recipient, policy=None):
        if policy is None:
            raise DownloadUnavailable()
        identity = record["identity"]
        run = self._bound(cur, identity.get("run_id"), lock=True)
        if (run.principal != recipient or not policy.matches(run)
                or run.status != "review_required" or not run.terminal
                or record.get("status") != run.status or record.get("terminal") is not True
                or record.get("human_review_completed") is not False or record.get("client_delivery_allowed") is not False
                or identity.get("commit_sha") != run.commit or identity.get("repository") != run.repository
                or record.get("revision") != run.revision or record.get("integrity_sha256") != run.integrity):
            raise DownloadUnavailable()
        if policy is not None:
            # Rediscoveries and direct issuer calls share the locked run check.
            cur.execute(_OTHER_FINAL_GRANT.format(run_id=self.p, revision=self.p), (run.run_id, run.revision))
            if cur.fetchone() is not None:
                raise DownloadUnavailable()
        return run

    def _original_evidence(self, cur, run):
        # Read the accepted record in the same snapshot as the grant. The PDF
        # certificate, the caller and the old grant are not its authority.
        cur.execute(("SELECT r.payload, i.request_sha256, i.accepted_commit_sha, i.payload "
                     "FROM nico_comprehensive_runs r JOIN nico_comprehensive_intake_reservations i "
                     "ON i.run_id=r.run_id AND i.accepted_commit_sha=r.commit_sha "
                     "WHERE i.status='accepted' AND r.run_id=? AND r.revision=? AND r.integrity_sha256=?").replace("?", self.p),
                    (run.run_id, run.revision, run.integrity))
        row = cur.fetchone()
        if row is None:
            raise DownloadUnavailable()
        try:
            original = restore_comprehensive_run_record(_decode_run_payload(row[0]))
            identity = original["identity"]
            if (original["revision"] != run.revision or original["integrity_sha256"] != run.integrity
                    or identity["run_id"] != run.run_id or identity["repository"] != run.repository
                    or identity["commit_sha"] != run.commit):
                raise DownloadUnavailable()
            reservation = {"status": "accepted", "request_sha256": row[1], "accepted_commit_sha": row[2],
                           "payload": _decode_json_object_payload(row[3])}
            if not analyzers_allow_issuance(original, report_package_from_record(original)["json"], reservation):
                raise DownloadUnavailable()
            return original_report_evidence(original)
        except (TypeError, ValueError, KeyError) as exc:
            raise DownloadUnavailable() from exc

    def _grant(self, cur, run, *, lock=False, maintenance=False, allow_replacement=False):
        suffix = " FOR UPDATE" if lock and self.dialect == "postgres" else ""
        cur.execute((_SELECT_GRANT + suffix).replace("?", self.p), (run.run_id, run.revision))
        row = cur.fetchone()
        if row is None:
            return None
        authority = json.loads(row[1])
        if not isinstance(authority, dict):
            raise DownloadUnavailable()
        replaceable = (allow_replacement and not self.pilot and row[0] in ("prepared", "active")
                       and authority.get("issuer") == self._native_issuer
                       and not {"report_evidence", _VERIFIED, _CLEANED}.intersection(authority))
        try:
            check_retention(authority)
        except (ValueError, OverflowError):
            raise DownloadUnavailable() from None
        issuer = authority.pop("issuer", "legacy")
        commitment = authority.pop("report_evidence", None)
        if ((issuer != self._native_issuer and not (maintenance and not self.pilot and issuer == "legacy"))
                or canonical_sha256(authority) != canonical_sha256(asdict(run)) or row[0] not in ("prepared", "active")):
            raise DownloadUnavailable()
        seals = json.loads(row[2])
        if set(seals) != set(LOCALES):
            raise DownloadUnavailable()
        evidence = None
        if not self.pilot and not maintenance and not replaceable:
            if not isinstance(commitment, dict):
                raise DownloadUnavailable()
            bodies = commitment.get("edition_body_sha256")
            if (not isinstance(bodies, dict) or set(bodies) != set(LOCALES)
                    or any(type(digest) is not str or not re.fullmatch("[0-9a-f]{64}", digest) for digest in bodies.values())):
                raise DownloadUnavailable()
            evidence = {**self._original_evidence(cur, run), "edition_body_sha256": bodies}
            if commitment != {**evidence, "editions_sha256": canonical_sha256(seals)}:
                raise DownloadUnavailable()
        return _StoredGrant(row[0], {lang: SealedPdf(seal["sha256"], seal["size"]) for lang, seal in seals.items()},
                            evidence, replaceable)

    @staticmethod
    def _check_certificate(run, edition, evidence):
        if evidence is not None:
            from .issuer_worker import _verify_certificate
            try:
                _verify_certificate(edition.content, locale=edition.locale, run_id=run.run_id, repository=run.repository,
                                    commit_sha=run.commit, evidence=evidence)
            except ValueError as exc:
                raise DownloadUnavailable() from exc

    def _retained(self, cur, run, locale, seal, evidence):
        content = read_edition(cur, dialect=self.dialect, run_id=run.run_id, revision=run.revision,
                               locale=locale, expected=seal)
        if content is None:
            raise DownloadUnavailable()
        edition = RetainedEdition(locale, seal, content, evidence["edition_body_sha256"][locale] if evidence else None)
        self._check_certificate(run, edition, evidence)
        return edition

    def prepared_pair(self, *, record, recipient, policy=None):
        with self._transaction(write=True) as cur:
            run = self._issuer_run(cur, record, recipient, policy)
            grant = self._grant(cur, run, lock=True, allow_replacement=True)
            if grant is None or grant.replaceable:
                return ()
            return tuple(self._retained(cur, run, lang, grant.seals[lang], grant.evidence) for lang in LOCALES)

    def _remove_obsolete_pair(self, cur, run, old, editions):
        # The old editions remain private. Verify the exact bytes being replaced
        # and retain the grant row lock through replacement and commit.
        suffix = " FOR UPDATE" if self.dialect == "postgres" else ""
        key = (run.run_id, run.revision)
        cur.execute(("SELECT locale FROM nico_self_serve_retained_editions WHERE run_id=? AND revision=? "
                     "ORDER BY locale" + suffix).replace("?", self.p), key)
        if {row[0] for row in cur.fetchall()} != set(LOCALES):
            raise DownloadUnavailable()
        if any(edition.binding == old.seals.get(edition.locale) for edition in editions):
            raise DownloadUnavailable()
        for locale, seal in old.seals.items():
            self._retained(cur, run, locale, seal, None)
            cur.execute(("DELETE FROM nico_self_serve_retained_editions WHERE run_id=? AND revision=? "
                         "AND locale=? AND digest=? AND size=?").replace("?", self.p),
                        (*key, locale, seal.sha256_hex, seal.size))
            if cur.rowcount != 1:
                raise DownloadUnavailable()

    def prepare_pair(self, *, record, recipient, editions, policy=None, authorize=None, return_editions=False):
        with self._transaction(write=True) as cur:
            run = self._issuer_run(cur, record, recipient, policy)
            existing = self._grant(cur, run, lock=True, allow_replacement=True)
            if existing and not existing.replaceable:
                editions = tuple(self._retained(cur, run, lang, existing.seals[lang], existing.evidence) for lang in LOCALES)
                # Another issuer may have won the prepare race. Reuse must
                # satisfy the same current authorization as first preparation.
                if authorize is None or authorize() is not True:
                    raise DownloadUnavailable()
                if return_editions:
                    return editions
                return {e.locale: {"sha256": e.binding.sha256_hex, "size": e.binding.size} for e in editions}

            seals = {e.locale: {"sha256": e.binding.sha256_hex, "size": e.binding.size} for e in editions}
            authority = {**asdict(run), "issuer": self._native_issuer}
            if not self.pilot:
                bodies = {e.locale: e.source_pdf_sha256 for e in editions}
                evidence = {**self._original_evidence(cur, run), "edition_body_sha256": bodies}
                for edition in editions:
                    self._check_certificate(run, edition, evidence)
                authority["report_evidence"] = {**evidence, "editions_sha256": canonical_sha256(seals)}
            if existing:
                self._remove_obsolete_pair(cur, run, existing, editions)
            stage_bilingual(cur, dialect=self.dialect, run_id=run.run_id, revision=run.revision, editions=editions)
            if authorize is None or authorize() is not True:
                raise DownloadUnavailable()
            key = (run.run_id, run.revision)
            encoded = (json.dumps(authority), json.dumps(seals))
            if existing:
                cur.execute(("UPDATE nico_self_serve_report_grants SET state='prepared', authority_json=?, seals_json=? "
                             "WHERE run_id=? AND revision=? AND state=?").replace("?", self.p),
                            (*encoded, *key, existing.state))
                if cur.rowcount != 1:
                    raise DownloadUnavailable()
            else:
                cur.execute(_PREPARE.replace("?", self.p), (*key, *encoded))
            return editions if return_editions else seals

    def activate_pair(self, *, record, recipient, expected, policy=None, authorize=None):
        with self._transaction(write=True) as cur:
            run = self._issuer_run(cur, record, recipient, policy)
            grant = self._grant(cur, run, lock=True)
            if grant is None or grant.seals != expected:
                raise DownloadUnavailable()
            for locale, seal in expected.items():
                self._retained(cur, run, locale, seal, grant.evidence)
            if authorize is None or authorize() is not True:
                raise DownloadUnavailable()
            cur.execute(_ACTIVATE.replace("?", self.p), (run.run_id, run.revision))

    def read_prepared(self, *, record, recipient, policy, locale):
        with self._transaction(write=True) as cur:
            run = self._issuer_run(cur, record, recipient, policy)
            grant = self._grant(cur, run, lock=True)
            if grant is None or grant.state != "prepared":
                raise DownloadUnavailable()
            return self._retained(cur, run, locale, grant.seals[locale], grant.evidence)

    def revoke_pair(self, *, run_id, revision, policy=None, authorize=None):
        with self._transaction(write=True) as cur:
            if policy is not None:
                run = self._bound(cur, run_id, lock=True)
                if run.revision != revision or not policy.matches(run):
                    raise DownloadUnavailable()
                # NICO may withdraw an exact-scope historical grant without
                # adopting its bytes for preparation or activation.
                if self._grant(cur, run, lock=True, maintenance=True) is None:
                    return False
                if authorize is None or authorize() is not True:
                    raise DownloadUnavailable()
            cur.execute(_REVOKE.replace("?", self.p), (run_id, revision))
            return cur.rowcount == 1

    def _active_seals(self, run):
        if not run.terminal or run.status != "review_required":
            return {}
        with self._transaction() as cur:
            current = self._bound(cur, run.run_id)
            if current != run:
                return {}
            try:
                grant = self._grant(cur, run)
            except DownloadUnavailable:
                return {}
            return grant.seals if grant and grant.state == "active" else {}

    def available_locales(self, run):
        return list(LOCALES) if self._active_seals(run) else []

    def active_seal_matches(self, run, locale, expected):
        return type(expected) is SealedPdf and locale in LOCALES and self._active_seals(run).get(locale) == expected

    def for_authorized_run(self, run):
        # The same snapshot that reads the grant and original bytes must match
        # the installation and immutable target just checked at the provider.
        return _AuthorizedSnapshot(self, run)

    def read_active(self, principal, edition, *, expected=None):
        if type(edition) is not Edition or edition.locale not in LOCALES:
            return None
        try:
            with self._transaction() as cur:
                run = self._bound(cur, edition.run_id)
                if ((expected is not None and run != expected) or run.principal != principal
                        or not run.terminal or run.status != "review_required"):
                    return None
                row = self._grant(cur, run)
                if row is None or row.state != "active":
                    return None
                artifact = self._retained(cur, run, edition.locale, row.seals[edition.locale], row.evidence)
                repo = str(run.scope.repository_id)
                grant = Grant(run.principal, edition, repo, run.commit, artifact.binding)
                return DownloadSnapshot(grant, repo, run.commit, True, artifact.content)
        except DownloadUnavailable:
            return None
