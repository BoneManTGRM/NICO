"""Ordinary core, private readback port only. No signing, D1 or role credentials."""
from hashlib import sha256
from secrets import token_hex
from threading import Lock
import time

from . import generation_signin as signin, receiver_runtime as rx, requester_origin as origin
from .requester_split import CORE, read_root, signed
from .requester_wire import OPS

_a = rx.a
_need, _hex, _bytes = _a._need, rx.root._hex, rx.root._canonical
ACCOUNT = "07f4bb66aac7e2cfa26cf2e6c1388520"
WORKER = "3e8e1c47934246ee9705290c7ee7a517"
DATABASE = "61ad6a73-d2dd-42e9-85e3-0cf37386a070"
NS = "9529046194ac44c2af9cb9fe15936559"
SOURCE = "9412e33a5832ad0cdda37e08b5c8dd16f2213617e4bdf9148a91bddccbf0cbd0"
DDL = "6cd43653eda2af4a8c411a271068bf805c050029b594ab58646aa23125633a56"
PROFILE = frozenset(OPS) | {"open", "prepare_pair", "activate_pair"}
PAIR = {"prepare_pair", "activate_pair"}
_LOCK = Lock()
# Independently provisioned public verification material only. Never from a reply.
_G_READER = _G_CONTROL = _G_RECIPIENT = _G_LEDGER = None
_active = None
_failed = False


def _hash(value):
    return sha256(_bytes(value)).hexdigest()


