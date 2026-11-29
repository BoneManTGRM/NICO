"""Transactional grants for immutable, recipient-bound automated PDF editions."""
from contextlib import closing, contextmanager
from dataclasses import asdict, dataclass
import json
import re

from nico.comprehensive_run_store import _decode_json_object_payload

from .bilingual_seal import RetainedEdition, read_edition, stage_bilingual
from .download_binding import DownloadSnapshot, DownloadUnavailable, Edition, Grant, Principal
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
class _AuthorizedSnapshot:
    store: "RequesterReportStore"
    run: BoundRun

    def read_active(self, principal, edition):
        return self.store.read_active(principal, edition, expected=self.run)


class RequesterReportStore:
    def __init__(self, connect, *, dialect):
        if dialect not in ("postgres", "sqlite"):
            raise ValueError("unsupported requester storage")
        self._connect = connect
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
        if not isinstance(binding, dict):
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

    def _issuer_run(self, cur, record, recipient):
        identity = record["identity"]
        run = self._bound(cur, identity.get("run_id"), lock=True)
        if (run.principal != recipient or run.status != "review_required" or not run.terminal
                or record.get("status") != run.status or record.get("terminal") is not True
                or record.get("human_review_completed") is not False or record.get("client_delivery_allowed") is not False
                or identity.get("commit_sha") != run.commit or identity.get("repository") != run.repository
                or record.get("revision") != run.revision or record.get("integrity_sha256") != run.integrity):
            raise DownloadUnavailable()
        return run

    def _grant(self, cur, run, *, lock=False):
        suffix = " FOR UPDATE" if lock and self.dialect == "postgres" else ""
        cur.execute((_SELECT_GRANT + suffix).replace("?", self.p), (run.run_id, run.revision))
        row = cur.fetchone()
        if row is None:
            return None
        if json.loads(row[1]) != asdict(run) or row[0] == "revoked":
            raise DownloadUnavailable()
        seals = json.loads(row[2])
        if set(seals) != set(LOCALES):
            raise DownloadUnavailable()
        return row[0], {lang: SealedPdf(seal["sha256"], seal["size"]) for lang, seal in seals.items()}

    def _retained(self, cur, run, locale, seal):
        content = read_edition(cur, dialect=self.dialect, run_id=run.run_id, revision=run.revision,
                               locale=locale, expected=seal)
        if content is None:
            raise DownloadUnavailable()
        return RetainedEdition(locale, seal, content)

    def prepared_pair(self, *, record, recipient):
        with self._transaction(write=True) as cur:
            run = self._issuer_run(cur, record, recipient)
            grant = self._grant(cur, run, lock=True)
            return tuple(self._retained(cur, run, lang, grant[1][lang]) for lang in LOCALES) if grant else ()

    def prepare_pair(self, *, record, recipient, editions):
        with self._transaction(write=True) as cur:
            run = self._issuer_run(cur, record, recipient)
            existing = self._grant(cur, run, lock=True)
            if existing:
                editions = tuple(self._retained(cur, run, lang, existing[1][lang]) for lang in LOCALES)
            else:
                stage_bilingual(cur, dialect=self.dialect, run_id=run.run_id, revision=run.revision, editions=editions)
            seals = {e.locale: {"sha256": e.binding.sha256_hex, "size": e.binding.size} for e in editions}
            if not existing:
                cur.execute(_PREPARE.replace("?", self.p),
                            (run.run_id, run.revision, json.dumps(asdict(run)), json.dumps(seals)))
            return seals

    def activate_pair(self, *, record, recipient, expected):
        with self._transaction(write=True) as cur:
            run = self._issuer_run(cur, record, recipient)
            grant = self._grant(cur, run, lock=True)
            if grant is None or grant[1] != expected:
                raise DownloadUnavailable()
            for locale, seal in expected.items():
                self._retained(cur, run, locale, seal)
            cur.execute(_ACTIVATE.replace("?", self.p), (run.run_id, run.revision))

    def revoke_pair(self, *, run_id, revision):
        with self._transaction(write=True) as cur:
            cur.execute(_REVOKE.replace("?", self.p), (run_id, revision))
            return cur.rowcount == 1

    def available_locales(self, run):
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
            return list(LOCALES) if grant and grant[0] == "active" else []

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
                return DownloadSnapshot(grant, repo, run.commit, True, artifact.content)
        except DownloadUnavailable:
            return None
