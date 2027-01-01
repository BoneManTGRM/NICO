"""Commissioning-only protocol. No mount, signer, DSN, credential or retry.

Run in the independent attestor boundary only. Never expose a signing or DB
capability to a requester or worker. Witness persistence precedes this code.
"""
from hashlib import sha256
import json
import time

from . import partition_root as root

_WITNESS_KEY = None
_PLAN_AUTHORITY = None
# Independently enrolled exact server identity, never hydrated from a request.
# (boot_us, db_oid, generation_schema_oid, runtime_oid, attestor_oid, witness_oid)
_INSTANCE = None
_PEERS = None  # ordered exact (attestor, witness) PG SYSTEM_USER readbacks
_DENY_INDEX = None
_SOCKET = None  # SHA256(compact JSON [absolute socket directory, port, dbname])
_ROLE = ("nico_receiver_attestor_1953", "nico_receiver_witness_1953")


def _need(condition):
    if condition is not True:
        raise ValueError("receiver_admission_denied")


def _digest(raw):
    return sha256(raw).hexdigest()


def _enrolled():
    keys = (_WITNESS_KEY, _PLAN_AUTHORITY, root._ROOT_AUTHORITY)
    _need(all(type(k) is bytes and len(k) == 32 for k in keys) and len(set(keys)) == 3)
    _need(type(_INSTANCE) is tuple and len(_INSTANCE) == 6
          and all(type(i) is int and i > 0 for i in _INSTANCE)
          and len(set(_INSTANCE[-3:])) == 3 and root._hex(_SOCKET) and root._hex(_DENY_INDEX))
    _need(type(_PEERS) is tuple and len(_PEERS) == 2 and len(set(_PEERS)) == 2
          and all(type(p) is str and p.startswith("peer:") and p != "peer:postgres"
                  for p in _PEERS))
    _need(root._hex(root._GENERATION_SHA256) and root._hex(root._CATALOG_SHA256)
          and root._hex(root._AUTHORIZED_EDITION, 40))


def _verify(key, domain, raw, signature):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    _enrolled()
    _need(type(raw) is bytes and len(raw) <= 8192 and type(signature) is bytes)
    Ed25519PublicKey.from_public_bytes(key).verify(signature, domain + b"\0" + raw)
    value = json.loads(raw)
    _need(type(value) is dict and raw == root._canonical(value))
    return value


def _scope():
    return [root._GENERATION_SHA256, root._AUTHORIZED_EDITION, root._CATALOG_SHA256,
            *_INSTANCE[:4]]


def _validate_burn(kind, fields, raw, signature):
    doc = _verify(_WITNESS_KEY, b"nico.receiver.spent.v1", raw, signature)
    wire = "|".join(map(str, ["nico.rx.bind.v1", kind, *_scope(), *fields])).encode("ascii")
    _need(doc == {"kind": kind, "packet": _digest(wire), "spent": True,
                  "deny_index": doc["deny_index"], "counter": doc["counter"],
                  "expires": fields[2], "instance": list(_INSTANCE)})
    _need(doc["deny_index"] == _DENY_INDEX and type(doc["counter"]) is int and doc["counter"] > 0
          and type(doc["expires"]) is int and doc["expires"] > time.time()
          and all(type(i) is int for i in doc["instance"]))
    return _digest(raw)


def _reservation(packet, standing, normalized, *, automatic):
    # Same serialization as comprehensive_api_routes._public_intake_request_sha256.
    # The issuer must independently construct the normalized payload, not accept
    # a browser's or runtime's claimed requester_binding.
    binding = dict(actor_id=standing.actor_id, app_id=standing.app_id,
                   installation_id=standing.installation_id, repository_id=standing.repository_id,
                   source_commit=packet["commit"], request_sha256=packet["intent"])
    # inspect_root already recomputed the signed intent with this exact
    # mode. Root v2 has no standalone automatic field.
    _need(type(automatic) is bool)
    if automatic:
        binding["automatic_report"] = True
    _need(root._canonical(normalized["requester_binding"]) == root._canonical(binding)
          and normalized["provider"] == "github" and normalized["run_id"] == packet["run_id"]
          and normalized["report_language"] == packet["locale"]
          and normalized["expected_commit_sha"] == packet["commit"]
          and normalized["project_id"] == f"github-repository-{standing.repository_id}"
          and normalized["customer_id"] == f"github-user-{standing.actor_id}")
    return "sha256:" + _digest(json.dumps(normalized, ensure_ascii=False, sort_keys=True,
                                          separators=(",", ":"), allow_nan=False).encode())


