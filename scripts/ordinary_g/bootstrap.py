"""Dedicated empty G database only. Private operator library, no CLI or login path."""
from hashlib import sha256
import json
import re
import time
import uuid

from .catalog import CORE, SIGNIN, DDL, SHAPE, SEED, ROLES, canonical, digest, need, one, principals, sealed
from .definition import TEMPLATE

# No environment, URL, caller switch, signing code or trust-on-first-use.
# Independent enrollment in a later protected edition is indispensable.
_TARGET_SHA256 = None
_OPERATOR = None
_OBSERVER = None
_DOMAIN = b"nico.ordinary.g.seal.v1\0"
_OLD_SYSTEM = "d87c1d9dea2b55969159f332aec45983b9bcaff21a6cb0ec20e0ebaeaf031f52"
_OLD = frozenset("""
4b5ff41e-ec40-486c-8461-83475ffa90a9 760805be-2eb2-4ef4-a476-5e10def95786
06b7e8f0-6835-46cf-b94e-5b5682aa8b6a 199ef8b7-6a91-40fe-a78c-c9088e236479
6b1ecddd-0c81-4514-a8a0-df3b6c196bed c3e92958-8dee-4d27-9083-37bcd84098ea
35364e33-20c9-45ba-a499-5208d5836d0b d9d51992-d34a-4348-a83d-1f760faaa6a8
8805ad69-ef24-4ac2-8210-2924b1764de6 c1ce7ab6-af75-4412-b208-dcd71e191144
ed649efc-265b-4cd1-accf-e9b39bc30e4a
""".split())
_IDS = "project environment app_service db_service db_deploy db_replica volume instance".split()


def pin(value, size=64):
    need(type(value) is str and len(value)==size and
         bool(re.fullmatch("[0-9a-f]+",value)) and int(value,16)>0)


def _authenticated(raw, signature, purpose, key):
    need(all(type(k) is bytes and len(k)==32 and any(k) for k in (_OPERATOR,_OBSERVER))
         and _OPERATOR != _OBSERVER)
    pin(_TARGET_SHA256)
    need(type(raw) is bytes and 0<len(raw)<=16384 and type(signature) is bytes
         and len(signature)==64)
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    Ed25519PublicKey.from_public_bytes(key).verify(signature,_DOMAIN+purpose.encode()+b"\0"+raw)
    obj=json.loads(raw)
    need(type(obj) is dict and canonical(obj)==raw)
    return obj


def _ticket(raw, signature, action, *, historical_commit=False):
    request=_authenticated(raw,signature,action,_OPERATOR if action=="install" else _OBSERVER)
    need(set(request)=={"target","issued","expires","backend","started_us","nonce","custody","ddl"})
    need(request["ddl"]==DDL==sha256(TEMPLATE.encode()).hexdigest())
    for field in ("backend","started_us","issued","expires"):
        need(type(request[field]) is int and request[field]>0)
    for field in ("nonce","custody"):
        pin(request[field])
    t=request["target"]
    need(type(t) is dict and set(t)==set(_IDS).union({
        "system","timeline","db_oid","boot_us","generation","edition","catalog","image","socket"}))
    for k in _IDS:
        need(type(t[k]) is str and str(uuid.UUID(t[k]))==t[k] and uuid.UUID(t[k]).int>0)
    ids={t[k] for k in _IDS}
    need(len(ids)==len(_IDS) and not ids.intersection(_OLD))
    for k in ("system","generation","catalog","image","socket"):
        pin(t[k])
    pin(t["edition"],40)
    need(t["catalog"]==digest([DDL,SHAPE,SEED,CORE,SIGNIN]))
    need(t["system"]!=_OLD_SYSTEM and all(type(t[k]) is int and t[k]>0
         for k in ("db_oid","boot_us","timeline")) and t["timeline"]==1)
    # Do not require the protected release to contain its own future commit ID.
    need(digest({k:v for k,v in t.items() if k!="edition"})==_TARGET_SHA256)
    if historical_commit:
        need(action=="install" and request["issued"]<=time.time())
        _fresh(request,request["issued"])
    else:
        _fresh(request,time.time())
    return request


def _fresh(request,now):
    need(request["issued"]<=now<request["expires"]<=request["issued"]+300)


def _database(t):
    return "nico_g_"+t["generation"][:56]


def _render(t):
    # Values have closed integer/hex domains. No caller-selected SQL identifiers.
    values={k:str(t[k]) for k in ("db_oid","boot_us","generation","edition","catalog")}
    values.update(G=_database(t),DB=_database(t))
    need(set(re.findall(r"@(\w+)@",TEMPLATE))==set(values))
    return re.sub(r"@(\w+)@",lambda m:values[m[1]],TEMPLATE)


