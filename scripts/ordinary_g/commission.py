"""Private exclusive coordinator. No remote endpoints, credential resolution or grants.

All ports belong to future independently authenticated executions. No port,
storage address, signature key or trust selector comes from the application.
Transport tuple contracts are specified in COMMISSION.md.
"""
from hashlib import sha256
import json
import time

from .catalog import canonical, digest, need
from . import r2_evidence as r

_STORE = _ORIGINALS = _ATTEST = _PG = _D1 = None
_ACTIVE = None  # protected enrollment: digest of exact verified join_active output


# Exact independent public verification pins only. _RECIPIENT binds the
# approved post-drop core channel and boot, independently of the requester.
_READBACK = _PLAN = _RECIPIENT = None
# Separate witness verification key and independent active catalog/lineage pins.
_WITNESS = _PAIR_TARGET = None


def _execution(book):
    # A cold start must also prove the current boot. A stored historical join
    # or a Worker binding string alone may never open an execution.
    _check_target()
    # The two independent originals must join the actual Railway deployment,
    # post-drop recipient, enrollment and PG boot. None come from the request.
    ctx=dict(scope=book.scope,generation=r._GENERATION,active=r._hex(_ACTIVE),
             target=digest(_PAIR_TARGET),recipient=r._hex(_RECIPIENT),
             challenge=r.token_hex(32))
    start=time.monotonic()
    begin=time.time()
    control,observer=_ORIGINALS.execution(canonical(ctx))
    doc=r._signed(observer,r._OBSERVE,"execution")
    until=doc["expires"]
    need(type(until) is int and begin<until<=begin+30)
    ctx.update(expires=until,lease=r._hex(doc["lease"]))
    need(canonical(doc)==canonical(dict(ctx,current_boot=True,exact_catalog=True,
         provider_bound=True,independent=True)))
    book.owner=ctx["lease"]
    book._control(control,"execution-lock",dict(ctx,exclusive=True))
    need(begin<=time.time()<until and 0<=time.monotonic()-start<30)
    return ctx["lease"],until


def _available():
    ports=(_STORE,_ORIGINALS,_ATTEST,_PG,_D1)
    need(all(x is not None for x in ports) and len({id(x) for x in ports})==5)


def _envelope(stage,raw,key):
    # Only attest outputs from the live verifier. No recovered documents.
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    sig=getattr(_ATTEST,stage)(raw)
    need(type(sig) is bytes and len(sig)==64 and canonical(json.loads(raw))==raw)
    domain=b"nico.g.r2.barrier."+stage.encode("ascii")+b".v1\0"
    Ed25519PublicKey.from_public_bytes(key).verify(sig,domain+raw)
    return dict(result=json.loads(raw),signature=sig.hex())


