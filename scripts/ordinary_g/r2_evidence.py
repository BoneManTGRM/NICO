"""Private G observer-side evidence comparison only. No provider I/O, signing or grant.

Exclusive coordinator. Only a fully evidenced, quiescent prefix may resume.
No recovery API returns a signature, pending request or signing capability.
"""
from hashlib import sha256
import json
from secrets import token_hex
import time

from .catalog import canonical, digest, need

_ACCOUNT = "07f4bb66aac7e2cfa26cf2e6c1388520"
# A separately reviewed enrollment must bind each principal to the real
# execution boundary. These are verification keys, never S3 credentials.
_BUCKET = _GENERATION = _SCOPE = _LOCK = None
_CONTROL = _DECISION = _WRITER = _READER = _OBSERVE = None
_DOMAIN = b"nico.g.r2.evidence.v1\0"
_IPC = frozenset("""open begin_consent begin_oauth bind_callback consume_continuation
    restore_intake accept_intake recover_accept recover_resume recover_progress
    recover_download progress download_en download_es_MX prepare_pair activate_pair""".split())
_FIRST = "accept_intake"
_PAIRS = {"prepare_pair","activate_pair"}
_ACTIONS = {"approve", "en", "es-MX", "confirm", "close", "expire", "abort"}
_END = {"closed", "disposed", "stopped"}


def _hex(s):
    need(type(s) is str and len(s)==64 and all(c in "0123456789abcdef" for c in s)
         and s!="0"*64)
    return s


def _signed(pair, key, label):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    raw, sig = pair
    need(type(raw) is bytes and 0<len(raw)<=4096 and type(sig) is bytes and len(sig)==64)
    Ed25519PublicKey.from_public_bytes(key).verify(sig, _DOMAIN+label.encode()+b"\0"+raw)
    value=json.loads(raw)
    need(type(value) is dict and canonical(value)==raw)
    return value


def _match(pair, key, label, expected):
    need(canonical(_signed(pair,key,label))==canonical(expected))