def _local(conn,ticket):
    # The operator supplies a fresh, independently admitted *admin* session.
    # This must never be called from the application or as the attestor.
    import psycopg
    from psycopg.rows import tuple_row
    need(type(conn) is psycopg.Connection and conn.row_factory is tuple_row and
         not conn.closed and not conn.autocommit and not conn.pgconn.pipeline_status and
         getattr(conn,"_pool",None) is None and conn.info.transaction_status.name=="IDLE")
    info=conn.info
    t=ticket["target"]
    need(info.user=="postgres" and info.dbname==_database(t) and info.host.startswith("/")
         and "," not in info.host and info.backend_pid==ticket["backend"]
         and info.get_parameters().get("requirepeer")=="postgres"
         and digest([info.host,info.port,info.dbname])==t["socket"])


def _identity(cur,request,reading):
    t=request["target"]
    observed=one(cur,"""SELECT
        current_database(), d.oid, pg_backend_pid(),
        (extract(epoch FROM a.backend_start)*1000000)::bigint,
        (extract(epoch FROM pg_postmaster_start_time())*1000000)::bigint,
        encode(sha256(convert_to((pg_control_system()).system_identifier::text,'UTF8')),'hex'),
        (pg_control_checkpoint()).timeline_id, current_setting('transaction_read_only'),
        current_user=session_user AND session_user='postgres' AND system_user='peer:postgres'
        AND inet_client_addr() IS NULL AND inet_server_addr() IS NULL AND NOT pg_is_in_recovery()
        AND current_setting('server_version_num')::int/10000=18
        AND current_setting('synchronous_commit')='on' AND current_setting('session_replication_role')='origin'
        AND pg_my_temp_schema()=0 AND d.datdba=r.oid AND r.rolsuper AND r.rolcanlogin
        AND r.rolvaliduntil='-infinity'::timestamptz
        AND NOT EXISTS(SELECT FROM pg_stat_activity WHERE backend_type='client backend'
                       AND pid<>pg_backend_pid())
        AND NOT EXISTS(SELECT FROM pg_prepared_xacts)
        AND NOT EXISTS(SELECT FROM pg_stat_replication)
        AND NOT EXISTS(SELECT FROM pg_database WHERE NOT datistemplate
                       AND datname NOT IN ('postgres',current_database()))
        FROM pg_database d,pg_roles r,pg_stat_activity a WHERE d.datname=current_database()
        AND r.rolname=session_user AND a.pid=pg_backend_pid()""")
    need(observed==(_database(t),t["db_oid"],request["backend"],request["started_us"],
         t["boot_us"],t["system"],t["timeline"],"on" if reading else "off",True))
    _fresh(request,float(one(cur,"SELECT extract(epoch FROM clock_timestamp())")[0]))


def _once(conn,raw,signature,*,reading,active=False):
    """Consume the exact dedicated backend. On any uncertainty close and quarantine."""
    try:
        need(not active or reading)
        request=_ticket(raw,signature,"active-observe" if active else "observe" if reading else "install")
        _local(conn,request)
        t=request["target"]
        ddl=_render(t)
        with conn.cursor() as cur:
            cur.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY" if reading
                        else "SET TRANSACTION ISOLATION LEVEL SERIALIZABLE READ WRITE")
            cur.execute("SET LOCAL search_path=pg_catalog")
            cur.execute("SET LOCAL synchronous_commit=on")
            cur.execute("SET LOCAL lock_timeout='500ms'")
            cur.execute("SET LOCAL statement_timeout='3s'")
            cur.execute("SET LOCAL idle_in_transaction_session_timeout='5s'")
            cur.execute("SET LOCAL transaction_timeout='30s'")
            _identity(cur,request,reading)
            if not reading:
                principals(cur,_database(t),True)
                cur.execute(ddl,prepare=False)
                while cur.nextset():
                    pass
                cur.execute("SET CONSTRAINTS ALL IMMEDIATE")
            if active:
                from .catalog import ACTIVE, _empty_projection
                result=_empty_projection(cur,t,ddl,active=True)
                result["login_connect"]=list(ACTIVE)
            else:
                result=sealed(cur,t,ddl)
            cur.execute("SELECT pg_stat_clear_snapshot()")
            _identity(cur,request,reading)
            _fresh(request,time.time())
        if reading:
            conn.rollback()
        else:
            conn.commit()
        need(conn.info.transaction_status.name=="IDLE")
        return canonical(dict(request=digest(request),projection=result,phase=(
            "active_rollback" if active else "read_only_rollback" if reading else "sealed_commit")))
    finally:
        conn.close()


def initialize(conn,raw,signature):
    return _once(conn,raw,signature,reading=False)


def observe(conn,raw,signature):
    return _once(conn,raw,signature,reading=True)