class Execution:
    """One exclusive epoch owner, independent of app, PG and their restore domains."""

    def __init__(self):
        _available()
        self.book=r.Ledger()
        self.book.owner,self.start_until=_execution(self.book)
        self.step="initial"
        self.pair=None

    def _begin(self,*expected):
        previous,self.step=self.step,"busy"
        if previous not in expected or (previous=="initial" and time.time()>=self.start_until):
            self._die()

    def _die(self):
        self.step="dead"
        self.book.abandon()
        raise RuntimeError("G_UNCERTAIN_NEVER_RETRY") from None

    def _end(self,step):
        if self.step!="busy":
            self._die()
        self.step=step

    def resume(self):
        self._begin("initial")
        try:
            ctx=self.book.reconcile(_STORE.ordered_direct_objects())
            current=json.loads(ctx)
            match=_D1.comparePrefix(current.copy())
            need(canonical(match)==canonical(dict(challenge=current["challenge"],
                 d1_chain=current["d1_chain"],checkpoint=current["checkpoint"],
                 admission=False,release=False)))
            result=self.book.resume(*_ORIGINALS.resume(ctx,canonical(match)))
            self._end("ready")
            return result
        except BaseException:
            self._die()

    def reserve(self,intent):
        self._begin("initial","ready")
        try:
            b=self.book
            ctx=b.challenge(intent)
            op=b.intent["operation"]
            if self.pair is not None:
                need(b.sequence and op==b.sequence[0] and time.time()<self.until_pair)
            elif b.redemptions:
                # Only one first intake, then the previously scoped pair operations.
                need(op in r._PAIRS|{r._FIRST,"stop"})
            if op in r._PAIRS|{r._FIRST}:
                _check_target()
                need(b.redemptions==1 and ((b.serial==0 and b.pos==2) if op==r._FIRST
                                           else b.serial>0 and b.intake_stage=="accepted"))
            if op in r._IPC:
                keys=(_READBACK,_PLAN,r._CONTROL,r._OBSERVE,r._READER,r._DECISION,r._WRITER)
                need(all(type(k) is bytes and len(k)==32 and any(k) for k in keys)
                     and len(set(keys))==len(keys))
                r._hex(_RECIPIENT)
            # Control evidence is derived independently from the signed plan.
            put=b.prepare(*_ORIGINALS.prepare(ctx,intent))
            if op in r._IPC or op in ("enroll","roots","tickets","approve"):
                # Before a burn the primary must still be at the prior serial.
                # Enroll, open, first intake and the root reservation all see zero.
                epoch=_pg_epoch()
                need(b.plan["stage"]=="epoch" and b.plan["proof"]==epoch and
                     b.plan["pg"]==_wire("g.projection.1",epoch,b.serial,"epoch",epoch,epoch))
            if self.pair is not None:
                need(b.plan["pair"]==self.pair and b.plan["expires"]<=self.until_pair)
                if op=="roots":
                    need(b.stage_pair==r._FIRST and not self.effects and
                         b.slot_pair==digest([_PAIR_TARGET["epoch"],"roots","only-root"]))
                    self.pending=b.intake_root
                elif op in ("tickets","approve"):
                    # Check the independent signed plan before the *reservation*.
                    # No PG result, burn or future transaction status at this step.
                    raw,sig=_ORIGINALS.pair_plan(canonical(b.plan))
                    self.pending=_projection(b,self.pair,self.effects,raw,sig)
                elif op=="exact-committed":
                    if b.action=="roots":
                        effect=_root_effect(b,*_ORIGINALS.intake_burn(canonical(b.plan)))
                    else:
                        raw,sig,burn,proof,batch=_ORIGINALS.pair_effect(canonical(b.plan))
                        effect=_projection(b,self.pair,self.effects,raw,sig,burn,proof,batch)
                    need(effect[0]==self.pending and digest(effect[:2])==b.plan["effect"])
                    self.effects.append(effect)
                need(time.time()<self.until_pair)
            challenge=b.acknowledge(_STORE.create_once(*put))
            self.pre=b.before_d1(*_STORE.reservation_read(challenge))
            reply=_envelope("reserved",self.pre,r._READER)
            b._fresh()
            self._end("reserved")
            return reply
        except BaseException:
            self._die()

    def finish(self,post,ready_cursor):
        self._begin("reserved")
        try:
            b=self.book
            b._fresh()
            need(type(post) is bytes and 0<len(post)<=1024 and
                 type(ready_cursor) is bytes and 0<len(ready_cursor)<=2048)
            q,c=json.loads(post),json.loads(ready_cursor)
            need(canonical(q)==post and canonical(c)==ready_cursor and
                 set(q)=={"reservation","nonce","d1"} and q["reservation"]==digest(b.reservation))
            for v in q.values():
                r._hex(v)
            # Only the private PG execution can open the configured Hyperdrive client.
            pg=_PG.observe(self.pre,post)
            need(type(pg) is dict and type(pg["expires"]) is int and time.time()<pg["expires"]
                 and canonical(pg)==canonical(dict(pg=b.plan["pg"],post=digest(q),d1=q["d1"],
                 reservation=q["reservation"],read=r._hex(pg["read"]),expires=pg["expires"],
                 evidence_only=True,admission=False,release=False)))
            evidence=_ORIGINALS.observed(self.pre,post,canonical(pg))
            put=b.finish(post,*evidence,c)
            need(b.read==pg["read"] and b.until==min(pg["expires"],b.plan["expires"]))
            ack=b.acknowledge_completion(_STORE.create_once(*put))
            result=b.confirm(*_STORE.completion_read(ack))
            reply=_envelope("observed",result,r._OBSERVE)
            b._fresh()
            need(time.time()<b.until)
            step="claim" if b.plan["operation"] in r._IPC else "ready"
            if self.pair is not None:
                need(time.time()<self.until_pair)
                if not b.sequence:
                    need(b.plan["operation"]=="seal")
                    step="outcome"
            self._end(step)
            return reply
        except BaseException:
            self._die()

    def claim(self,request):
        # Only the execution which completed this exact live IPC position
        # can ask for a consume-once authorization. No path from resume.
        self._begin("claim")
        try:
            b=self.book
            b._fresh()
            need(type(request) is bytes and len(request)<=1024)
            req=json.loads(request)
            expected=dict(ledger=b.scope,completed=b.head,checkpoint=b.checkpoint,
                post=b.post_hash,evidence=b.plan["evidence"],until=b.until,
                challenge=r._hex(req["challenge"]),receipt=r._hex(req["receipt"]))
            need(request==canonical(expected) and time.time()<b.until)
            # Separate control must durably consume and compare the original
            # receipt/decision, reject outstanding prior replies and bind
            # current head/owner. Never infer consumption on a dropped reply.
            proof=_envelope("claim",request,r._CONTROL)
            b._fresh()
            need(time.time()<b.until)
            self.claim_hash=digest([req,proof["signature"]])
            self.receipt=req["receipt"]
            self._end("claimed")
            return proof
        except BaseException:
            self._die()

    def bind_pair(self,raw,sig,opening):
        return self._recipient(raw,sig,opening,True)

    def redeem_open(self,raw,sig,opening):
        return self._recipient(raw,sig,opening,False)

    def _recipient(self,raw,sig,opening,pair):
        """One signed control spend. No customer operation or response replay."""
        self._begin("claimed")
        try:
            from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
            b=self.book
            b._fresh()
            op=b.plan["operation"]
            need((op in r._PAIRS|{r._FIRST} if pair else op=="open") and time.time()<b.until and
                 type(raw) is bytes and 0<len(raw)<=8192 and
                 type(sig) is bytes and len(sig)==64 and
                 sha256(raw).hexdigest()==self.receipt)
            Ed25519PublicKey.from_public_bytes(_READBACK).verify(
                sig,b"nico.ipc.committed.v1\0"+raw)
            receipt=json.loads(raw)
            need(canonical(receipt)==raw and set(receipt)=={"decision","signature","checkpoint"}
                 and receipt["checkpoint"]==b.checkpoint)
            plan=receipt["decision"]
            inner=bytes.fromhex(receipt["signature"])
            need(len(inner)==64 and inner.hex()==receipt["signature"])
            Ed25519PublicKey.from_public_bytes(_PLAN).verify(
                inner,b"nico.ipc.decision.v1\0"+canonical(plan))
            q=plan["request"]
            need(digest(plan)==b.plan["evidence"] and plan["permit"] is True and
                 plan["issued"]==b.plan["issued"] and plan["expires"]==b.plan["expires"]
                 and plan["pos"]==b.pos-1 and plan["serial"]==b.serial and
                 q["kind"]=="ordinary_ipc" and q["operation"]==op and
                 canonical(q["scope"])==canonical(_PAIR_TARGET["scope"]) and q["owner"]==235159333
                 and q["enrollment"]==_PAIR_TARGET["enrollment"]
                 and q["launch"]==_PAIR_TARGET["launch"])
            pin,nonce=r._hex(q["enrollment"]),r._hex(q["nonce"])
            if pair:
                need(b.sequence and
                     q["challenge"]==digest(["nico.g.pair.v1",pin,nonce,op,
                                              r._hex(q["subject"]),r._hex(opening)]))
            else:
                need(plan["pos"]==1 and plan["serial"]==0 and q["subject"]==r._hex(q["launch"])
                     and q["challenge"]==digest(["nico.g.open.v1",pin,nonce,r._hex(opening)]))
            need(b.plan["slot"]==digest(["ipc.slot",pin,nonce if pair else "open"])
                 and b.plan["packet"]==digest(["ipc.challenge",pin,q["challenge"]]))
            issued=digest(["nico.g.issued.v1",self.receipt,sha256(sig).hexdigest()])
            delivery=digest(["nico.g.receive.v1",issued,opening])
            if pair:
                self.pair=digest(["nico.g.link.v1",r._GENERATION,op,issued,b.checkpoint,b.plan["evidence"]])
                self.effects=[]
                self.until_pair=b.until
                doc=dict(scope=b.scope,operation=op,link=self.pair,delivery=delivery,
                         recipient=r._hex(_RECIPIENT),claim=self.claim_hash,completed=b.head,
                         until=b.until,execution=b.owner,challenge=r.token_hex(32))
                original=_ORIGINALS.pair_bind(canonical(doc))
                r._match(original,r._CONTROL,"pair-bind",doc)
                b._fresh()
                need(time.time()<b.until)
                self._end("ready")
                return original
            doc=dict(b._recipient_fields(issued,delivery),completed=b.head,
                     post=b.post_hash,until=b.until,claim=self.claim_hash,
                     execution=b.owner,recipient=r._hex(_RECIPIENT),challenge=r.token_hex(32))
            # Independent control must match its own authenticated recipient
            # ingress and original spend. No plaintext goes to object storage.
            proof=_ORIGINALS.recipient(canonical(doc))
            put=b.redeem(doc,proof)
            request=b.redemption_ack(_STORE.create_once(*put))
            reply=b.redemption_read(*_STORE.redemption_read(request))
            self._end("ready")
            return reply
        except BaseException:
            self._die()

    def intake_outcome(self,request):
        return self._outcome(request,True)

    def pair_outcome(self,request):
        return self._outcome(request,False)

    def _outcome(self,request,first):
        """One live reply after the final immutable seal. Never from resume."""
        self._begin("outcome")
        try:
            b=self.book
            b._fresh()
            need(self.pair is not None and not b.sequence and
                 type(request) is bytes and len(request)<=1024)
            q=dict(scope=b.scope,link=self.pair,effects=[e[:2] for e in self.effects],
                   challenge=r._hex(json.loads(request)["challenge"]))
            if first:
                need(b.stage_pair==r._FIRST and b.intake_stage=="accepted"
                     and len(self.effects)==b.serial>=7 and self.effects[-1][2]==b.intake_tip)
                q.update(root=b.intake_root,tip=b.intake_tip,effects=digest(q["effects"]))
            else:
                need(b.stage_pair in r._PAIRS and
                     len(self.effects)==(1 if b.stage_pair=="prepare_pair" else 2))
            need(request==canonical(q) and time.time()<min(self.until_pair,b.until))
            result=dict(q,checkpoint=b.checkpoint,head=b.head,observations=digest(b.pair_history),
                        disposition="accepted" if first else "committed",delivered=False)
            raw=canonical(result)
            reply=_envelope("intake",raw,r._READER) if first else _envelope("pair",raw,r._READER)
            b._fresh()
            need(time.time()<min(self.until_pair,b.until))
            self.pair=None
            self._end("ready")
            return raw,bytes.fromhex(reply["signature"])
        except BaseException:
            self._die()