def _verified_roots(raw, signature, context):
    # Snapshot the caller's independently authenticated values once.
    context = dict(context)
    normalized = context.pop("normalized")
    summary = root.inspect_root(raw, signature, **context)
    standing = context["standing"]
    packet = json.loads(raw)
    request_hash = _reservation(packet, standing, normalized, automatic=context["automatic"])
    repo_hash = _digest(normalized["repository"].encode("utf-8"))
    values = (summary["root_sha256"], packet["issued"], packet["expires"],
              packet["admission"], packet["challenge"], packet["session"], packet["run_id"],
              standing.actor_id, standing.app_id, standing.installation_id, standing.repository_id,
              repo_hash, packet["commit"], packet["intent"], request_hash, packet["locale"],
              str(context["automatic"]).lower(), packet["episode"], packet["predecessor"])
    return values


def _root_row(raw, signature, burn, proof, context):
    values = _verified_roots(raw, signature, context)
    packet = json.loads(raw)
    witness = _validate_burn("roots", values, burn, proof)
    return ("""INSERT INTO nico_rx.roots
      (root,issued,expires,admission,challenge,session_digest,run_id,actor,app,installation,
       repository,repo_hash,revision,intent,request_hash,locale,automatic,episode,predecessor,generation,edition,catalog,witness)
      VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s::boolean,%s,%s,%s,%s,%s,%s)""",
            (*values, *_scope()[:3], witness), packet["expires"])


def _verified_tickets(raw, signature):
    p = _verify(_PLAN_AUTHORITY, b"nico.receiver.plan.v1", raw, signature)
    _need(set(p) == {"scope", "root", "issued", "expires", "xid", "backend",
                     "nonce", "previous", "steps", "replaces"})
    _need(root._canonical(p["scope"]) == root._canonical(_scope())
          and all(root._hex(p[k]) for k in ("root", "nonce", "previous"))
          and (p["replaces"] == "first" or root._hex(p["replaces"]))
          and p["nonce"] not in (p["previous"], p["root"], p["replaces"])
          and type(p["steps"]) is list and 1 <= len(p["steps"]) <= 32
          and all(root._hex(h) for h in p["steps"])
          and all(type(p[k]) is int and p[k] > 0 for k in ("backend", "issued", "expires", "xid"))
          and p["issued"] <= time.time() < p["expires"] <= p["issued"] + 30)
    values = (p["root"], p["issued"], p["expires"], p["xid"], p["backend"],
              p["nonce"], p["previous"], p["replaces"], ",".join(p["steps"]))
    return values


def _ticket_row(raw, signature, burn, proof):
    values = _verified_tickets(raw, signature)
    p = json.loads(raw)
    witness = _validate_burn("tickets", values, burn, proof)
    return ("""INSERT INTO nico_rx.tickets
      (root,issued,expires,xid,backend,nonce,previous,replaces,steps,witness)
      VALUES (%s,%s,%s,%s::xid8,%s,%s,%s,%s,%s::text[],%s)""",
            (p["root"], p["issued"], p["expires"], str(p["xid"]), p["backend"],
             p["nonce"], p["previous"], p["replaces"], p["steps"], witness), p["expires"])


def _burn_row(raw, signature):
    d = _verify(_WITNESS_KEY, b"nico.receiver.spent.v1", raw, signature)
    _need(set(d) == {"kind", "packet", "spent", "deny_index", "counter", "expires", "instance"}
          and root._canonical(d["instance"]) == root._canonical(list(_INSTANCE))
          and d["spent"] is True and root._hex(d["packet"]) and d["deny_index"] == _DENY_INDEX
          and type(d["counter"]) is int and d["counter"] > 0
          and d["kind"] in ("roots", "tickets", "actions") and type(d["expires"]) is int
          and time.time() < d["expires"] <= time.time() + 300)
    return ("""INSERT INTO nico_rx.burns(serial_no,deny_index,proof,kind,packet,expires) VALUES (%s,%s,%s,%s,%s,%s)""",
            (d["counter"], d["deny_index"], _digest(raw), d["kind"], d["packet"], d["expires"]), d["expires"])