def startup_interlock(write_ticket,read_ticket,write_receipt,read_receipt,*,frame,attestation):
    # The closed launcher frame is only a comparison value. Separate operator
    # and observer signatures bind the exact app, DB, challenge and projection.
    need(type(frame) is bytes and 0<len(frame)<=16384)
    authority=_authenticated(*attestation,"closed-start",_OBSERVER)
    need(set(authority)=={"frame","app","deploy","replica","edition","challenge",
                          "target","projection","issued","expires","custody"})
    need(sha256(frame).hexdigest()==authority["frame"])
    pin(authority["custody"])
    edition,challenge=authority["edition"],authority["challenge"]
    pin(edition,40)
    need(all(type(authority[k]) is int for k in ("issued","expires")))
    _fresh(authority,time.time())
    pin(challenge)
    w=_ticket(*write_ticket,"install",historical_commit=True)
    r=_ticket(*read_ticket,"observe")
    need(w["target"]==r["target"] and w["target"]["edition"]==edition
         and w["nonce"]!=challenge==r["nonce"] and w["issued"]<=r["issued"]
         and w["started_us"]<r["started_us"] and w["backend"]!=r["backend"])
    meta=json.loads(frame.split(b" ",1)[1])
    need(frame==b"NICO_CLOSED_V1 "+canonical(meta)+b"\n" and meta["challenge"]==challenge
         and meta["ready"] is False and meta["admitted"] is False
         and meta["NICO_ORDINARY_LAUNCH"]=="sealed-g-v1"
         and meta["RAILWAY_PROJECT_ID"]==w["target"]["project"]
         and meta["RAILWAY_ENVIRONMENT_ID"]==w["target"]["environment"]
         and meta["RAILWAY_SERVICE_ID"]==authority["app"]
         and meta["DEPLOYMENT_ID"]==authority["deploy"]
         and meta["REPLICA_ID"]==authority["replica"] and meta["commit"]==edition)
    snapshots=[]
    for receipt,phase,key,ticket in (
        (write_receipt,"sealed_commit",_OPERATOR,w),
        (read_receipt,"read_only_rollback",_OBSERVER,r)):
        doc=_authenticated(*receipt,phase,key)
        need(set(doc)=={"phase","request","projection"} and doc["phase"]==phase
             and doc["request"]==digest(ticket))
        snapshots.append(doc["projection"])
    need(canonical(snapshots[0])==canonical(snapshots[1]))
    result=snapshots[0]
    need(result["target"]==digest(w["target"]) and result["ddl"]==DDL
         and result["core"]==CORE and result["signin"]==SIGNIN and result["sealed"] is True
         and result["admission"] is False and result["release"] is False)
    need(set(result)=={"target","namespace","roles","namespaces","objects","topology",
                       "acl","observer_surface","core","signin","ddl","sealed","admission","release"})
    need(len(result["objects"])==44 and len(result["roles"])==9
         and sorted([x[0] for x in result["roles"]])==sorted(ROLES)
         and all(len(x)==3 and x[2] is True for x in result["roles"]))
    pin(result["observer_surface"])
    pin(result["topology"])
    pin(result["acl"])
    appids={authority[k] for k in ("app","deploy","replica")}
    need(authority["app"]==w["target"]["app_service"] and len(appids)==3 and all(type(i) is str and str(uuid.UUID(i))==i
         and uuid.UUID(i).int>0 for i in appids)
         and not appids.intersection(_OLD.union(w["target"][k] for k in _IDS if k!="app_service")))
    need(authority["target"]==result["target"] and authority["projection"]==digest(result)
         and authority["issued"]>=r["issued"])
    return canonical({"state":"SEALED_ONLY","projection":digest(result),
                      "admission":False,"release":False})


def active_readback(conn,raw,signature):
    """Separate, one-use, read-only administrative check before first intake."""
    return _once(conn,raw,signature,reading=True,active=True)


def join_active(*, sealed_bundle, frame, ticket, receipt, approval):
    """Protected bootstrap verifier. Never runs DDL, opens service or issues a grant."""
    from .catalog import ACTIVE, APP, ATT, WIT
    w,r,write,read,closed=sealed_bundle
    startup_interlock(w,r,write,read,frame=frame,attestation=closed)
    cold=_authenticated(*read,"read_only_rollback",_OBSERVER)["projection"]
    rt=_ticket(*r,"observe")
    at=_ticket(*ticket,"active-observe")
    t=at["target"]
    need(rt["target"]==t and at["nonce"]!=rt["nonce"] and
         at["started_us"]>rt["started_us"] and at["backend"]!=rt["backend"])
    expected=dict(cold,login_connect=list(ACTIVE),sealed=False)
    verified=_authenticated(*receipt,"active_rollback",_OBSERVER)
    need(canonical(verified)==canonical(dict(request=digest(at),projection=expected,
                                             phase="active_rollback")))
    # Bind operator authorization to independently reviewed ambient privileges,
    # not a digest invented by the admitted application. New boot needs new pins.
    decision=_authenticated(*approval,"active-profile",_OPERATOR)
    ids={n:i for n,i,_ in expected["roles"]}
    instance=[t["boot_us"],t["db_oid"],expected["namespace"],ids[APP],ids[ATT],ids[WIT]]
    profile=digest(["nico.g.active.v1",t["generation"],t["catalog"],instance,CORE,SIGNIN])
    need(canonical(decision)==canonical(dict(ticket=digest(at),cold=digest(cold),
         target=digest(t),closed=sha256(closed[0]).hexdigest(),profile=profile,
         projection=digest(expected),ambient=expected["observer_surface"],custody=at["custody"])))
    _fresh(at,time.time())
    return canonical(dict(profile=profile,instance=instance,target=digest(t),
        projection=digest(expected),approval=digest(decision),admission=False,release=False))