def _wire(*fields):
    return sha256("|".join(map(str,fields)).encode("ascii")).hexdigest()


def _pg_epoch():
    gen,edition,catalog,boot,db,ns,runtime=_PAIR_TARGET["scope"]
    return _wire("g.epoch.1",gen,edition,catalog,db,ns,boot,runtime)


def _check_target():
    from uuid import UUID
    t=_PAIR_TARGET
    need(type(t) is dict and set(t)=={"scope","instance","epoch","tables","predecessor",
                                      "deny","editions","grants","railway","launch","enrollment"})
    # Ordered project, environment, service, deployment, replica.
    ids=t["railway"]
    need(type(ids) is list and len(ids)==5 and len(set(ids))==5 and
         all(type(i) is str and str(UUID(i))==i and UUID(i).int for i in ids))
    scope,instance=t["scope"],t["instance"]
    need(type(scope) is list and len(scope)==7 and scope[0]==r._GENERATION and
         type(scope[1]) is str and len(scope[1])==40 and bytes.fromhex(scope[1]).hex()==scope[1]
         and type(instance) is list and len(instance)==6 and instance[:4]==scope[3:]
         and all(type(v) is int and v>0 for v in instance+[t["editions"],t["grants"]])
         and t["editions"]!=t["grants"])
    for value in (t["epoch"],t["deny"],scope[2],t["launch"],t["enrollment"]):
        r._hex(value)
    need(t["predecessor"]=="first" and type(t["tables"]) is dict and
         set(t["tables"])=={_RES,*_RUN,*_ACCOUNT})
    ids=[*t["tables"].values(),t["editions"],t["grants"]]
    need(all(type(x) is int and 0<x<2**32 for x in ids) and len(set(ids))==len(ids))
    need(type(_WITNESS) is bytes and len(_WITNESS)==32 and any(_WITNESS) and
         _WITNESS not in (_READBACK,_PLAN,r._CONTROL,r._OBSERVE,r._READER,r._DECISION,r._WRITER))


