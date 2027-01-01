"""Fresh namespace only. No authority to attest, spend locally, or delete."""
from dataclasses import asdict
from functools import partial
from secrets import token_hex
import time

import httpx

from . import receiver_runtime as rx
from .download_binding import DownloadUnavailable
from .github_target import resolve_target
from .issuer_policy import pinned_request_scope
from .report_store import RequesterReportStore, LOCALES
from .requester_reports import RequesterReports
from .report_issuance import _verify_automatic_report


def _require(ok):
    if ok is not True:
        raise DownloadUnavailable()


def _view(run, purpose, **details):
    """Read authoritative current root/head, not an ID-prefix or prefill lookup."""
    _require(rx.enabled())
    req = dict(scope=rx.a._scope(), run=run.run_id, purpose=purpose, challenge=token_hex(32),
               binding=rx.a._digest(rx.root._canonical(asdict(run))), **details)
    raw, signature = rx._PORT.readback(rx.root._canonical(req))
    d = rx.a._verify(rx._READBACK, b"nico.receiver.view.v1", raw, signature)
    expected = dict(req, root=d["root"], head=d["head"], episode=d["episode"],
                    admission=d["admission"], issued=d["issued"], expires=d["expires"],
                    current=True, accepted=True, reconciled_head=True)
    if purpose in ("pair", "approval", "physical_pair", "delivery"):
        deadline = d["deadline_us"]
        _require(type(deadline) is int and time.time_ns()//1000 < deadline
                 and type(d["expires"]) is int and d["expires"]*1000000 <= deadline)
        expected.update(deadline_us=deadline, live_pair=True, disposed=False)
    _require(raw == rx.root._canonical(expected)
             and all(rx.root._hex(d[k]) for k in ("root","head","episode","admission"))
             and type(d["issued"]) is type(d["expires"]) is int
             and d["issued"] <= time.time() < d["expires"] <= d["issued"]+30)
    seed = b"nico.ordinary.run.v2\0" + bytes.fromhex(
        rx.root._GENERATION_SHA256+d["admission"]+d["episode"])
    _require(run.run_id == rx.root.new_requester_run_id(bytes.fromhex(rx.a._digest(seed))))
    return d


def _subject(run, root_id, scores, seals):
    _require(set(seals)==set(LOCALES) and rx.root._hex(scores)
             and seals["en"].sha256_hex != seals["es-MX"].sha256_hex)
    fields = ["nico.pair.v1",root_id,run.revision,run.integrity,scores]
    for lang in LOCALES:
        seal = seals[lang]
        _require(rx.root._hex(seal.sha256_hex) and type(seal.size) is int
                 and 4 < seal.size <= 16777216)
        fields.extend((seal.sha256_hex,seal.size))
    return rx.a._digest("|".join(map(str,fields)).encode("ascii"))


def _consume(view, operation, subject, *, observed_us=0, evidence=None):
    """Independent port registers once under witness + attestor before replying."""
    tx = rx._pair.get()
    nonce = token_hex(32)
    if rx._G_PROFILE is not None:
        _require(tx is not None and tx["operation"]=="activate_pair" and
                 operation=="approve" and not tx["effects"] and time.time()<tx["expires"])
        nonce = rx.pair_hash(["nico.g.approve.v1",tx["link"],view["root"],view["head"],subject])
    request = dict(operation=operation, scope=rx.a._scope(), root=view["root"],
                   subject=subject, head=view["head"], nonce=nonce, observed_us=observed_us)
    if evidence is not None:
        request["evidence"] = evidence
    if tx is not None:
        request["pair_link"] = tx["link"]
    raw, signature, burn, proof = rx._PORT.action(rx.root._canonical(request))
    _, args, expires = rx.a.action_row(raw, signature, burn, proof)
    _require((args[0],args[3],args[4],args[5],args[7],args[8]) ==
             (view["root"],view["head"],operation,subject,nonce,observed_us))
    _require(evidence is None or evidence==args[6])
    rx._observe("action_committed", operation=operation, subject=subject, root=view["root"],
                head=view["head"], nonce=nonce, action=rx.a._digest(raw), witness=args[-1])
    _require(time.time() < min(expires,view["expires"]))
    if tx is not None:
        _require(not tx["effects"] and time.time()<tx["expires"])
        tx.update(root=view["root"],previous=view["head"])
        tx["effects"].append([rx.a._digest(raw),args[-1]])