def register_once(connection, *, kind, raw, signature, burn=None, proof=None, context=None):
    """An isolated operator supplies ONE fresh dedicated session. No environment opener.

    A lost result quarantines this attempt. Return only an acknowledgement,
    never a capability. No callback from runtime may select this principal.
    """
    try:
        from psycopg.rows import tuple_row

        _enrolled()
        _need(type(kind) is str and kind in ("roots", "tickets", "actions", "burns", "due_burn", "due_expire"))
        witness = int(kind in ("burns", "due_burn"))
        _need(connection.autocommit is False and connection.info.transaction_status.name == "IDLE"
              and not connection.pgconn.pipeline_status and connection.info.host.startswith("/")
              and "," not in connection.info.host
              and _digest(root._canonical([connection.info.host, connection.info.port,
                                           connection.info.dbname])) == _SOCKET)
        if kind in ("due_burn", "due_expire"):
            from scripts.ordinary1953.generation.cloudflare.terminal import verify_due
            verify_due(stage=kind, raw=raw, action_signature=signature, burn=burn, proof=proof, **context)
            if witness:
                raw, signature = burn, proof
        if witness:
            statement, args, expires = _burn_row(raw, signature)
        elif kind in ("actions", "due_expire"):
            statement, args, expires = action_row(raw, signature, burn, proof,
                                                  terminal=kind == "due_expire")
        elif kind == "roots":
            statement, args, expires = _root_row(raw, signature, burn, proof, context)
        else:
            statement, args, expires = _ticket_row(raw, signature, burn, proof)
        with connection.cursor(row_factory=tuple_row) as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL SERIALIZABLE")
            cur.execute("SET LOCAL search_path=pg_catalog")
            cur.execute("SET LOCAL synchronous_commit=on")
            cur.execute("SET LOCAL lock_timeout='500ms'")
            cur.execute("SET LOCAL statement_timeout='3s'")
            cur.execute("SET LOCAL transaction_timeout='4s'")
            cur.execute("""SELECT session_user=current_user AND current_user=%s
             AND system_user=%s AND inet_client_addr() IS NULL AND inet_server_addr() IS NULL
             AND NOT pg_is_in_recovery() AND pg_my_temp_schema()=0
             AND r.oid=%s AND d.oid=%s AND (extract(epoch FROM pg_postmaster_start_time())*1000000)::bigint=%s
             AND to_regnamespace(%s)::oid=%s AND 'nico_runtime_1953'::regrole::oid=%s
             AND r.rolcanlogin AND NOT (r.rolsuper OR r.rolinherit OR r.rolbypassrls
                    OR r.rolcreaterole OR r.rolcreatedb OR r.rolreplication)
             AND NOT EXISTS(SELECT FROM pg_auth_members WHERE roleid=r.oid OR member=r.oid)
             FROM pg_roles r,pg_database d WHERE r.rolname=current_user AND d.datname=current_database()""",
                        (_ROLE[witness], _PEERS[witness], _INSTANCE[4+witness], _INSTANCE[1],
                         _INSTANCE[0], "nico_g_"+root._GENERATION_SHA256[:56], *_INSTANCE[2:4]))
            _need(cur.fetchone() == (True,) and time.time() < expires)
            cur.execute(statement, args)
            _need(cur.rowcount == 1 and time.time() < expires)
            batch = None
            if kind == "actions" and args[4] == "approve":
                from . import receiver_runtime as rx
                if rx._G_PROFILE is not None:
                    # Transient selector for an independent observe_g comparison.
                    # A returned XID alone is never a commit receipt.
                    cur.execute("SELECT pg_current_xact_id()::text")
                    batch = int(cur.fetchone()[0])
                    _need(batch > 0 and time.time() < expires)
        connection.commit()
        _need(connection.info.transaction_status.name == "IDLE" and time.time() < expires)
        result = {"recorded_sha256": _digest(raw), "release": False}
        if batch is not None:
            result["batch"] = batch
        return result
    except Exception:
        raise RuntimeError("receiver_registration_unconfirmed_do_not_retry") from None
    finally:
        try:
            if connection.info.transaction_status.name != "IDLE":
                connection.rollback()
        except Exception:
            raise RuntimeError("receiver_rollback_unconfirmed") from None
        finally:
            connection.close()


