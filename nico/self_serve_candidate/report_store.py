"""Transactional grants for immutable, recipient-bound automated PDF editions."""
from collections.abc import Callable
from contextlib import closing, contextmanager
from contextvars import ContextVar
from dataclasses import asdict, dataclass, replace
from datetime import UTC, datetime
from hashlib import sha256
import json
import re

from nico.comprehensive_run_record import (
    FINAL_REPORT_STAGE_ID, REQUESTER_SOURCE_POLICY, SUCCESS_STAGE_STATUSES, validate_comprehensive_run_record,
)
from nico.comprehensive_run_store import (
    _assert_review_history_commitment, _decode_json_object_payload, _decode_run_payload,
)

from .bilingual_seal import RetainedEdition, read_edition, stage_bilingual
from .download_binding import DownloadSnapshot, DownloadUnavailable, Edition, Grant, Principal
from .issuer_worker import _verify_certificate
from .ordinary_issuer_coverage_proof_v1 import (
    _GRANT_PROOF_REQUIRED, _KEY_IN_GRANT, OrdinaryPreparedCoverageProof, ProtectedCoverage,
    protected_coverage, verified_grant_pages,
)
from .pair_retention import check_retention
from .provider_download import RepositoryScope
from .run_identity import is_requester_run_id
from .sealed_readback import SealedPdf

LOCALES = ("en", "es-MX")

# Private, synchronous proof only. Public callers still receive the same
# opaque failure. Never retain an identity, grant or session in the context.
_GRANT_REJECTIONS = ContextVar("requester_grant_rejections", default=None)


def _grant_fingerprint(run, row):
    return sha256(json.dumps([asdict(run), *row], sort_keys=True).encode()).digest()


def _observe_rejection(run, row, gate):
    seen = _GRANT_REJECTIONS.get()
    if seen is not None:
        _GRANT_REJECTIONS.set((*seen, (_grant_fingerprint(run, row), gate, datetime.now(UTC))))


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
_SELECT_RECORD = """SELECT r.payload, h.event_count, h.chain_sha256
                    FROM nico_comprehensive_runs r
                    JOIN nico_comprehensive_review_history_commitments h ON h.run_id=r.run_id
                    WHERE r.run_id=? AND r.revision=? AND r.integrity_sha256=?"""
_SELECT_GRANT = """SELECT state, authority_json, seals_json FROM nico_self_serve_report_grants
                   WHERE run_id=? AND revision=?"""
_PREPARE = """INSERT INTO nico_self_serve_report_grants
              (run_id, revision, state, authority_json, seals_json) VALUES (?,?,'prepared',?,?)"""
_ACTIVATE = """UPDATE nico_self_serve_report_grants SET state='active'
               WHERE run_id=? AND revision=? AND state='prepared'
                 AND authority_json=? AND seals_json=?"""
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
class _ProtectedSource:
    locale: str
    pdf_sha256: str
    tree_sha: str
    coverage: ProtectedCoverage | None
    scores: dict | None = None
    conformance: tuple | None = None


def _source_tree(run, stages):
    acquisition = stages["immutable_repository_snapshot"]
    repository = stages["repository_and_delivery_evidence"]
    if not isinstance(acquisition, dict) or not isinstance(repository, dict):
        raise DownloadUnavailable()
    captured = acquisition["snapshot"]
    tree = captured["tree_sha"]
    if (captured["status"] != "attached" or captured["run_id"] != run.run_id
            or captured["repository"] != run.repository or captured["commit_sha"] != run.commit
            or type(tree) is not str or not re.fullmatch("[0-9a-f]{40}", tree)):
        raise DownloadUnavailable()
    for key in ("complexity_evidence", "repository_evidence"):
        if key in repository:
            evidence = repository[key]
            if (evidence["snapshot_id"] != captured["snapshot_id"]
                    or evidence["run_id"] != run.run_id or evidence["repository"] != run.repository
                    or evidence["snapshot_commit_sha"] != run.commit or evidence["snapshot_tree_sha"] != tree):
                raise DownloadUnavailable()
    return tree


@dataclass(frozen=True)
class _PairGrant:
    state: str
    bindings: dict[str, SealedPdf]
    sources: dict[str, str] | None
    pages: dict
    authority_json: str
    seals_json: str
    scores: dict | None = None
    conformance: tuple | None = None


@dataclass(frozen=True, slots=True, repr=False)
class _ReportWrite:
    """Internal, synchronous handoff to the exact run authority. Never serialized."""

    store: "RequesterReportStore"
    cursor: object
    authorize: Callable[[object], bool]
    valid_until: datetime | None = None