def _original(key,domain,raw,signature):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    need(type(raw) is bytes and 0<len(raw)<=4096 and type(signature) is bytes and len(signature)==64)
    Ed25519PublicKey.from_public_bytes(key).verify(signature,domain+b"\0"+raw)
    obj=json.loads(raw)
    need(type(obj) is dict and canonical(obj)==raw)
    return obj


def _root_effect(b,burn,proof):
    # Only the burn travels here. Signed consent is checked by the original
    # registrar and core. The exact committed root must independently match PG.
    p,t=b.plan,_PAIR_TARGET
    w=_original(_WITNESS,b"nico.receiver.spent.v1",burn,proof)
    end=w["expires"]
    rid=r._hex(b.intake_root)
    witness=sha256(burn).hexdigest()
    need(p["stage"]=="root" and p["serial"]==1 and type(end) is int and
         time.time()<end<=time.time()+300 and p["proof"]==witness and p["tip"]==rid
         and burn==canonical(dict(kind="roots",packet=b.packet_pair,spent=True,
             deny_index=t["deny"],counter=1,expires=end,instance=t["instance"])))
    epoch=_pg_epoch()
    need(p["pg"]==_wire("g.projection.1",epoch,1,"root",witness,1,"roots",
                        b.packet_pair,t["deny"],end,rid,"first",rid,rid))
    return [rid,witness,rid]