def _verified_actions(raw, signature, *, terminal=False):
    """Attestor-only insert. Verification is also used on the relying side."""
    v = _verify(_PLAN_AUTHORITY, b"nico.receiver.action.v1", raw, signature)
    names = ("root", "issued", "expires", "head", "operation", "subject",
             "evidence", "nonce", "observed_us")
    _need(set(v) == {*names, "scope"}
          and root._canonical(v["scope"]) == root._canonical(_scope())
          and all(root._hex(v[k]) for k in ("root","head","subject","evidence","nonce"))
          and v["operation"] in ("approve","en","es-MX","confirm","expire","close","abort")
          and all(type(v[k]) is int for k in ("issued","expires","observed_us"))
          and v["issued"] <= time.time() < v["expires"] <= v["issued"]+30
          and (not terminal or (v["operation"]=="expire" and
               0 < v["observed_us"] <= v["issued"]*1000000))
          and (0 < v["observed_us"] <= time.time_ns()//1000
               if terminal or v["operation"]=="confirm" else v["observed_us"]==0))
    args = tuple(v[k] for k in names)
    return args


def action_row(raw, signature, burn, proof, *, terminal=False):
    args = _verified_actions(raw, signature, terminal=terminal)
    v = json.loads(raw)
    evidence = _validate_burn("actions", args, burn, proof)
    return ("""INSERT INTO nico_rx.actions
        (root,issued,expires,head,operation,subject,evidence,nonce,observed_us,witness)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""", (*args,evidence), v["expires"])

def verify_disposal(*, raw, signature, burn, proof, challenge, readback, readback_signature):
    """Private custody readback only. The observer originates and retains the challenge.

    Independently check an already committed disposal even after its ticket expired.
    A caller cannot use this result as a new authority or as evidence of backup erasure.
    """
    from . import receiver_runtime as rx
    _need(rx.enabled() and root._hex(challenge))
    act = _verify(_PLAN_AUTHORITY, b"nico.receiver.action.v1", raw, signature)
    names = ("root", "issued", "expires", "head", "operation", "subject",
             "evidence", "nonce", "observed_us")
    _need(set(act)=={*names,"scope"} and root._canonical(act["scope"])==root._canonical(_scope())
          and act["operation"]=="expire" and act["observed_us"]==0
          and all(type(act[k]) is int for k in ("issued","expires","observed_us"))
          and act["issued"] < act["expires"] <= act["issued"]+30
          and all(root._hex(act[k]) for k in ("root","head","subject","evidence","nonce")))
    wire = "|".join(map(str, ["nico.rx.bind.v1","actions",*_scope(),
                              *(act[k] for k in names)])).encode("ascii")
    w = _verify(_WITNESS_KEY,b"nico.receiver.spent.v1",burn,proof)
    _need(type(w["counter"]) is int and w["counter"]>0 and burn==root._canonical(dict(
        packet=_digest(wire), instance=list(_INSTANCE), kind="actions", spent=True,
        expires=act["expires"], counter=w["counter"], deny_index=_DENY_INDEX)))
    v = _verify(rx._READBACK,b"nico.receiver.disposed.v1",readback,readback_signature)
    start, end = v["issued"],v["expires"]
    _need(type(start) is type(end) is int and act["issued"]<=start<=time.time()<end<=start+30
          and root._hex(v["transaction_receipt"])
          and readback==root._canonical(dict(scope=_scope(),challenge=challenge,
             issued=start,expires=end,root=act["root"],subject=act["subject"],
             action=_digest(raw),witness=_digest(burn),transaction_receipt=v["transaction_receipt"],
             external_head_confirmed=True,deadline_elapsed=True,expired=True,live_parent=False,
             retained_rows=0,same_transaction_tombstones=["en","es-MX"])))
    return {"disposal_readback_sha256":_digest(readback),"release":False}