class Ledger:
    """Not a receiver _PORT. Never let a requester supply any of these proofs."""

    def __init__(self):
        keys=(_CONTROL,_DECISION,_WRITER,_READER,_OBSERVE)
        need(all(type(k) is bytes and len(k)==32 and any(k) for k in keys)
             and len(set(keys))==5)
        need(type(_BUCKET) is str and 3<=len(_BUCKET)<=63
             and all(c in "abcdefghijklmnopqrstuvwxyz0123456789-" for c in _BUCKET)
             and not _BUCKET.startswith("-") and not _BUCKET.endswith("-"))
        self.scope=digest(["nico.g.r2.4",_ACCOUNT,_BUCKET,_hex(_GENERATION),
                           _hex(_SCOPE),_hex(_LOCK),[k.hex() for k in keys]])
        self.head=self.scope
        self.checkpoint=_SCOPE
        self.pos=self.serial=self.redemptions=0
        self.phase="empty"
        self.sequence=[]
        self.stage_pair=None
        self.intake_root=None
        self.intake_tip=None
        self.intake_stage=None
        self.heartbeats=0
        self.pair_tip=None
        self.pair_history=[]
        self.names=sha256()
        self.used={("checkpoint",_SCOPE)}
        self.state="idle"
        self.action=None
        self.d1_chain=digest(["nico.g.d1.prefix.v1",self.scope])
        self.contents=sha256()
        self.cursor=None
        self.owner=None
        self.resumed=None

    def abandon(self):
        # Call on every transport failure, timeout or unknown external outcome.
        self.state="dead"

    def challenge(self, intent):
        prior,self.state=self.state,"dead"
        need(prior=="idle" and self.pos<=12292 and self.phase not in _END)
        self.started=time.monotonic()
        self.wall=time.time()
        if self.resumed is not None:
            need(self.wall<self.resumed[1])
        # Bind a closed, flat proposal from the G observer. It cannot choose
        # the prior R2/D1 heads or replace the independent signed decision.
        need(type(intent) is bytes and 0<len(intent)<=2048)
        i=self.intent=json.loads(intent)
        need(type(i) is dict and canonical(i)==intent and set(i)==set(
             "ledger scope pos prior_cursor operation phase serial nonce slot packet evidence checkpoint issued expires".split()))
        for k in ("ledger","scope","prior_cursor","nonce","slot","packet","evidence","checkpoint"):
            _hex(i[k])
        for k in ("pos","serial","issued","expires"):
            need(type(i[k]) is int and 0<=i[k]<2**53)
        need(i["ledger"]==self.scope and i["scope"]==_SCOPE and i["pos"]==self.pos
             and i["prior_cursor"]==self.checkpoint and i["issued"]<=self.wall<i["expires"]<=i["issued"]+30)
        need(i["operation"] not in _IPC or i["operation"] in _PAIRS|{"open",_FIRST})
        self.ctx=dict(scope=self.scope,intent=digest(i),challenge=token_hex(32),pos=self.pos,
                      previous=self.head,prior_cursor=self.checkpoint)
        self.state="challenged"
        return canonical(self.ctx)

    def _fresh(self):
        now=time.time()
        need(self.wall<=now and self.plan["issued"]<=now<self.plan["expires"]
             and 0<=time.monotonic()-self.started<30)

    def _transition(self,p):
        op,phase,n=p["operation"],self.phase,self.serial
        need(type(op) is str and type(p["serial"]) is int)
        if op=="enroll":
            need(self.pos==0 and phase=="empty")
            result="ready"
        elif op=="stop":
            need(phase!="empty" and phase not in _END)
            result="stopped"
        elif op in _IPC:
            need(phase=="ready" and ((op=="open")== (self.pos==1))
                 and self.pos<=12236 and n<=4080)
            need(n>0 or op not in ("prepare_pair","activate_pair"))
            result="ready"
        elif op in _ACTIONS or op in ("roots","tickets"):
            need(phase in ("ready","abort_only") and self.pos>1 and n<4096)
            need((op=="roots")== (n==0) and (op=="abort")== (phase=="abort_only"))
            need(n<4080 or op in ("confirm","close","expire","abort"))
            self.action=op
            n+=1
            result="pending"
        elif op in ("exact-committed","expired-ticket-aborted-no-effect"):
            need(phase=="pending" and (op=="exact-committed" or self.action=="tickets"))
            self.aborted=op!="exact-committed"
            result="decided"
        elif op=="seal":
            need(phase=="decided")
            result="closed" if self.action=="close" else "abort_only" if self.aborted else "ready"
        else:
            before,result={"freeze":("ready","frozen"),"retired":("frozen","retired"),
                           "due":("retired","due"),"burned":("due","burned"),
                           "disposed":("burned","disposed")}[op]
            need(phase==before and n>0)
            if op=="freeze":
                need(n<4096)
            if op=="due":
                n+=1
        need(p["serial"]==n and n<=4096 and p["phase"]==result)
        # Only new reservations/IPC slots spend a new logical packet.
        if result=="pending" or op in _IPC or op=="due":
            for k in ("slot","packet"):
                need((k,p[k]) not in self.used)
                self.used.add((k,p[k]))
        return result

    def _control(self,proof,step,ctx):
        _match(proof,_CONTROL,step,dict(ctx,execution=_hex(self.owner),lock=_LOCK,account=_ACCOUNT,bucket=_BUCKET,
              entire_bucket=True,indefinite=True,private=True,continuous=True,
              changes_frozen=True,revoked=False))

    def _inventory(self,proof,step,ctx,names,count,head):
        # Reader must consume all pages, reject duplicates, sort ASCII names
        # and hash one LF-terminated key per object. Head is SHA256(GET bytes).
        _match(proof,_READER,step,dict(ctx,complete=True,direct=True,count=count,
               names=names.hexdigest(),head=head,attempt=1))

    def prepare(self,decision,control,inventory):
        """Compare a signed independent plan. Return only the exact conditional input."""
        prior,self.state=self.state,"dead"
        need(prior=="challenged")
        p=self.plan=_signed(decision,_DECISION,"decision")
        self._fresh()
        self._plan(p)
        self.decision_sig=decision[1].hex()
        check=dict(self.bound,owner=_hex(self.owner),exclusive=True)
        if self.resumed is not None:
            lease,until=self.resumed
            need(time.time()<until)
            check.update(lease=lease,until=until)
            self.resumed=None
        self._control(control,"lock-before",check)
        self._inventory(inventory,"before",self.bound,self.names,2*self.pos+self.redemptions,
                        self.head if self.pos else None)
        self._fresh()
        self.state="pending"
        return self.key,self.body,{"If-None-Match":"*"}

    def acknowledge(self,write):
        prior,self.state=self.state,"dead"
        need(prior=="pending")
        self._fresh()
        _match(write,_WRITER,"created",dict(self.bound,method="PUT",condition="*",
               status=200,attempt=1))
        self.after=dict(self.bound,read_challenge=token_hex(32))
        self.state="written"
        return canonical(self.after)

    def before_d1(self,body,inventory,control):
        """Single-use verifier result. Only a protected execution path may convey it."""
        prior,self.state=self.state,"dead"
        need(prior=="written" and type(body) is bytes and body==self.body)
        self._fresh()
        names=self.names.copy()
        names.update(self.key.encode("ascii")+b"\n")
        self._inventory(inventory,"after",self.after,names,2*self.pos+self.redemptions+1,self.bound["body"])
        self._control(control,"lock-after",self.after)
        self._fresh()
        result=self._reserved(names)
        self.state="reserved"
        return result

    def _reserved(self,names):
        self.names_after=names
        self.reservation=dict(intent=self.ctx["intent"],ledger=self.scope,position=self.pos,
            prior=self.head,head=self.bound["body"],decision=self.bound["decision"],pg=self.plan["pg"],
            stage=self.plan["stage"],proof=self.plan["proof"],inventory=names.hexdigest(),lock=_LOCK,challenge=self.after["read_challenge"])
        return canonical(self.reservation)

    def finish(self,post,inventory,control,observation,cursor):
        """Post-CAS challenge, fresh lock, complete head and independent PG/D1 originals."""
        prior,self.state=self.state,"dead"
        need(prior=="reserved" and type(post) is bytes and 0<len(post)<=1024)
        self._fresh()
        q=json.loads(post)
        need(type(q) is dict and canonical(q)==post and set(q)=={"reservation","nonce","d1"})
        need(q["reservation"]==digest(self.reservation)
             and _hex(q["nonce"]) not in (self.plan["nonce"],self.after["read_challenge"]))
        self._post(q)
        p=self.plan
        ctx=dict(self.after,post=digest(q))
        self._inventory(inventory,"final-head",ctx,self.names_after,2*self.pos+self.redemptions+1,self.bound["body"])
        self._control(control,"final-lock",ctx)
        self._observed(q,observation,cursor)
        self._fresh()
        self.complete_body=canonical(dict(plan=p,decision=self.decision_sig,post=q,
            read_challenge=self.after["read_challenge"],read=self.read,until=self.until,
            observed=observation[1].hex(),cursor=cursor))
        self._completion_binding()
        self.state="completing"
        return self.complete_key,self.complete_body,{"If-None-Match":"*"}

    def _pair_order(self,p):
        op=p["operation"]
        if self.sequence:
            need(op==self.sequence.pop(0) and p["issued"]>=self.started_pair
                 and p["expires"]<=self.limit_pair)
            link=_hex(p["pair"])
            if self.pair_link is None:
                issued=_hex(p["authorization"])
                need(("authorization",issued) not in self.used)
                self.used.add(("authorization",issued))
                self.pair_link=digest(["nico.g.link.v1",_GENERATION,self.stage_pair,
                                       issued,self.checkpoint,self.pair_evidence])
            need(link==self.pair_link)
            if op in ("roots","tickets","approve"):
                if self.stage_pair==_FIRST:
                    stage=p["intake"]
                    if op=="roots":
                        need(stage=="root" and self.serial==0 and self.intake_root is None)
                        self.intake_root=_hex(p["rid"])
                    else:
                        need(op=="tickets" and self.intake_root is not None)
                        if self.intake_stage=="root":
                            need(stage=="reservation")
                        elif self.intake_stage=="run":
                            need(stage=="accepted")
                        else:
                            need(self.intake_stage in ("reservation","heartbeat","account")
                                 and stage in ("heartbeat","account","run"))
                    if stage=="heartbeat":
                        self.heartbeats+=1
                    if stage in ("account","run"):
                        # Original public intake renews before capture, after
                        # capture and again before controller.start.
                        need(self.heartbeats>=3)
                    self.intake_stage=stage
                    self.prior_tip=self.intake_tip
                need(p["stage"]=="epoch")
                self.packet_pair=p["packet"]
                self.slot_pair=p["slot"]
            elif op=="exact-committed":
                self.pair_observation=[p["stage"],p["proof"],p["pg"]]
                self.pair_history.append([link,p["operation"],p["serial"],self.packet_pair,
                    _hex(p["effect"]),*self.pair_observation,_hex(p["tip"])])
                if self.stage_pair==_FIRST:
                    if self.action=="roots":
                        need(p["tip"]==self.intake_root and self.intake_tip is None)
                    else:
                        need(self.action=="tickets" and p["tip"]!=self.intake_tip)
                    self.intake_tip=p["tip"]
                elif self.action=="tickets":
                    self.pair_tip=p["tip"]
                else:
                    need(self.action=="approve" and p["tip"]==self.pair_tip)
            else:
                need(op=="seal" and [p["stage"],p["proof"],p["pg"]]==self.pair_observation)
                if self.stage_pair==_FIRST and self.intake_stage!="accepted":
                    self.sequence=["tickets","exact-committed","seal"]
            return
        if op==_FIRST:
            need(self.pos==2 and self.redemptions==1 and self.serial==0 and
                 self.stage_pair is None and p["stage"]=="epoch")
            self.stage_pair=op
            self.pair_evidence=p["evidence"]
            self.started_pair,self.limit_pair=p["issued"],p["expires"]
            self.sequence=["roots","exact-committed","seal"]
            self.pair_link=None
        elif op in _PAIRS:
            prepare=op=="prepare_pair"
            need(self.redemptions==1 and p["stage"]=="epoch" and
                 self.intake_stage=="accepted" and self.stage_pair==(_FIRST if prepare else "prepare_pair") and
                 self.pos+(3 if prepare else 6)<=12236 and
                 self.serial+(1 if prepare else 2)<=4080)
            self.stage_pair=op
            self.pair_evidence=p["evidence"]
            self.started_pair,self.limit_pair=p["issued"],p["expires"]
            self.sequence=([] if prepare else ["approve","exact-committed","seal"])+[
                "tickets","exact-committed","seal"]
            self.pair_link=None
        elif self.stage_pair is not None:
            need(op=="stop")
        elif self.redemptions:
            # No live or historical bare prerequisite chain can skip the signed intake.
            need(op=="stop")

    def _plan(self,p):
        need(self.pos<=12292 and self.phase not in _END)
        fields="operation phase serial nonce slot packet evidence checkpoint issued expires".split()
        extra={"pair"} if self.sequence else set()
        if self.sequence and self.stage_pair==_FIRST and p["operation"] in ("roots","tickets"):
            extra.add("intake")
            if p["operation"]=="roots":
                extra.add("rid")
            else:
                extra.add("shape")
                self.shape=_hex(p["shape"])
        if self.sequence and self.pair_link is None:
            extra.add("authorization")
        if self.sequence and p["operation"]=="exact-committed":
            extra.update(("effect","tip"))
        need(set(p)==set(self.ctx).union(fields,{"pg","stage","proof"},extra))
        _hex(p["proof"])
        stage=p["stage"]
        op=p["operation"]
        need(stage in ("epoch","root","ticket","committed","aborted","action"))
        if op=="exact-committed":
            need(stage=={"roots":"root","tickets":"committed"}.get(self.action,"action"))
        elif op=="expired-ticket-aborted-no-effect":
            need(stage=="aborted")
        elif op=="disposed":
            need(stage=="action")
        elif op in ("enroll","open","roots"):
            need(stage=="epoch")
        # The independent planner must bind each selector to the exact
        # corresponding original. A fresh proposal cannot assert an outcome.
        _hex(p["pg"])  # approved commitment to the required committed PG projection
        need(canonical({k:p[k] for k in self.ctx})==canonical(self.ctx))
        need(canonical([p[k] for k in fields])==canonical([self.intent[k] for k in fields]))
        for key in ("nonce","slot","packet","evidence","checkpoint"):
            _hex(p[key])
        need(type(p["issued"]) is type(p["expires"]) is int
             and p["issued"]<p["expires"]<=p["issued"]+30)

        for field in ("nonce","checkpoint"):
            need((field,p[field]) not in self.used)
            self.used.add((field,p[field]))
        need(op not in _IPC or op in _PAIRS|{"open",_FIRST})
        if self.pos==1:
            need(op in ("open","stop"))
        self._pair_order(p)
        self._transition(p)
        self.key=f"g/{_GENERATION}/{self.pos:05d}.0"
        # Fixed 256 bytes. No identifiers, locator, timestamp, payload or signature.
        self.body=b"".join(bytes.fromhex(digest(["nico.g.r2.field.v1",self.scope,k,v]))
            for k,v in enumerate((self.scope,self.head,[self.pos,p["serial"]],
               p["operation"],p["nonce"],p["packet"],p["checkpoint"],digest(p))))
        self.bound=dict(self.ctx,decision=digest(p),key=self.key,body=sha256(self.body).hexdigest())

    def _post(self,q):
        p=self.plan
        # Null D1 columns are represented by checkpoint in the plan only.
        has_slot=p["phase"] in ("pending","due") or p["operation"] in _IPC
        fields=[self.pos,self.checkpoint,p["checkpoint"],p["phase"],p["serial"],
                p["slot"] if has_slot else None,p["packet"] if has_slot else None,p["evidence"]]
        need(q["d1"]==digest(fields))
        self.post_hash=digest(q)
        self.d1=digest(fields)
        self.d1_chain=digest([self.d1_chain,self.d1])

    def _expected(self,q,read,until):
        p=self.plan
        return dict(self.after,post=digest(q),checkpoint=p["checkpoint"],transition=p["operation"],
             evidence=p["evidence"],phase=p["phase"],serial=p["serial"],d1=self.d1,
             pg=p["pg"],read=_hex(read),until=until,current=True)

    def _observed(self,q,observation,cursor):
        observed=_signed(observation,_OBSERVE,"observed")
        self.read,self.until=observed["read"],observed["until"]
        need(type(self.until) is int and self.plan["issued"]<=time.time()<self.until<=self.plan["expires"])
        need(canonical(observed)==canonical(self._expected(q,self.read,self.until)))
        self._cursor(cursor)

    def _cursor(self,c):
        # Only ready is resumable. Its state has two additional commitments
        # and optionally the literal null ticket of a successful seal.
        p=self.plan
        if p["phase"]!="ready":
            need(c is None)
            self.cursor=None
            return
        need(type(c) is dict)
        extra={"ticket"} if p["operation"]=="seal" else set()
        need(set(c)==set("scope custody veto issued expiresAt pos previous evidence slot packet phase serial head resolution checkpoint".split())|extra)
        need(c.get("ticket") is None)
        for k in ("head","resolution","custody","veto"):
            _hex(c[k])
        need(c["checkpoint"]==p["checkpoint"]==digest({k:v for k,v in c.items() if k!="checkpoint"}))
        fields=[c[k] for k in ("pos","previous","checkpoint","phase","serial","slot","packet","evidence")]
        need(digest(fields)==self.d1 and c["scope"]==_SCOPE and
             type(c["issued"]) is type(c["expiresAt"]) is int and
             c["issued"]==p["issued"] and c["expiresAt"]==p["expires"])
        self.cursor=c.copy()

    def _completion_binding(self):
        need(len(self.complete_body)<=4096)
        self.complete_key=self.key[:-1]+"1"
        self.done=dict(scope=self.scope,pos=self.pos,reserved=self.bound["body"],
            key=self.complete_key,body=sha256(self.complete_body).hexdigest(),d1_chain=self.d1_chain)

    def acknowledge_completion(self,write):
        prior,self.state=self.state,"dead"
        need(prior=="completing")
        self._fresh()
        _match(write,_WRITER,"completed",dict(self.done,method="PUT",condition="*",status=200,attempt=1))
        self.get=dict(self.done,challenge=token_hex(32))
        self.state="completing-read"
        return canonical(self.get)

    def _advance(self):
        self.names=self.names_after.copy()
        self.names.update(self.complete_key.encode("ascii")+b"\n")
        for item in (self.bound,self.done):
            self.contents.update(canonical([item["key"],item["body"]])+b"\n")
        p=self.plan
        self.head,self.phase=self.done["body"],p["phase"]
        self.checkpoint,self.serial=p["checkpoint"],p["serial"]
        self.pos+=1

    def confirm(self,body,inventory,control):
        prior,self.state=self.state,"dead"
        need(prior=="completing-read" and type(body) is bytes and body==self.complete_body)
        self._advance()
        self._inventory(inventory,"completion-get",self.get,self.names,2*self.pos+self.redemptions,self.head)
        self._control(control,"completion-lock",self.get)
        self._fresh()
        need(time.time()<self.until)
        self.state="recipient" if self.plan["operation"]=="open" else "idle"
        return canonical(dict(post=self.post_hash,head=self.bound["body"],completed=self.head,
             checkpoint=self.checkpoint,d1=self.d1,pg=self.plan["pg"],read=self.read,until=self.until,
             evidence_only=True,admission=False,release=False))

    def _recipient_fields(self,issued,delivery):
        need(self.plan["operation"]=="open" and self.pos==2 and self.redemptions==0)
        return dict(scope=self.scope,generation=_GENERATION,operation="open",position=1,
                    checkpoint=self.checkpoint,evidence=self.plan["evidence"],
                    issued=_hex(issued),delivery=_hex(delivery),disposition="redeemed")

    def _recipient_record(self,key,body):
        # A separately authenticated channel witness binds the actual recipient
        # to the live signing claim. The locked conditional create is the spend.
        need(key==self.key[:-1]+"2" and type(body) is bytes and 0<len(body)<=2048)
        record=json.loads(body)
        need(canonical(record)==body and set(record)=={"document","signature"})
        doc=record["document"]
        sig=record["signature"]
        need(type(sig) is str and len(sig)==128 and bytes.fromhex(sig).hex()==sig)
        fields=self._recipient_fields(doc["issued"],doc["delivery"])
        expected=dict(fields,completed=self.head,post=self.post_hash,until=self.until,
                      claim=_hex(doc["claim"]),execution=_hex(doc["execution"]),
                      recipient=_hex(doc["recipient"]),challenge=_hex(doc["challenge"]))
        _match((canonical(doc),bytes.fromhex(sig)),_CONTROL,"recipient",expected)
        self.recipient=dict(fields,key=key)
        self.recipient_body=body

    def redeem(self,doc,proof):
        prior,self.state=self.state,"dead"
        need(prior=="recipient" and time.time()<self.until)
        self._fresh()
        raw,sig=proof
        need(raw==canonical(doc) and type(sig) is bytes and doc["execution"]==self.owner)
        key=self.key[:-1]+"2"
        self._recipient_record(key,canonical(dict(document=doc,signature=sig.hex())))
        self.state="redeeming"
        return key,self.recipient_body,{"If-None-Match":"*"}

    def _include_recipient(self):
        key=self.recipient["key"]
        self.names.update(key.encode("ascii")+b"\n")
        self.head=sha256(self.recipient_body).hexdigest()
        self.contents.update(canonical([key,self.head])+b"\n")
        self.redemptions+=1
        self.redeemed=dict(self.recipient,head=self.head)

    def redemption_ack(self,write):
        prior,self.state=self.state,"dead"
        need(prior=="redeeming")
        self._fresh()
        self._include_recipient()
        _match(write,_WRITER,"redeemed",dict(self.recipient,head=self.head,
               method="PUT",condition="*",status=200,attempt=1))
        self.fetch=dict(self.recipient,challenge=token_hex(32))
        self.state="redeeming-read"
        return canonical(self.fetch)

    def redemption_read(self,body,inventory,control):
        prior,self.state=self.state,"dead"
        need(prior=="redeeming-read" and type(body) is bytes and body==self.recipient_body)
        raw,sig=inventory
        self._inventory((raw,sig),"redemption-get",self.fetch,self.names,
                        2*self.pos+self.redemptions,self.head)
        self._control(control,"redemption-lock",dict(self.fetch,head=self.head))
        self._fresh()
        need(time.time()<self.until)
        self.state="idle"
        return body,raw,sig

    def _historical_pair(self,left,right):
        # Historical evidence verifies continuity only. No live admission method
        # or new signature is invoked while rebuilding a prefix.
        k0,b0=left
        k1,b1=right
        need(type(b0) is bytes and len(b0)==256 and type(b1) is bytes and 0<len(b1)<=4096)
        record=json.loads(b1)
        need(type(record) is dict and canonical(record)==b1 and set(record)==set(
             "plan decision post read_challenge read until observed cursor".split()))
        def sig(field):
            s=record[field]
            need(type(s) is str and len(s)==128 and bytes.fromhex(s).hex()==s)
            return bytes.fromhex(s)
        p=self.plan=_signed((canonical(record["plan"]),sig("decision")),_DECISION,"decision")
        fields="operation phase serial nonce slot packet evidence checkpoint issued expires".split()
        self.intent=dict(ledger=self.scope,scope=_SCOPE,pos=self.pos,prior_cursor=self.checkpoint,
                         **{k:p[k] for k in fields})
        self.ctx=dict(scope=self.scope,intent=digest(self.intent),challenge=_hex(p["challenge"]),
                      pos=self.pos,previous=self.head,prior_cursor=self.checkpoint)
        self._plan(p)
        need(self.key==k0 and b0==self.body and 0<=p["issued"]<=time.time())
        self.after=dict(self.bound,read_challenge=_hex(record["read_challenge"]))
        names=self.names.copy()
        names.update(k0.encode("ascii")+b"\n")
        self._reserved(names)
        q=record["post"]
        need(type(q) is dict and set(q)=={"reservation","nonce","d1"}
             and q["reservation"]==digest(self.reservation)
             and _hex(q["nonce"]) not in (p["nonce"],self.after["read_challenge"]))
        self._post(q)
        need(type(record["until"]) is int and p["issued"]<record["until"]<=p["expires"])
        self.until=record["until"]
        doc=self._expected(q,record["read"],self.until)
        _match((canonical(doc),sig("observed")),_OBSERVE,"observed",doc)
        self._cursor(record["cursor"])
        self.complete_body=b1
        self._completion_binding()
        need(k1==self.complete_key)
        self._advance()

    def reconcile(self,objects):
        """Stream all direct ordered GETs, including the mandatory open spend.
        This untrusted replay produces only a request for independent proof.
        """
        prior,self.state=self.state,"dead"
        need(prior=="idle" and self.pos==0)
        stream=iter(objects)
        for left in stream:
            right=next(stream,None)
            need(right is not None)
            self._historical_pair(left,right)
            if self.plan["operation"]=="open":
                key,body=next(stream)
                self._recipient_record(key,body)
                self._include_recipient()
        need(0<self.pos<=12292 and self.phase=="ready" and self.cursor is not None and not self.sequence)
        self.started=time.monotonic()
        self.wall=time.time()
        self.resume_ctx=dict(scope=self.scope,owner=_hex(self.owner),challenge=token_hex(32),count=2*self.pos+self.redemptions,
            position=self.pos-1,head=self.head,checkpoint=self.checkpoint,
            d1_chain=self.d1_chain,d1=self.d1,records=self.contents.hexdigest(),
            names=self.names.hexdigest(),lock=_LOCK,
            redemption=self.redeemed if self.redemptions else None, pairs=digest(self.pair_history))
        self.state="reconciling"
        return canonical(self.resume_ctx)

    def resume(self,reader,control,observer):
        """Only a new exclusive execution may continue at the NEXT position.
        A matching list or a local 'ready' checkpoint alone is insufficient.
        """
        prior,self.state=self.state,"dead"
        need(prior=="reconciling")
        ctx=self.resume_ctx
        _match(reader,_READER,"prefix",dict(ctx,all_objects=True,complete=True,
                                           direct=True,attempt=1))
        witness=_signed(observer,_OBSERVE,"quiescent")
        lease=_hex(witness["lease"])
        until=witness["expires"]
        need(type(until) is int and self.wall<until<=self.wall+30)
        bound=dict(ctx,lease=lease,expires=until)
        self._control(control,"resume-lock",dict(bound,exclusive=True,previous_stopped=True,
                      generation_current=True,no_unresolved_reply=True))
        need(canonical(witness)==canonical(dict(bound,primary_d1_exact=True,
             pg_current=True,receiver_current=True,all_settled=True,no_inflight=True,
             no_pending_signature=True,no_restore=True,revoked=False)))
        need(self.wall<=time.time()<until and 0<=time.monotonic()-self.started<30)
        self.resumed=(lease,until)
        self.state="idle"
        return canonical(dict(cursor=self.cursor,next_position=self.pos,head=self.head,
                              lease=lease,admission=False,release=False))