def _source_binding(run, source, seals, sources, proof=None):
    # Bind both source digests to both final seals and the exact protected
    # revision (including its snapshot), requester and installation.
    # Preserve the wire format for existing source-only receipts.
    anchor = dict(locale=source.locale, pdf_sha256=source.pdf_sha256, tree_sha=source.tree_sha)
    body = [REQUESTER_SOURCE_POLICY, asdict(run), anchor, seals, sources]
    if proof is not None:
        body.append(proof)
    return sha256(json.dumps(body, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _validate_sources(source, sources):
    if (not isinstance(sources, dict) or set(sources) != set(LOCALES)
            or any(type(value) is not str or not re.fullmatch("[0-9a-f]{64}", value)
                   for value in sources.values())
            or sources["en"] == sources["es-MX"] or sources[source.locale] != source.pdf_sha256):
        raise DownloadUnavailable()


def _grant_sources(run, source, authority, seals):
    # Unexpected fields on a legacy grant remain for exact authority comparison.
    if source is None:
        return None, {}
    sources = authority.pop("source_pdf_sha256", None)
    _validate_sources(source, sources)
    pages = {}
    proof = None
    if source.coverage is not None:
        if authority.pop(_GRANT_PROOF_REQUIRED, None) is not True:
            raise DownloadUnavailable()
        proof = authority.pop(_KEY_IN_GRANT, None)
        try:
            pages = verified_grant_pages(proof, run, source.coverage, sources, seals)
        except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
            raise DownloadUnavailable() from None
    if authority.pop("source_pair_sha256", None) != _source_binding(run, source, seals, sources, proof):
        raise DownloadUnavailable()
    return sources, pages


def _verify_source(run, edition, *, pilot, pages, scores=None, conformance=None):
    try:
        if not edition.source_pdf_sha256 or edition.binding.sha256_hex == edition.source_pdf_sha256:
            raise DownloadUnavailable()
        _verify_certificate(edition.content, locale=edition.locale, run_id=run.run_id,
                            repository=run.repository, commit_sha=run.commit, pilot=pilot,
                            source_pdf_sha256=edition.source_pdf_sha256,
                            coverage_page=pages[edition.locale] if pages else None, scores=scores,
                            conformance=conformance)
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        raise DownloadUnavailable() from None


def _unique_fields(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise DownloadUnavailable()
    return fields


@dataclass(frozen=True)
class _AuthorizedSnapshot:
    store: "RequesterReportStore"
    run: BoundRun

    def read_active(self, principal, edition):
        return self.store.read_active(principal, edition, expected=self.run)


class PreparationInProgress(RuntimeError):
    """Another issuer holds the exact run's preparation transaction."""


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
    def _transaction(self, *, write=False, issuing=False):
        with closing(self._connect()) as conn, closing(conn.cursor()) as cur:
            if getattr(conn, "autocommit", False) is True:
                raise ValueError("report storage requires transactions")
            try:
                if self.dialect == "sqlite":
                    cur.execute("BEGIN IMMEDIATE" if write else "BEGIN")
                elif not write:
                    cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
                elif issuing and not self.pilot:
                    if cur.connection is not conn or conn.autocommit is not False:
                        raise DownloadUnavailable()
                    # A withdrawal committed during PDF checks must be visible
                    # to the authority's subsequent locking statements.
                    cur.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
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
        # Prepared rows need retry after a crash. Active and revoked rows are final.
        statement = """SELECT r.run_id FROM nico_comprehensive_runs r
                       JOIN nico_comprehensive_intake_reservations i
                         ON i.run_id=r.run_id AND i.accepted_commit_sha=r.commit_sha
                       LEFT JOIN nico_self_serve_report_grants g
                         ON g.run_id=r.run_id AND g.revision=r.revision
                       WHERE i.status='accepted' AND r.status='review_required' AND r.terminal
                         AND r.customer_id=? AND r.project_id=? AND r.commit_sha=COALESCE(?,r.commit_sha) AND r.run_id>?
                         AND r.run_id MATCHES ? AND (g.state IS NULL OR g.state='prepared')
                       ORDER BY r.run_id LIMIT 17"""
        with self._transaction() as cur:
            # Filter the cursor population in SQL, before LIMIT. An unrelated
            # legacy or malformed run must never become the next requester cursor.
            comparison, pattern = (("~", r"^comprun_5251[0-9a-f]{28}$") if self.dialect == "postgres"
                                   else ("GLOB", "comprun_5251" + "[0-9a-f]" * 28))
            cur.execute(statement.replace("MATCHES", comparison).replace("?", self.p), (
                f"github-user-{policy.recipient_actor_id}", f"github-repository-{policy.repository_id}",
                policy.commit_sha, after or "", pattern))
            ids = [row[0] for row in cur.fetchall()]
            candidates = []
            for run_id in ids[:16]:
                try:
                    run = self._bound(cur, run_id)
                except DownloadUnavailable:
                    continue
                if policy.matches(run):
                    candidates.append({"run_id": run_id, "repository": run.repository,
                                       "revision": run.revision, "commit_sha": run.commit})
            return {"runs": candidates, "next_after": ids[15] if len(ids) > 16 else None}

    def _protected_source(self, cur, run, *, score_records=None, lock=False):
        """Read the canonical payload in the grant snapshot, including compressed records."""
        suffix = " FOR SHARE OF h" if lock and self.dialect == "postgres" else ""
        cur.execute((_SELECT_RECORD + suffix).replace("?", self.p), (run.run_id, run.revision, run.integrity))
        row = cur.fetchone()
        if row is None:
            raise DownloadUnavailable()
        try:
            record = _decode_run_payload(row[0])
            _assert_review_history_commitment(
                record, committed_count=row[1], committed_sha256=row[2], allow_append=False,
            )
            identity = record["identity"]
            if (type(record["revision"]) is not int or record["revision"] != run.revision
                    or record["integrity_sha256"] != run.integrity
                    or record["terminal"] is not True or record["status"] != run.status
                    or record["human_review_completed"] is not False
                    or record["client_delivery_allowed"] is not False
                    or identity["run_id"] != run.run_id or identity["commit_sha"] != run.commit
                    or identity["repository"] != run.repository
                    or identity["customer_id"] != f"github-user-{run.actor_id}"
                    or identity["project_id"] != f"github-repository-{run.scope.repository_id}"):
                raise DownloadUnavailable()
            final = record["stage_results"][FINAL_REPORT_STAGE_ID]
            if (not isinstance(final, dict) or FINAL_REPORT_STAGE_ID not in record["completed_stages"]
                    or final.get("status") not in SUCCESS_STAGE_STATUSES):
                raise DownloadUnavailable()
            # The protected publication alone decides whether the pair needs
            # coverage. A missing grant field can never opt a marked run out.
            coverage = protected_coverage(record)
            # A marked projection validates this exact record during readback.
            # Legacy and source-only records still require validation here.
            if coverage is None and validate_comprehensive_run_record(record)["status"] != "valid":
                raise DownloadUnavailable()
            if score_records is not None:
                score_records.append(record)
            # The grant cannot supply or suppress the disclosure. Both locales
            # must agree with this same protected source, even after a retry.
            from nico.ordinary_first_party_policy_v1 import retained_rows

            package = final.get("report_package") or {}
            rows = None if self.pilot else retained_rows(package.get("json", {}))
            if "requester_source_policy" not in final and coverage is None:
                if rows is not None:
                    raise DownloadUnavailable()
                return None
            if coverage is not None and self.pilot:
                raise DownloadUnavailable()
            locale = identity["report_language"]
            if final["requester_source_policy"] != REQUESTER_SOURCE_POLICY or locale not in LOCALES:
                raise DownloadUnavailable()
            pdf_sha = package["pdf_sha256"]
            if type(pdf_sha) is not str or not re.fullmatch("[0-9a-f]{64}", pdf_sha):
                raise DownloadUnavailable()
            return _ProtectedSource(locale, pdf_sha, _source_tree(run, record["stage_results"]), coverage,
                                    conformance=rows)
        except (KeyError, TypeError, AttributeError, ValueError, OverflowError, RecursionError):
            raise DownloadUnavailable() from None

    def _issuer_grant(self, cur, record, recipient, policy=None, *, lock=True):
        if self.pilot and policy is None:
            raise DownloadUnavailable()
        identity = record["identity"]
        run = self._bound(cur, identity.get("run_id"), lock=lock)
        if (run.principal != recipient or (policy is not None and not policy.matches(run))
                or run.status != "review_required" or not run.terminal
                or record.get("status") != run.status or record.get("terminal") is not True
                or record.get("human_review_completed") is not False or record.get("client_delivery_allowed") is not False
                or identity.get("commit_sha") != run.commit or identity.get("repository") != run.repository
                or record.get("revision") != run.revision or record.get("integrity_sha256") != run.integrity):
            raise DownloadUnavailable()
        # Issuer reads of prepared bytes are part of the proposed delivery.
        # Only an already active grant can use historical sealed readback.
        score_records = None if self.pilot else []
        source = self._protected_source(cur, run, score_records=score_records, lock=lock and not self.pilot)
        if source is not None and policy is None:
            raise DownloadUnavailable()
        issuer = self._native_issuer if policy is not None else "legacy"
        grant = self._grant(cur, run, source, lock=lock, expected_issuer=issuer)
        protected = None
        if score_records is not None and (grant is None or grant.state == "prepared"):
            from nico.final_score_delivery_v1 import require_final_seven_controls

            if len(score_records) != 1 or source is None:
                raise DownloadUnavailable()
            protected = score_records[0]
            if (type(record["revision"]) is not int
                    or identity.get("evidence_ledger_id") != protected["identity"]["evidence_ledger_id"]):
                raise DownloadUnavailable()
            scores = require_final_seven_controls(protected)
            source = replace(source, scores=scores)
            if grant is not None:
                grant = replace(grant, scores=scores)
        return run, source, grant, protected

    def _recheck_approval(self, cur, protected, grant, authorize):
        # Last action before commit. All PDF work and any potentially
        # blocking report writes have finished, still invisible to readers.
        if not self.pilot and (grant is None or grant.state == "prepared"):
            from nico.ordinary_delivery_scores import require_current_delivery_approval

            if self.dialect != "postgres" or protected is None or authorize is None:
                raise DownloadUnavailable()
            confirmed = False

            def confirm(locked_cursor):
                nonlocal confirmed
                confirmed = locked_cursor is cur and authorize() is True
                return confirmed

            require_current_delivery_approval(protected, report=_ReportWrite(self, cur, confirm))
            # A successful standalone lookup can never authorize this write.
            if not confirmed:
                raise DownloadUnavailable()
        elif authorize is not None and authorize() is not True:
            raise DownloadUnavailable()
        if grant is not None:
            try:
                check_retention(json.loads(grant.authority_json, object_pairs_hook=_unique_fields))
            except (TypeError, ValueError, OverflowError, RecursionError):
                raise DownloadUnavailable() from None

    def _grant(self, cur, run, source, *, lock=False, expected_issuer=None, revoking=False):
        suffix = " FOR UPDATE" if lock and self.dialect == "postgres" else ""
        cur.execute((_SELECT_GRANT + suffix).replace("?", self.p), (run.run_id, run.revision))
        row = cur.fetchone()
        if row is None:
            return None
        try:
            if (type(row[1]) is not str or type(row[2]) is not str or len(row[2]) > 4096
                    or (not revoking and len(row[1]) > 16384)):
                raise DownloadUnavailable()
            authority = json.loads(row[1], object_pairs_hook=_unique_fields)
            seals = json.loads(row[2], object_pairs_hook=_unique_fields)
            if not isinstance(authority, dict) or not isinstance(seals, dict) or set(seals) != set(LOCALES):
                raise DownloadUnavailable()
            try:
                check_retention(authority)
            except ValueError:
                _observe_rejection(run, row, "retention")
                raise
        except (TypeError, ValueError, OverflowError, RecursionError):
            raise DownloadUnavailable() from None
        # Grants from before native issuance were prepared under the legacy operator.
        issuer = authority.pop("issuer", "legacy")
        allowed = (self._native_issuer,) if self.pilot else (self._native_issuer, "legacy")
        sources, pages = None, {}
        if revoking:
            # Damaged proof must not prevent an authorized withdrawal.
            authority.pop("source_pdf_sha256", None)
            authority.pop("source_pair_sha256", None)
            authority.pop(_GRANT_PROOF_REQUIRED, None)
            authority.pop(_KEY_IN_GRANT, None)
        elif source is not None:
            if issuer != self._native_issuer:
                raise DownloadUnavailable()
            sources, pages = _grant_sources(run, source, authority, seals)
        if (issuer not in allowed
                or expected_issuer is not None and issuer != expected_issuer
                or json.dumps(authority, sort_keys=True) != json.dumps(asdict(run), sort_keys=True)):
            raise DownloadUnavailable()
        if row[0] not in ("prepared", "active"):
            if row[0] == "revoked":
                _observe_rejection(run, row, "revoked")
            raise DownloadUnavailable()
        bindings = {}
        for lang, seal in seals.items():
            if (not isinstance(seal, dict) or set(seal) != {"sha256", "size"}
                    or type(seal["sha256"]) is not str or not re.fullmatch("[0-9a-f]{64}", seal["sha256"])
                    or type(seal["size"]) is not int or not 5 <= seal["size"] <= 16 * 1024 * 1024):
                raise DownloadUnavailable()
            bindings[lang] = SealedPdf(seal["sha256"], seal["size"])
        if bindings["en"].sha256_hex == bindings["es-MX"].sha256_hex:
            raise DownloadUnavailable()
        return _PairGrant(row[0], bindings, sources, pages, row[1], row[2], source.scores if source else None,
                          source.conformance if source else None)

    def _retained(self, cur, run, locale, grant):
        seal = grant.bindings[locale]
        content = read_edition(cur, dialect=self.dialect, run_id=run.run_id, revision=run.revision,
                               locale=locale, expected=seal, lock=grant.state == "prepared" and not self.pilot)
        if content is None:
            raise DownloadUnavailable()
        edition = RetainedEdition(locale, seal, content, grant.sources[locale] if grant.sources is not None else None)
        if grant.sources is not None:
            _verify_source(run, edition, pilot=self.pilot, pages=grant.pages, scores=grant.scores,
                           conformance=grant.conformance)
        return edition

    def prepared_pair(self, *, record, recipient, policy=None, authorize=None):
        with self._transaction(write=True, issuing=True) as cur:
            run, _, grant, protected = self._issuer_grant(cur, record, recipient, policy)
            if not grant:
                return ()
            pair = tuple(self._retained(cur, run, lang, grant) for lang in LOCALES)
            self._recheck_approval(cur, protected, grant, authorize)
            return pair

    def prepare_pair(self, *, record, recipient, editions=None, policy=None, coverage_proof=None,
                     authorize=None, render=None):
        with self._transaction(write=True, issuing=True) as cur:
            if render is not None:
                if editions is not None or coverage_proof is not None:
                    raise DownloadUnavailable()
                # Serialize only this run. Never hold the run or grant row
                # locked across rendering. Rejoin both after rendering.
                if self.dialect == "postgres":
                    cur.execute("SELECT pg_try_advisory_xact_lock(hashtextextended(%s, 0))",
                                ("nico:prepare-pair:" + record["identity"]["run_id"],))
                    if cur.fetchone()[0] is not True:
                        raise PreparationInProgress()
                _, _, previous, _ = self._issuer_grant(cur, record, recipient, policy, lock=False)
                if previous is None:
                    editions, coverage_proof = render()
            run, source, existing, protected = self._issuer_grant(cur, record, recipient, policy)
            if existing:
                editions = tuple(self._retained(cur, run, lang, existing) for lang in LOCALES)
            else:
                if editions is None:
                    raise DownloadUnavailable()
                stage_bilingual(cur, dialect=self.dialect, run_id=run.run_id, revision=run.revision, editions=editions)
            seals = {e.locale: {"sha256": e.binding.sha256_hex, "size": e.binding.size} for e in editions}
            if not existing:
                authority = asdict(run)
                if policy is not None:
                    authority["issuer"] = self._native_issuer
                proof = None
                if source is not None and source.coverage is not None:
                    if type(coverage_proof) is not OrdinaryPreparedCoverageProof:
                        raise DownloadUnavailable()
                    proof = coverage_proof.payload()
                    authority[_GRANT_PROOF_REQUIRED] = True
                    authority[_KEY_IN_GRANT] = proof
                elif coverage_proof is not None:
                    raise DownloadUnavailable()
                if source is not None:
                    sources = {e.locale: e.source_pdf_sha256 for e in editions}
                    authority["source_pdf_sha256"] = sources
                    authority["source_pair_sha256"] = _source_binding(run, source, seals, sources, proof)
                    _, pages = _grant_sources(run, source, dict(authority), seals)
                    for edition in editions:
                        _verify_source(run, edition, pilot=self.pilot, pages=pages, scores=source.scores,
                                       conformance=source.conformance)
                params = (run.run_id, run.revision, json.dumps(authority), json.dumps(seals))
                cur.execute(_PREPARE.replace("?", self.p), params)
                if cur.rowcount != 1:
                    raise DownloadUnavailable()
            self._recheck_approval(cur, protected, existing, authorize)
            return seals

    def activate_pair(self, *, record, recipient, expected, policy=None, authorize=None):
        with self._transaction(write=True, issuing=True) as cur:
            run, _, grant, protected = self._issuer_grant(cur, record, recipient, policy)
            if grant is None or grant.bindings != expected:
                raise DownloadUnavailable()
            for locale in LOCALES:
                self._retained(cur, run, locale, grant)
            if policy is not None and authorize is None:
                raise DownloadUnavailable()
            if grant.state == "prepared":
                cur.execute(_ACTIVATE.replace("?", self.p),
                            (run.run_id, run.revision, grant.authority_json, grant.seals_json))
                if cur.rowcount != 1:
                    raise DownloadUnavailable()
            self._recheck_approval(cur, protected, grant, authorize)

    def read_prepared(self, *, record, recipient, policy, locale, authorize=None):
        with self._transaction(write=True, issuing=True) as cur:
            run, _, grant, protected = self._issuer_grant(cur, record, recipient, policy)
            if grant is None or grant.state != "prepared" or locale not in LOCALES:
                raise DownloadUnavailable()
            if grant.pages or grant.scores is not None or grant.conformance is not None:
                pair = {lang: self._retained(cur, run, lang, grant) for lang in LOCALES}
                edition = pair[locale]
            else:
                edition = self._retained(cur, run, locale, grant)
            self._recheck_approval(cur, protected, grant, authorize)
            return edition

    def revoke_pair(self, *, run_id, revision, policy=None, authorize=None):
        with self._transaction(write=True) as cur:
            if policy is not None:
                run = self._bound(cur, run_id, lock=True)
                if run.revision != revision or not policy.matches(run):
                    raise DownloadUnavailable()
                # NICO may withdraw an exact-scope historical grant without
                # adopting its bytes for preparation or activation.
                if self._grant(cur, run, None, lock=True, revoking=True) is None:
                    return False
                if authorize is None or authorize() is not True:
                    raise DownloadUnavailable()
            cur.execute(_REVOKE.replace("?", self.p), (run_id, revision))
            return cur.rowcount == 1

    def _active_pair(self, cur, run):
        grant = self._grant(cur, run, self._protected_source(cur, run))
        if grant is None or grant.state != "active":
            raise DownloadUnavailable()
        # A broken counterpart invalidates a marked pair in either language.
        editions = {}
        if grant.sources is not None:
            for locale in LOCALES:
                editions[locale] = self._retained(cur, run, locale, grant)
        return grant, editions

    def _confirm_active(self, run, grant):
        # A repeatable-read snapshot cannot see a withdrawal or retention
        # change committed while both PDFs were being checked. Reconfirm
        # the exact grant in a fresh snapshot without rendering or rescoring.
        with self._transaction() as cur:
            if self._bound(cur, run.run_id) != run:
                raise DownloadUnavailable()
            cur.execute(_SELECT_GRANT.replace("?", self.p), (run.run_id, run.revision))
            row = cur.fetchone()
            if row is None or tuple(row) != ("active", grant.authority_json, grant.seals_json):
                raise DownloadUnavailable()
            try:
                check_retention(json.loads(grant.authority_json, object_pairs_hook=_unique_fields))
            except (TypeError, ValueError, OverflowError, RecursionError):
                raise DownloadUnavailable() from None

    def available_locales(self, run, *, buffered_pdf=None):
        if not run.terminal or run.status != "review_required":
            return []
        try:
            with self._transaction() as cur:
                current = self._bound(cur, run.run_id)
                if current != run:
                    return []
                grant, editions = self._active_pair(cur, current)
                # Marked grants already verified both retained editions. For
                # earlier grants, advertise only bytes still matching the seal.
                available = [locale for locale in LOCALES if locale in editions or
                             read_edition(cur, dialect=self.dialect, run_id=current.run_id,
                                          revision=current.revision, locale=locale,
                                          expected=grant.bindings[locale]) is not None]
                if buffered_pdf is not None and (
                        buffered_pdf.locale not in available
                        or grant.bindings[buffered_pdf.locale].sha256_hex != buffered_pdf.sha256):
                    return []
            self._confirm_active(current, grant)
        except DownloadUnavailable:
            return []
        return available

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
                pair, editions = self._active_pair(cur, run)
                artifact = editions.get(edition.locale) or self._retained(cur, run, edition.locale, pair)
                repo = str(run.scope.repository_id)
                grant = Grant(run.principal, edition, repo, run.commit, artifact.binding)
            self._confirm_active(run, pair)
            return DownloadSnapshot(grant, repo, run.commit, True, artifact.content)
        except DownloadUnavailable:
            return None