class GenerationStore(RequesterReportStore):
    def __init__(self, app, connect):
        super().__init__(connect,dialect="postgres",pilot=False)
        self._app = app

    def _bound(self, cur, run_id, **kwargs):
        run = super()._bound(cur,run_id,**kwargs)
        _view(run,"bound")
        return run

    def _scores(self, run):
        from nico.source_function_witness_v1 import STORE_STATE_KEY
        from nico.source_acquisition_truth import _digest
        service = self._app.state.comprehensive_api_controller._service
        record = service.load_capture_diagnostics_record(run.run_id)
        ident = record["identity"]
        _require(ident["run_id"] == run.run_id and ident["commit_sha"] == run.commit
                 and ident["repository"] == run.repository and record["revision"] == run.revision
                 and record["integrity_sha256"] == run.integrity and record["terminal"] is True
                 and run.terminal and record["status"] == run.status == "review_required")
        scores = _verify_automatic_report(record,getattr(self._app.state,STORE_STATE_KEY,None))
        return _digest(["nico.prepared-seven.v1",run.run_id,run.revision,run.integrity,scores])

    def _grant(self, cur, run, *, lock=False, expected_issuer=None, score_pin=None):
        _require(expected_issuer in (None,"nico"))
        grant = super()._grant(cur,run,lock=lock,expected_issuer="nico",score_pin=score_pin)
        if grant:
            scores = self._scores(run)
            _require(score_pin is None or scores == score_pin)
            view = _view(run,"pair_identity")
            pair = _subject(run,view["root"],scores,grant[1])
            _view(run,"pair",subject=pair,state=grant[0],scores=scores)
        return grant

    def prepare_pair(self, **kw):
        _require(kw.get("policy") is not None and rx.root._hex(kw.get("score_pin"))
                 and callable(kw.get("render")))
        if rx._G_PROFILE is not None:
            tx = rx._pair.get()
            _require(tx is not None and tx["operation"]=="prepare_pair" and not tx["effects"])
        return super().prepare_pair(**kw)

    def activate_pair(self, **kw):
        if rx._G_PROFILE is not None:
            tx = rx._pair.get()
            _require(tx is not None and tx["operation"]=="activate_pair" and not tx["effects"])
        policy, pin = kw.get("policy"), kw.get("score_pin")
        _require(policy is not None and rx.root._hex(pin) and callable(kw.get("authorize")))
        with self._transaction() as cur:
            run = self._issuer_run(cur,kw["record"],kw["recipient"],policy,lock=False)
            grant = self._grant(cur,run,score_pin=pin)
            _require(grant is not None and grant[1]==kw["expected"]
                     and grant[2]==kw["printed_sources"] and set(grant[2])==set(LOCALES))
            for lang in LOCALES:
                self._retained(cur,run,lang,grant[1][lang])
        _require(kw["authorize"]() is True)
        pair = _subject(run,_view(run,"pair_identity")["root"],pin,grant[1])
        view = _view(run,"approval",scores=pin,subject=pair)
        _consume(view,"approve",pair)
        # The original locked operation revalidates policy, both drafts and seals.
        return super().activate_pair(**kw)

    def revoke_pair(self, **kw):
        _require(kw.get("policy") is not None and callable(kw.get("authorize")))
        return super().revoke_pair(**kw)

    def confirm_saved_pair(self, receipt):
        """Private operator entry only. No browser or public maintenance route."""
        from datetime import UTC, datetime, timedelta
        from .pair_retention import PhysicalPairReceipt, verified_time
        _require(type(receipt) is PhysicalPairReceipt)
        doc = receipt.model_dump()
        _require(PhysicalPairReceipt.model_validate(doc).model_dump()==doc)
        start = verified_time(receipt.verified_at_utc)
        _require(start <= datetime.now(UTC) < start+timedelta(hours=24))
        observed_us = (start-datetime(1970,1,1,tzinfo=UTC))//timedelta(microseconds=1)
        with self._transaction() as cur:
            run = self._bound(cur,receipt.run_id)
            grant = self._grant(cur,run)
            _require(grant is not None and grant[0]=="active"
                     and set(receipt.editions)==set(LOCALES) and run.actor_id==receipt.actor_id
                     and run.revision==receipt.revision and run.commit==receipt.commit_sha
                     and run.scope.repository_id==receipt.repository_id
                     and run.scope.installation_id==receipt.installation_id
                     and run.scope.app_id==receipt.app_id)
            for lang in LOCALES:
                seal = grant[1][lang]
                _require(receipt.editions[lang].model_dump()==dict(sha256=seal.sha256_hex,size=seal.size))
                self._retained(cur,run,lang,seal)
        scores = self._scores(run)
        evidence = rx.a._digest(rx.root._canonical(doc))
        pair = _subject(run,_view(run,"pair_identity")["root"],scores,grant[1])
        view = _view(run,"physical_pair",evidence=evidence,scores=scores,subject=pair)
        _consume(view,"confirm",pair,
                 observed_us=observed_us,evidence=evidence)
        return {"receipt_sha256":evidence,"expires_at":(start+timedelta(hours=24)).isoformat(),
                "release":False}

    def require_current_delivery(self, run, principal, edition, content):
        super().require_current_delivery(run,principal,edition,content)
        with self._transaction() as cur:
            _require(self._bound(cur,run.run_id)==run)
            grant = self._grant(cur,run)
            _require(grant is not None and grant[0]=="active")
            for lang in LOCALES:
                self._retained(cur,run,lang,grant[1][lang])
            _require(grant[1][edition.locale].sha256_hex==rx.a._digest(content))
        scores = self._scores(run)
        pair = _subject(run,_view(run,"pair_identity")["root"],scores,grant[1])
        view = _view(run,"delivery",locale=edition.locale,scores=scores,subject=pair)
        _consume(view,edition.locale,pair)


class GenerationReports(RequesterReports):
    def _authorized(self, run_id, session):
        run = super()._authorized(run_id,session)
        with self._client() as client:
            target = resolve_target(client,session,app_id=run.scope.app_id,
                                    repository=run.repository,reserved_commit=run.commit)
        _require(target is not None and target.repository==run.repository
                 and target.commit==run.commit and target.standing.actor_id==run.actor_id
                 and target.standing.repository_id==run.scope.repository_id
                 and target.standing.installation_id==run.scope.installation_id
                 and target.standing.app_id==run.scope.app_id)
        return run


def configured_reports(app,connect,*,pilot_scope=None):
    _require(rx.enabled() and pilot_scope is None)
    store = GenerationStore(app,connect)
    store.verify_run_schema()
    store.verify_schema()
    return GenerationReports(store,client_factory=partial(httpx.Client,trust_env=False),
                             delivery_ready=True,pinned_scope=pinned_request_scope(app))
