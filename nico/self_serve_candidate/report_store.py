"""Transactional grants for immutable, recipient-bound automated PDF editions."""
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
from hashlib import sha256
import json
import re

from nico.comprehensive_run_store import _decode_json_object_payload

from .bilingual_seal import RetainedEdition, read_edition, stage_bilingual
from .download_binding import DownloadSnapshot, DownloadUnavailable, Edition, Grant, Principal
from .pair_retention import check_retention
from .provider_download import RepositoryScope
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
_PREPARE = """INSERT INTO nico_self_serve_report_grants
              (run_id, revision, state, authority_json, seals_json) VALUES (?,?,'prepared',?,?)"""
_ACTIVATE = """UPDATE nico_self_serve_report_grants SET state='active', seals_json=?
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
class _AuthorizedSnapshot:
    store: "RequesterReportStore"
    run: BoundRun

    def read_active(self, principal, edition):
        return self.store.read_active(principal, edition, expected=self.run)


class PreparationInProgress(RuntimeError):
    """Another issuer owns this run until its preparation transaction ends."""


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

    def _bound(self, cur, run_id, *, lock=False, automatic_only=None):
        if not is_requester_run_id(run_id):
            raise DownloadUnavailable()
        # Serialize issuance against canonical revision changes and other issuers.
        suffix = " FOR UPDATE OF r, i" if lock and self.dialect == "postgres" else ""
        cur.execute((_SELECT_RUN + suffix).replace("?", self.p), (run_id,))
        row = cur.fetchone()
        if row is None:
            raise DownloadUnavailable()
        try:
            intake = _decode_json_object_payload(row[8])
        except ValueError:
            # Reject this reservation without starving the rest of the page.
            raise DownloadUnavailable() from None
        binding = intake.get("requester_binding")
        if not isinstance(binding, dict) or binding.get("pilot", False) is not self.pilot:
            raise DownloadUnavailable()
        if "automatic_report" in binding and binding["automatic_report"] is not True:
            raise DownloadUnavailable()
        if automatic_only is not None and (
            automatic_only != (binding.get("automatic_report") is True) or (automatic_only and self.pilot)
        ):
            raise DownloadUnavailable()
        actor, app, installation, repo = (binding.get(k) for k in (
            "actor_id", "app_id", "installation_id", "repository_id"))
        request_digest = binding.get("request_sha256")
        if (any(type(n) is not int or n <= 0 for n in (actor, app, installation, repo))
                or type(request_digest) is not str or not re.fullmatch(r"sha256:[0-9a-f]{64}", request_digest)
                or type(row[1]) is not str or not re.fullmatch(r"[0-9a-f]{40}", row[1]) or binding.get("source_commit") != row[1]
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
        # Prepared rows need retry after a crash. Active and revoked rows are final.
        statement = """SELECT r.run_id FROM nico_comprehensive_runs r
                       JOIN nico_comprehensive_intake_reservations i
                         ON i.run_id=r.run_id AND i.accepted_commit_sha=r.commit_sha
                       LEFT JOIN nico_self_serve_report_grants g
                         ON g.run_id=r.run_id AND g.revision=r.revision
                       WHERE i.status='accepted' AND r.status='review_required' AND r.terminal
                         AND r.customer_id=? AND r.project_id=COALESCE(?,r.project_id) AND r.commit_sha=COALESCE(?,r.commit_sha) AND r.run_id>?
                         AND r.run_id MATCHES ? AND (g.state IS NULL OR g.state='prepared')
                       ORDER BY r.run_id LIMIT 17"""
        with self._transaction() as cur:
            # Filter the cursor population in SQL, before LIMIT. An unrelated
            # legacy or malformed run must never become the next requester cursor.
            comparison, pattern = (("~", r"^comprun_5251[0-9a-f]{28}$") if self.dialect == "postgres"
                                   else ("GLOB", "comprun_5251" + "[0-9a-f]" * 28))
            cur.execute(statement.replace("MATCHES", comparison).replace("?", self.p), (
                f"github-user-{policy.recipient_actor_id}",
                None if policy.from_installation else f"github-repository-{policy.repository_id}",
                policy.commit_sha, after or "", pattern))
            ids = [row[0] for row in cur.fetchall()]
            candidates = []
            for run_id in ids[:16]:
                try:
                    run = self._bound(cur, run_id, automatic_only=policy.from_installation)
                except DownloadUnavailable:
                    continue
                if policy.matches(run):
                    candidates.append({"run_id": run_id, "repository": run.repository,
                                       "revision": run.revision, "commit_sha": run.commit})
            return {"runs": candidates, "next_after": ids[15] if len(ids) > 16 else None}

    def _issuer_run(self, cur, record, recipient, policy=None, *, lock=True):
        if self.pilot and policy is None:
            raise DownloadUnavailable()
        identity = record["identity"]
        run = self._bound(cur, identity.get("run_id"), lock=lock,
                          automatic_only=policy.from_installation if policy is not None else None)
        if (policy is not None and policy.from_installation and (
            identity.get("customer_id") != f"github-user-{run.actor_id}"
            or identity.get("project_id") != f"github-repository-{run.scope.repository_id}"
        )):
            raise DownloadUnavailable()
        if (run.principal != recipient or (policy is not None and not policy.matches(run))
                or run.status != "review_required" or not run.terminal
                or record.get("status") != run.status or record.get("terminal") is not True
                or record.get("human_review_completed") is not False or record.get("client_delivery_allowed") is not False
                or identity.get("commit_sha") != run.commit or identity.get("repository") != run.repository
                or record.get("revision") != run.revision or record.get("integrity_sha256") != run.integrity):
            raise DownloadUnavailable()
        return run

    def _grant(self, cur, run, *, lock=False, expected_issuer=None, score_pin=None):
        suffix = " FOR UPDATE" if lock and self.dialect == "postgres" else ""
        cur.execute((_SELECT_GRANT + suffix).replace("?", self.p), (run.run_id, run.revision))
        row = cur.fetchone()
        if row is None:
            return None
        authority = json.loads(row[1])
        if not isinstance(authority, dict):
            raise DownloadUnavailable()
        try:
            check_retention(authority)
        except (ValueError, OverflowError):
            raise DownloadUnavailable() from None
        # Grants from before native issuance were prepared under the legacy operator.
        issuer = authority.pop("issuer", "legacy")
        allowed = (self._native_issuer,) if self.pilot else (self._native_issuer, "legacy")
        if (issuer not in allowed
                or expected_issuer is not None and issuer != expected_issuer
                or authority != asdict(run) or row[0] == "revoked"):
            raise DownloadUnavailable()
        seals = json.loads(row[2])
        if set(seals) != set(LOCALES):
            raise DownloadUnavailable()
        sources = {lang: seal["source_pdf_sha256"] for lang, seal in seals.items() if "source_pdf_sha256" in seal}
        # A prepared pair can outlive the code that rendered it. Never adopt
        # unverified old drafts or an active pair as a new verified issuance.
        if score_pin is not None and (
            row[0] != "prepared" or set(sources) != set(LOCALES)
            or any(seal.get("prepared_seven_v1") != score_pin for seal in seals.values())
        ):
            raise DownloadUnavailable()
        return row[0], {lang: SealedPdf(seal["sha256"], seal["size"]) for lang, seal in seals.items()}, sources

    def _retained(self, cur, run, locale, seal):
        content = read_edition(cur, dialect=self.dialect, run_id=run.run_id, revision=run.revision,
                               locale=locale, expected=seal)
        if content is None:
            raise DownloadUnavailable()
        return RetainedEdition(locale, seal, content)

    def prepared_pair(self, *, record, recipient, policy=None):
        with self._transaction(write=True) as cur:
            run = self._issuer_run(cur, record, recipient, policy)
            grant = self._grant(cur, run, lock=True, expected_issuer=self._native_issuer if policy is not None else "legacy")
            return tuple(self._retained(cur, run, lang, grant[1][lang]) for lang in LOCALES) if grant else ()

    def prepare_pair(self, *, record, recipient, editions=None, policy=None, render=None, score_pin=None):
        if policy is not None and not self.pilot and (
            render is None or not re.fullmatch("[0-9a-f]{64}", score_pin or "")
        ):
            raise DownloadUnavailable()
        with self._transaction(write=True) as cur:
            issuer = self._native_issuer if policy is not None else "legacy"
            if render is not None:
                # Serialize the expensive render across issuer processes. Avoid
                # holding run or grant row locks until the bytes are ready.
                # SQLite already uses BEGIN IMMEDIATE for write transactions.
                if self.dialect == "postgres":
                    cur.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0))",
                                ("nico:prepare-pair:" + record["identity"]["run_id"],))
                    if cur.fetchone()[0] is not True:
                        raise PreparationInProgress()
                run = self._issuer_run(cur, record, recipient, policy, lock=False)
                if not self._grant(cur, run, expected_issuer=issuer, score_pin=score_pin):
                    editions = render()
            run = self._issuer_run(cur, record, recipient, policy)
            existing = self._grant(cur, run, lock=True, expected_issuer=issuer, score_pin=score_pin)
            if existing:
                editions = tuple(self._retained(cur, run, lang, existing[1][lang]) for lang in LOCALES)
            else:
                stage_bilingual(cur, dialect=self.dialect, run_id=run.run_id, revision=run.revision, editions=editions)
            seals = {e.locale: {"sha256": e.binding.sha256_hex, "size": e.binding.size} for e in editions}
            if not existing:
                authority = asdict(run)
                if policy is not None:
                    authority["issuer"] = self._native_issuer
                # Keep both approved draft digests through preparation retries.
                # Only the final seals go to the caller.
                retained = seals
                if render is not None:
                    sources = {e.locale: e.source_pdf_sha256 for e in editions}
                    if (any(not isinstance(v, str) or not re.fullmatch("[0-9a-f]{64}", v)
                            for v in sources.values()) or len(set(sources.values())) != 2):
                        raise DownloadUnavailable()
                    retained = {lang: {**seal, "source_pdf_sha256": sources[lang]}
                                for lang, seal in seals.items()}
                if score_pin is not None:
                    for seal in retained.values():
                        seal["prepared_seven_v1"] = score_pin
                cur.execute(_PREPARE.replace("?", self.p),
                            (run.run_id, run.revision, json.dumps(authority), json.dumps(retained)))
            return seals

    def activate_pair(self, *, record, recipient, expected, policy=None, authorize=None, printed_sources=None,
                      score_pin=None):
        if policy is not None and not self.pilot and not re.fullmatch("[0-9a-f]{64}", score_pin or ""):
            raise DownloadUnavailable()
        with self._transaction(write=True) as cur:
            run = self._issuer_run(cur, record, recipient, policy)
            grant = self._grant(cur, run, lock=True, score_pin=score_pin,
                                expected_issuer=self._native_issuer if policy is not None else "legacy")
            # Historical grants predate draft digests. Their locked final
            # seals and issuer checks continue to govern access.
            if grant is None or grant[1] != expected or (grant[2] and grant[2] != printed_sources):
                raise DownloadUnavailable()
            for locale, seal in expected.items():
                self._retained(cur, run, locale, seal)
            if policy is not None and (authorize is None or authorize() is not True):
                raise DownloadUnavailable()
            # The physical receipt, expiry and cleanup paths all match the
            # exact final-only seal map. Consume draft pins atomically after
            # checking both certificates against the locked prepared grant.
            seals = {lang: {"sha256": seal.sha256_hex, "size": seal.size} for lang, seal in grant[1].items()}
            cur.execute(_ACTIVATE.replace("?", self.p), (json.dumps(seals), run.run_id, run.revision))

    def read_prepared(self, *, record, recipient, policy, locale):
        with self._transaction(write=True) as cur:
            run = self._issuer_run(cur, record, recipient, policy)
            grant = self._grant(cur, run, lock=True, expected_issuer=self._native_issuer if policy is not None else "legacy")
            if grant is None or grant[0] != "prepared":
                raise DownloadUnavailable()
            return self._retained(cur, run, locale, grant[1][locale])

    def revoke_pair(self, *, run_id, revision, policy=None, authorize=None):
        with self._transaction(write=True) as cur:
            if policy is not None:
                run = self._bound(cur, run_id, lock=True,
                                  automatic_only=True if policy.from_installation else None)
                if run.revision != revision or not policy.matches(run):
                    raise DownloadUnavailable()
                # NICO may withdraw an exact-scope historical grant without
                # adopting its bytes for preparation or activation.
                if self._grant(cur, run, lock=True) is None:
                    return False
                if authorize is None or authorize() is not True:
                    raise DownloadUnavailable()
            cur.execute(_REVOKE.replace("?", self.p), (run_id, revision))
            return cur.rowcount == 1

    def _still_active(self, run, grant):
        # Verifying large blobs can outlast the grant. Leave the original
        # repeatable-read snapshot before checking withdrawal and expiry.
        try:
            with self._transaction() as cur:
                return self._bound(cur, run.run_id) == run and self._grant(cur, run) == grant
        except DownloadUnavailable:
            return False

    def require_current_delivery(self, run: BoundRun, principal: Principal, edition: Edition, content: bytes):
        if (run.principal != principal or edition.run_id != run.run_id or edition.locale not in LOCALES
                or not run.terminal or run.status != "review_required"):
            raise DownloadUnavailable()
        # Finish hashing the buffered response before opening the final read snapshot.
        seal = SealedPdf(sha256(content).hexdigest(), len(content))
        with self._transaction() as cur:
            if self._bound(cur, edition.run_id) != run:
                raise DownloadUnavailable()
            grant = self._grant(cur, run)
            if not grant or grant[0] != "active" or grant[1][edition.locale] != seal:
                raise DownloadUnavailable()

    def available_locales(self, run, *, buffered_pdf=None):
        if not run.terminal or run.status != "review_required":
            return []
        with self._transaction() as cur:
            current = self._bound(cur, run.run_id)
            if current != run:
                return []
            try:
                grant = self._grant(cur, run)
            except DownloadUnavailable:
                return []
            if not grant or grant[0] != "active":
                return []
            # A grant can outlive one of its sealed blobs. Advertise only the
            # original bytes that still match it in this snapshot. Download
            # rechecks the grant and requested edition in a new transaction.
            available = [
                locale for locale in LOCALES
                if read_edition(cur, dialect=self.dialect, run_id=run.run_id, revision=run.revision,
                                locale=locale, expected=grant[1][locale]) is not None
            ]
        if buffered_pdf is not None and (buffered_pdf.locale not in available
                                         or grant[1][buffered_pdf.locale].sha256_hex != buffered_pdf.sha256):
            raise DownloadUnavailable()
        return available if available and self._still_active(run, grant) else []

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
                if row is None or row[0] != "active":
                    return None
                artifact = self._retained(cur, run, edition.locale, row[1][edition.locale])
                repo = str(run.scope.repository_id)
                grant = Grant(run.principal, edition, repo, run.commit, artifact.binding)
            if not self._still_active(run, row):
                return None
            return DownloadSnapshot(grant, repo, run.commit, True, artifact.content)
        except DownloadUnavailable:
            return None
