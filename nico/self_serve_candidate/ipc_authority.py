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
    start = time.time()
    challenge = token_hex(32)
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
    return pin, pos, serial, checkpoint, port


def authorize(epoch, nonce, operation, subject):
    global _active, _failed
    # Serialize IPC spends. Never adopt a resumed process or repeat a lost
    # response. A delayed thread cannot start a spend after its stream timeout.
    until = time.monotonic() + 30
    with _LOCK:
        _need(not _failed and time.monotonic() < until)
        _failed = True
        try:
            _active = _consume(epoch, nonce, operation, subject, _active)
            _need(time.monotonic() < until)
        except Exception:
            raise RuntimeError("ipc_quarantined") from None
        _failed = False