_RES="nico_comprehensive_intake_reservations"
_RUN=("nico_comprehensive_runs","nico_comprehensive_review_history_commitments",
      "nico_comprehensive_browser_projections")
_ACCOUNT=("customers","projects","authorized_repositories","assessment_runs","audit_log","evidence_items")


def _intake_slots(b,steps):
    # The signed decision commits to an ordered shape derived independently
    # from the exact approved change. No SQL or caller-selected OIDs.
    stage=b.intake_stage
    if stage=="account":
        shape=_ORIGINALS.intake_slots(canonical(b.plan))
        need(type(shape) is list and all(type(row) is list and len(row)==2 and
             row[0] in _ACCOUNT and row[1] in ("INSERT","UPDATE") for row in shape))
    elif stage=="run":
        shape=[[name,"INSERT"] for name in _RUN]
    else:
        need(stage in ("reservation","heartbeat","accepted"))
        shape=[[_RES,"INSERT" if stage=="reservation" else "UPDATE"]]
    need(0<len(steps)==len(shape) and b.shape==digest([stage,shape,steps]))
    return [(_PAIR_TARGET["tables"][name],verb) for name,verb in shape]


def _projection(b,link,effects,raw,signature,burn=None,proof=None,batch=None):
    """Rebuild observe_g's expected primary digest. Only the subsequent
    fresh independent PG comparison can confirm this expectation."""
    _check_target()
    t=_PAIR_TARGET
    p=b.plan
    action=b.action=="approve"
    kind="actions" if action else "tickets"
    before=p["operation"] in ("tickets","approve")
    if before:
        need(burn is proof is batch is None)
    else:
        need(p["operation"]=="exact-committed" and type(batch) is int and batch>0)
        _original(_WITNESS,b"nico.receiver.spent.v1",burn,proof)
    v=_original(_PLAN,b"nico.receiver.action.v1" if action else b"nico.receiver.plan.v1",raw,signature)
    rid=r._hex(v["root"])
    nonce=r._hex(v["nonce"])
    start,end=v["issued"],v["expires"]
    need(rid==b.intake_root and canonical(v["scope"])==canonical(t["scope"]) and
         type(start) is type(end) is int and b.started_pair<=start<=time.time()<end<=start+30)
    if action:
        need(b.stage_pair=="activate_pair" and not effects and v["operation"]=="approve"
             and set(v)==set("scope root issued expires head operation subject evidence nonce observed_us".split())
             and type(v["observed_us"]) is int and v["observed_us"]==0)
        tip=r._hex(v["head"])
        subject=r._hex(v["subject"])
        need(b.slot_pair==digest([t["epoch"],kind,rid,"approve",subject]) and
             tip==b.pair_tip and nonce==digest(["nico.g.approve.v1",link,rid,tip,subject]))
        fields=[tip,"approve",subject,r._hex(v["evidence"]),nonce,0]
        detail=fields+[batch]
    else:
        need(set(v)==set("scope root issued expires xid backend nonce previous replaces steps".split()))
        if before:
            batch=v["xid"]
        prepare=b.stage_pair=="prepare_pair"
        previous=r._hex(v["previous"])
        need(v["replaces"]=="first" and type(v["xid"]) is int and batch==v["xid"]
             and batch>0 and type(v["backend"]) is int and v["backend"]>0
             and b.slot_pair==digest([t["epoch"],kind,rid,previous,"first"]))
        steps=v["steps"]
        need(type(steps) is list and 1<=len(steps)<=32 and len(set(steps))==len(steps))
        if b.stage_pair==r._FIRST:
            need(effects and previous==b.prior_tip==effects[-1][2] and
                 nonce==digest(["nico.g.intake-ticket.v1",link,rid,previous,batch,
                                v["backend"],"first",steps]))
            targets=_intake_slots(b,steps)
        else:
            need(len(effects)==(0 if prepare else 1) and
                 previous==(b.intake_tip if prepare else effects[0][2]))
            targets=([(t["editions"],"INSERT")]*2+[(t["grants"],"INSERT")]
                     if prepare else [(t["grants"],"UPDATE")])
            need(len(steps)==len(targets) and
                 nonce==digest(["nico.g.ticket.v1",link,rid,previous,batch,v["backend"],
                                "first",steps,None if prepare else effects[0][:2]]))
        slots=",".join(f"{i}:{oid}:{operation}:{r._hex(fp)}"
                       for i,((oid,operation),fp) in enumerate(zip(targets,steps),1))
        fields=[batch,v["backend"],nonce,previous,"first",",".join(steps)]
        detail=[*fields[:5],start,end,fields[5],"committed",len(steps),slots]
        tip=nonce
    packet=_wire("nico.rx.bind.v1",kind,*t["scope"],rid,start,end,*fields)
    need(b.packet_pair==packet)
    if before:
        return sha256(raw).hexdigest()
    witness=sha256(burn).hexdigest()
    need(p["proof"]==witness and p["tip"]==tip and
         burn==canonical(dict(kind=kind,packet=packet,spent=True,deny_index=t["deny"],
                              counter=p["serial"],expires=end,instance=t["instance"])))
    epoch=_pg_epoch()
    need(p["pg"]==_wire("g.projection.1",epoch,p["serial"],p["stage"],witness,
                         p["serial"],kind,packet,t["deny"],end,rid,t["predecessor"],tip,*detail))
    return [sha256(raw).hexdigest(),witness,tip]