def _binding(epoch):
    epoch.current(CORE)
    _need(rx.enabled())
    doc, launch = signed(epoch.frame)
    _need(launch == epoch.pin and doc["generation"] == rx.root._GENERATION_SHA256
          and doc["edition"] == rx.root._AUTHORIZED_EDITION and doc["owner"] == 235159333)
    keys = (origin._VERIFIER_KEY, signin._OBSERVER_KEY, rx._READBACK, _a._PLAN_AUTHORITY,
            _a._WITNESS_KEY, rx.root._ROOT_AUTHORITY)
    _need(all(type(k) is bytes and len(k) == 32 and any(k) for k in keys)
          and len(set(keys)) == len(keys))
    storage, catalog = signin._receipt(epoch.admission)
    raw = read_root("ipc.json", 4096)
    sig = read_root("ipc.sig", 64)
    e = _a._verify(keys[0], b"nico.ipc.enroll.v1", raw, sig)
    import re
    _need(type(e["version"]) is str and re.fullmatch(
        r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", e["version"]) is not None
        and e["version"] not in ("08a8c511-b743-4850-877d-acacdf7b4f5a","00000000-0000-0000-0000-000000000000"))
    detail = {k:e[k] for k in ("object","epoch","coordinator","root","policy","custody","module")}
    if rx._G_PROFILE is not None:
        _need(e["root"]==_hash(["nico.g.root-authority.v1",keys[5].hex(),_a._scope()]))
    _need(all(_hex(v) for v in detail.values()))
    expected = dict(account=ACCOUNT, worker=WORKER, database=DATABASE, namespace=NS,
                    schema=SOURCE, transport=DDL, version=e["version"], owner=235159333,
                    scope=_a._scope(), instance=list(_a._INSTANCE), launch=epoch.pin,
                    frame=doc["frame"], origin=doc["origin"], issuer=doc["issuer"],
                    storage=storage.hex(), catalog=catalog, keys=[k.hex() for k in keys],
                    issued=doc["issued"], expires=doc["expires"], **detail)
    _need(_bytes(expected) == raw)
    return e, sha256(raw).hexdigest()


def _consume(epoch, nonce, operation, subject, prior):
    _need(operation in PROFILE and _hex(nonce) and _hex(subject))
    e, pin = _binding(epoch)
    _need((prior is None) == (operation == "open"))
    if prior is None:
        _need(subject == epoch.pin)
    else:
        _need(prior[0] == pin)
    if operation=="accept_intake" and rx._G_PROFILE is not None:
        _need(callable(getattr(rx._PORT,"intake_outcome",None)))
    start = time.time()
    fresh = rx._G_PROFILE is not None
    pair = fresh and operation in PAIR | {"accept_intake"}
    opening = token_hex(32)
    challenge = opening
    if fresh:
        _need(((operation == "open" and prior is None) or
               (pair and prior is not None and callable(getattr(rx._PORT, "bind_pair", None))
                and callable(getattr(rx._PORT, "pair_outcome", None)))) and _hex(_G_LEDGER)
              and _hex(_G_RECIPIENT) and callable(getattr(rx._PORT, "redeem_open", None))
              and _G_CONTROL != _G_READER and all(
                  type(k) is bytes and len(k) == 32 and any(k) and k.hex() not in e["keys"]
                  for k in (_G_CONTROL, _G_READER)))
        # Commit before the decision. Only reveal to the separately authenticated
        # redemption channel after BOTH original signatures and cursor verify.
        challenge = (_hash(["nico.g.pair.v1", pin, nonce, operation, subject, opening])
                     if pair else _hash(["nico.g.open.v1", pin, nonce, opening]))
    request = dict(kind="ordinary_ipc", enrollment=pin, launch=epoch.pin, owner=235159333,
                   scope=_a._scope(), operation=operation, subject=subject,
                   nonce=nonce, challenge=challenge)
    # Transport only. A signed operation decision and the *different* committed
    # observer signature must both verify. Never accept the old confirmed flag.
    port = rx._PORT
    _need(prior is None or prior[4] is port)
    raw, sig = port.readback(_bytes(request))
    receipt = _a._verify(rx._READBACK, b"nico.ipc.committed.v1", raw, sig)
    plan = receipt["decision"]
    _need(_hex(receipt["signature"],128))
    _a._verify(_a._PLAN_AUTHORITY, b"nico.ipc.decision.v1", _bytes(plan),
               bytes.fromhex(receipt["signature"]))
    i, x, pos, serial = (plan[k] for k in ("issued","expires","pos","serial"))
    _need(all(type(v) is int for v in (i,x,pos,serial)) and
          e["issued"] <= int(start) <= i <= time.time() < x <= min(i+30,e["expires"])
          and 0 <= pos <= 12236 and 0 <= serial <= 4080)
    scope = _hash(["nico.d1.2",ACCOUNT,NS,DATABASE,SOURCE,"NICO_OBSERVER",WORKER,e["version"],
                   e["object"],e["epoch"],e["coordinator"],e["root"],e["policy"],e["expires"]])
    if prior is None:
        _need(pos == 1 and serial == 0)
    else:
        # Only reserve / decide / seal can advance from ready to ready
        # between IPC spends. A lost intervening IPC response is a stop.
        delta = serial - prior[2]
        _need(delta >= 0 and pos == prior[1] + 1 + 3*delta and
              (delta > 0 or plan["previous"] == prior[3]))
    _need(operation not in PAIR or serial > 0)
    if fresh and operation=="accept_intake":
        _need(pos==2 and serial==0 and prior[1:3]==(1,0) and subject!=epoch.pin)
    detail = {k:plan[k] for k in ("previous","veto","evidence","head","resolution")}
    _need(all(_hex(v) for v in detail.values()))
    expected = dict(request=request, pos=pos, serial=serial, issued=i, expires=x,
                    permit=True, custody=e["custody"], **detail)
    _need(_bytes(plan) == _bytes(expected))
    if not serial:
        _need(plan["head"] == plan["resolution"] == e["epoch"])
    else:
        _need(plan["head"] != e["epoch"] and plan["resolution"] != e["epoch"])
    state = dict(scope=scope, custody=e["custody"], veto=plan["veto"], issued=i,
                 expiresAt=x, pos=pos, previous=plan["previous"], phase="ready", serial=serial,
                 slot=_hash(["ipc.slot",pin,"open" if pos == 1 else nonce]),
                 packet=_hash(["ipc.challenge",pin,challenge]), evidence=_hash(plan),
                 head=plan["head"], resolution=plan["resolution"])
    checkpoint = _hash(state)
    _need(raw == _bytes(dict(decision=plan, signature=receipt["signature"], checkpoint=checkpoint)))
    _need(_binding(epoch)[1] == pin and rx._PORT is port and i <= time.time() < x)
    if fresh:
        # Only a control redemption. Never evidence of a listening socket,
        # application transaction, delivery or client acknowledgement.
        issued = _hash(["nico.g.issued.v1", sha256(raw).hexdigest(), sha256(sig).hexdigest()])
        delivery = _hash(["nico.g.receive.v1", issued, opening])
        import json
        if pair:
            link = _hash(["nico.g.link.v1", rx.root._GENERATION_SHA256, operation,
                          issued, checkpoint, _hash(plan)])
            body, signature = port.bind_pair(raw, sig, opening)
            doc = _a._verify(_G_CONTROL, b"nico.g.r2.evidence.v1\0pair-bind", body, signature)
            extra = {k:doc[k] for k in ("claim","execution","challenge","completed")}
            _need(all(_hex(v) for v in extra.values()) and type(doc["until"]) is int
                  and body == _bytes(dict(extra, scope=_G_LEDGER, operation=operation,
                      link=link, delivery=delivery, recipient=_G_RECIPIENT, until=doc["until"]))
                  and _binding(epoch)[1] == pin and rx._PORT is port
                  and i <= time.time() < doc["until"] <= x)
            return (pin, pos, serial, checkpoint, port), dict(
                operation=operation, link=link, expires=doc["until"], effects=[])
        body, proof, signature = port.redeem_open(raw, sig, opening)
        _need(type(body) is bytes and 0 < len(body) <= 2048)
        record = json.loads(body)
        _need(type(record) is dict and set(record) == {"document", "signature"}
              and _bytes(record) == body and _hex(record["signature"], 128))
        doc = _a._verify(_G_CONTROL, b"nico.g.r2.evidence.v1\0recipient",
                         _bytes(record["document"]), bytes.fromhex(record["signature"]))
        extra = {k:doc[k] for k in ("claim","post","completed","execution","challenge")}
        _need(all(_hex(v) for v in extra.values()) and type(doc["until"]) is int
              and time.time() < doc["until"] <= x)
        fields = dict(scope=_G_LEDGER, generation=rx.root._GENERATION_SHA256,
                      operation="open", position=1, checkpoint=checkpoint,
                      evidence=_hash(plan), issued=issued, delivery=delivery,
                      disposition="redeemed")
        _need(_bytes(doc) == _bytes(dict(fields, recipient=_G_RECIPIENT,
                                         until=doc["until"], **extra)))
        ack = _a._verify(_G_READER, b"nico.g.r2.evidence.v1\0redemption-get", proof, signature)
        prefix = "g/" + rx.root._GENERATION_SHA256 + "/"
        names = "".join(prefix + key + "\n" for key in
                        ("00000.0","00000.1","00001.0","00001.1","00001.2"))
        _need(_hex(ack["head"]) and _hex(ack["challenge"]))
        expected = dict(fields, challenge=ack["challenge"],
                        key=prefix+"00001.2", head=sha256(body).hexdigest(), direct=True,
                        complete=True, count=5, attempt=1,
                        names=sha256(names.encode("ascii")).hexdigest())
        _need(proof == _bytes(expected) and _binding(epoch)[1] == pin
              and rx._PORT is port and i <= time.time() < doc["until"])
    return pin, pos, serial, checkpoint, port


def start_first(epoch, nonce, subject):
    """Only the authenticated core exchange can install this one request context."""
    global _failed
    deadline=time.monotonic()+30
    with _LOCK:
        _need(not _failed and rx._G_PROFILE is not None and _active is not None
              and _active[1:3]==(1,0) and time.monotonic()<deadline)
        _failed=True
        cursor,tx=_consume(epoch,nonce,"accept_intake",subject,_active)
        tx.update(cursor=cursor,epoch=epoch,deadline=deadline)
        return tx


def finish_first(run_id):
    # Called after the original accepted-reservation and exact commit checks,
    # before any background dispatch. Never derive settlement from HTTP.
    tx=rx._first.get()
    pending=rx._current.get()
    _need(tx is not None and pending is not None and pending.run==run_id
          and pending.receipt==tx["root"] and not tx.get("pending") and not tx.get("done")
          and time.time()<tx["expires"] and time.monotonic()<tx["deadline"])
    cursor=tx["cursor"]
    req=dict(scope=_G_LEDGER,link=tx["link"],effects=_hash(tx["effects"]),
             challenge=token_hex(32),root=tx["root"],tip=tx["tip"])
    raw,sig=cursor[4].intake_outcome(_bytes(req))
    doc=_a._verify(_G_READER,b"nico.g.r2.barrier.intake.v1",raw,sig)
    extra={k:doc[k] for k in ("head","checkpoint","observations")}
    _need(all(_hex(v) for v in extra.values()) and
          raw==_bytes(dict(req,**extra,disposition="accepted",delivered=False))
          and _binding(tx["epoch"])[1]==cursor[0] and rx._PORT is cursor[4]
          and time.time()<tx["expires"] and time.monotonic()<tx["deadline"])
    tx.update(done=True,run=run_id)


def check_exchange(tx):
    _need(_failed and tx.get("done") is True and tx["cursor"][0]==_active[0]
          and _active[1:3]==(1,0) and rx._PORT is tx["cursor"][4]
          and time.time()<tx["expires"] and time.monotonic()<tx["deadline"])


def finish_exchange(tx):
    global _active, _failed
    with _LOCK:
        check_exchange(tx)
        _active=tx["cursor"]
        _failed=False


def transact_pair(epoch, nonce, operation, subject, execute):
    """Only the native issuer wraps its own fixed store operation, never the wire."""
    global _active, _failed
    until = time.monotonic() + 30
    with _LOCK:
        _need(not _failed and rx._G_PROFILE is not None and operation in PAIR
              and _active is not None and time.monotonic() < until)
        _failed = True
        try:
            cursor, tx = _consume(epoch, nonce, operation, subject, _active)
            _need(rx._pair.get() is None)
            token = rx._pair.set(tx)
            try:
                result = execute()
            finally:
                rx._pair.reset(token)
            _need(tx.get("committed") is True and len(tx["effects"]) ==
                  (1 if operation == "prepare_pair" else 2))
            req = dict(scope=_G_LEDGER, link=tx["link"], effects=tx["effects"],
                       challenge=token_hex(32))
            raw, signature = cursor[4].pair_outcome(_bytes(req))
            doc = _a._verify(_G_READER, b"nico.g.r2.barrier.pair.v1", raw, signature)
            extra = {k:doc[k] for k in ("head","checkpoint","observations")}
            _need(all(_hex(v) for v in extra.values()) and
                  raw == _bytes(dict(req, **extra, disposition="committed", delivered=False))
                  and _binding(epoch)[1] == cursor[0] and rx._PORT is cursor[4]
                  and time.time() < tx["expires"] and time.monotonic() < until)
            _active = cursor
        except Exception:
            raise RuntimeError("pair_quarantined_never_retry") from None
        _failed = False
        return result


def authorize(epoch, nonce, operation, subject):
    global _active, _failed
    # Serialize IPC spends. Never adopt a resumed process or repeat a lost
    # response. A delayed thread cannot start a spend after its stream timeout.
    until = time.monotonic() + 30
    with _LOCK:
        _need(not _failed and time.monotonic() < until)
        _failed = True
        try:
            _need(rx._G_PROFILE is None or operation == "open")
            _active = _consume(epoch, nonce, operation, subject, _active)
            _need(time.monotonic() < until)
        except Exception:
            raise RuntimeError("ipc_quarantined") from None
        _failed = False
        if rx._G_PROFILE is not None:
            return _active[3]
