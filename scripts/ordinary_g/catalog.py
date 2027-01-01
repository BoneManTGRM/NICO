"""G-only pre-service catalog. No connection creation, DDL, payload reads or signing."""
from hashlib import sha256
import json
from pathlib import Path
import re

DDL = "b78fba242ffa3af3d8b2e8cf35bb2c6c40843afc48d782c87c46cd435d542d38"
SHAPE = "d3e939e91d94d3430d7c854c96c189d9898ca30e281ab7b90892eeb85a1d19af"
CORE = "b9b6037d41657c3b259bcc265906bf4c70da238316c35dc45e5acead794c1a60"
SIGNIN = "5a9533f33366cbd1fe8f51ee8f20ec3bc7bd091b670f7c64e156d8758e013e72"
SEED = "8ab54b42689aa75fdb3bd40ca4582491eaf585ac6a7c73117cb7d9d200d5e534"
SI, RX = "nico_signin_1953", "nico_rx"
APP, LOCK, MIG, CLIENT, OWNER, CONTROL, ATT, WIT, OBS = ROLES = tuple(
    "nico_" + name + "_1953" for name in (
        "runtime", "lock", "migrate", "signin_client", "signin_owner",
        "receiver_owner", "receiver_attestor", "receiver_witness","receiver_observer"))
ADMIN = "postgres"


def need(ok):
    if ok is not True:
        raise ValueError("G_DENIED")


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def digest(obj):
    return sha256(canonical(obj)).hexdigest()


def asset(name, expected):
    path = Path(__file__).with_name(name)
    raw = path.read_bytes()
    need(not path.is_symlink() and sha256(raw).hexdigest() == expected)
    return raw.decode()


def rows(cur, statement):
    cur.execute(statement)
    return cur.fetchall()


def one(cur, statement):
    (value,) = rows(cur, statement)
    return value


ACTIVE = tuple(sorted((APP, CLIENT, WIT, ATT, OBS)))


def principals(cur, g, empty, *, active=False):
    need(type(active) is bool and not (empty and active))
    # Dedicated cluster. No other custom principal, schema, extension or DDL hook.
    need(one(cur, """SELECT NOT EXISTS (SELECT FROM pg_default_acl)
        AND NOT EXISTS (SELECT FROM pg_event_trigger)
        AND NOT EXISTS (SELECT FROM pg_foreign_server)
        AND NOT EXISTS (SELECT FROM pg_extension WHERE extname <> 'plpgsql')
        AND NOT EXISTS (SELECT FROM pg_subscription)
        AND NOT EXISTS (SELECT FROM pg_publication)
        AND NOT EXISTS (SELECT FROM pg_db_role_setting)
        AND NOT EXISTS (SELECT FROM pg_auth_members m JOIN pg_roles r
          ON r.oid IN (m.roleid,m.member) WHERE r.rolname !~ '^pg_' AND r.rolname<>'postgres')
        AND NOT EXISTS (SELECT FROM pg_largeobject_metadata)
        AND NOT EXISTS (SELECT FROM pg_database WHERE datname=current_database() AND datistemplate)""") == (True,))
    roles = rows(cur, """SELECT rolname,oid,NOT (rolinherit OR rolsuper
        OR rolbypassrls OR rolreplication OR rolcreatedb OR rolcreaterole)
        AND rolconfig IS NULL AND rolvaliduntil IS NULL
        FROM pg_roles WHERE rolname !~ '^pg_' AND rolname<>'postgres' ORDER BY oid""")
    need({r for r, _, _ in roles} == (set() if empty else set(ROLES)))
    need(all(ok is True for _, _, ok in roles))
    logins = ACTIVE if active else ()
    need(sorted(rows(cur, """SELECT rolname FROM pg_roles WHERE rolname !~ '^pg_'
        AND rolname<>'postgres' AND rolcanlogin"""))==[(r,) for r in logins])
    names = rows(cur, """SELECT nspname,oid,nspowner::regrole::text FROM pg_namespace
        WHERE nspname !~ '^pg_' AND nspname<>'information_schema' ORDER BY oid""")
    allowed = {"public": "pg_database_owner"}
    if not empty:
        allowed.update({g: ADMIN, SI: OWNER, RX: CONTROL})
    need({n: o for n, _, o in names} == allowed)
    if empty:
        need(one(cur, """SELECT NOT EXISTS (SELECT FROM pg_class WHERE relnamespace='public'::regnamespace)
            AND NOT EXISTS (SELECT FROM pg_proc WHERE pronamespace='public'::regnamespace)
            AND NOT EXISTS (SELECT FROM pg_type WHERE typnamespace='public'::regnamespace)
            AND NOT EXISTS (SELECT FROM pg_database d, LATERAL aclexplode(
              coalesce(d.datacl,acldefault('d',d.datdba))) a WHERE d.datname=current_database()
              AND a.grantee NOT IN (0,d.datdba))""") == (True,))
        return
    connect = rows(cur, """SELECT a.grantee::regrole::text,a.privilege_type,
        a.grantor=d.datdba AND NOT a.is_grantable FROM pg_database d, LATERAL
        aclexplode(coalesce(d.datacl,acldefault('d',d.datdba))) a
        WHERE d.datname=current_database() AND a.grantee<>d.datdba""")
    need(sorted(connect)==[(r,"CONNECT",True) for r in logins])
    use = rows(cur, """SELECT nspname,a.grantee::regrole::text,privilege_type,
        grantor=nspowner AND NOT is_grantable FROM pg_namespace n, LATERAL
        aclexplode(coalesce(nspacl,acldefault('n',nspowner))) a WHERE nspname !~ '^pg_'
        AND nspname<>'information_schema' AND a.grantee<>nspowner""")
    need(sorted(use) == sorted((n, r, 'USAGE', True) for n, rs in
         [(g, (APP, MIG, LOCK)), (SI, (CLIENT,)), (RX, (ATT, WIT, OBS))] for r in rs))
    return roles, names


def relations(cur, g):
    shape = json.loads(asset("shape.json", SHAPE).replace("@G@", g))
    data = rows(cur, """SELECT n.nspname||'.'||c.relname,c.oid,c.relowner::regrole::text,
        c.relkind='r' AND c.relpersistence='p' AND NOT (c.relrowsecurity OR c.relforcerowsecurity
        OR c.relispartition OR c.relhassubclass OR c.relhasrules)
        FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname !~ '^pg_' AND n.nspname<>'information_schema'
        AND c.relkind<>'i' ORDER BY c.oid""")
    need(len(data) == len(shape) == 44 and {k for k, *_ in data} == set(shape))
    identities = {}
    for key, oid, owner, valid in data:
        space, name = key.split(".")
        expected = {SI: OWNER, RX: CONTROL}.get(space, MIG if name in
                    ("approved_delivery_rate_limits", "nico_requester_activity") else ADMIN)
        need(valid and owner == expected)
        identities[oid] = key
    columns = rows(cur, """SELECT a.attrelid,a.attname,t.typname,a.attnotnull,
        NOT a.attisdropped AND a.atttypmod=-1 AND a.attgenerated='' AND a.attidentity=''
        AND t.typnamespace='pg_catalog'::regnamespace,
        pg_get_expr(d.adbin,d.adrelid)
        FROM pg_attribute a JOIN pg_class c ON c.oid=a.attrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace LEFT JOIN pg_type t ON t.oid=a.atttypid
        LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum
        WHERE a.attnum>0 AND c.relkind='r' AND n.nspname !~ '^pg_'
        AND n.nspname<>'information_schema' ORDER BY a.attrelid,a.attnum""")
    actual = {k: [[], []] for k in shape}
    for oid, name, typ, nn, ok, _ in columns:
        need(ok)
        actual[identities[oid]][0].append([name, typ, nn])
    indexes = rows(cur, """SELECT i.indrelid,i.indisprimary,i.indisvalid AND i.indisready
        AND i.indislive AND i.indimmediate AND i.indpred IS NULL AND i.indexprs IS NULL,
        ARRAY(SELECT a.attname::text FROM unnest(i.indkey) WITH ORDINALITY k(num,pos)
        JOIN pg_attribute a ON a.attrelid=i.indrelid AND a.attnum=k.num ORDER BY pos),
        pg_get_indexdef(i.indexrelid),i.indisunique FROM pg_index i JOIN pg_class c ON c.oid=i.indrelid
        JOIN pg_namespace n ON n.oid=c.relnamespace WHERE n.nspname !~ '^pg_'
        AND n.nspname<>'information_schema' ORDER BY i.indexrelid""")
    for oid, primary, ok, fields, _, _ in indexes:
        need(ok and oid in identities)
        if primary:
            actual[identities[oid]][1] = fields
    need(actual == shape)
    # Preserve nondeferrable conflict arbiters, including deduplication keys.
    unique = {
        g+".scanner_raw_artifacts": ["scan_id,scanner_name"],
        g+".approved_delivery_acknowledgments": ["receipt_id"],
        RX+".epoch": ["generation","generation,edition,catalog"],
        RX+".burns": ["serial_no","packet"],
        RX+".roots": ["admission","challenge","witness","episode","run_id",
                      "intent,predecessor","root,run_id"],
        RX+".tickets": ["nonce","witness","previous,replaces","xid,root"],
        RX+".chain": ["head"], RX+".editions": ["root,revision,digest"],
        RX+".pairs": ["subject"], RX+".objects": ["name"],
        RX+".actions": ["evidence","nonce","witness"],
        RX+".work": ["scan","worker","lease","claim","dispatch","identity_hash","final_artifact"],
        RX+".artifact_edges": ["artifact_hash"]}
    need(sorted((identities[o],",".join(fields)) for o,pk,_,fields,_,uq in indexes if uq and not pk)
         == sorted((k,cols) for k,keys in unique.items() for cols in keys))
    need(sum(not uq for *_,uq in indexes)==10)

    constraints = rows(cur, """SELECT c.conrelid,c.conname,c.convalidated AND c.conenforced,
        pg_get_constraintdef(c.oid),c.contype FROM pg_constraint c JOIN pg_namespace n
        ON n.oid=c.connamespace WHERE n.nspname !~ '^pg_' AND n.nspname<>'information_schema'
        ORDER BY c.oid""")
    need(all(ok and oid in identities for oid, _, ok, _, _ in constraints))
    need(one(cur, """SELECT count(*)=1 FROM pg_constraint c JOIN pg_class r ON r.oid=c.conrelid
         WHERE r.relname='nico_self_serve_retained_editions' AND c.conname='rx_live_pair'
         AND c.confrelid='nico_rx.live_pair'::regclass AND c.contype='f' AND c.confdeltype='c'
         AND c.condeferrable AND c.condeferred""") == (True,))
    return identities, [data, columns, indexes, constraints]


def grants(cur, ids, g):
    explicit = rows(cur, """WITH rel AS (
        SELECT c.* FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname !~ '^pg_' AND n.nspname<>'information_schema'
    ), acl AS (
        SELECT oid,relowner,'' AS col,x.* FROM rel,LATERAL aclexplode(relacl) x
        UNION ALL SELECT r.oid,r.relowner,a.attname::text,x.* FROM rel r
        JOIN pg_attribute a ON a.attrelid=r.oid,LATERAL aclexplode(a.attacl) x
    ) SELECT oid,grantee::regrole::text,col,privilege_type,
        NOT is_grantable AND grantor=relowner FROM acl WHERE grantee<>relowner
        ORDER BY 1,2,3,4""")
    scopes = {g: [], SI: [], RX: []}
    for oid, role, col, op, ok in explicit:
        need(ok)
        space, table = ids[oid].split(".")
        scopes[space].append([role, table, col, op])
    for space, count, pin in ((g,443,CORE), (SI,24,SIGNIN)):
        need(len(scopes[space]) == count and digest(sorted(scopes[space])) == pin)
    need(sorted(scopes[RX]) == sorted([[WIT,"burns","","INSERT"]] +
         [[ATT,t,"","INSERT"] for t in ("roots","tickets","actions")]))
    # Direct grants alone miss ambient rights. Expand table grants to every
    # column and compare effective access for every non-owner service principal.
    actors = (APP, LOCK, CLIENT, ATT, WIT)
    effective = rows(cur, """WITH clients AS (
        SELECT oid,rolname FROM pg_roles WHERE rolname IN
        ('nico_runtime_1953','nico_lock_1953','nico_signin_client_1953',
         'nico_receiver_attestor_1953','nico_receiver_witness_1953','nico_receiver_observer_1953')
    ), objects AS (
        SELECT c.oid FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid
        WHERE c.relkind='r' AND n.nspname !~ '^pg_' AND n.nspname<>'information_schema'
    )
    SELECT c.oid,r.rolname,''::text,p.op FROM clients r CROSS JOIN objects c
        CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE',
                               'REFERENCES','TRIGGER','MAINTAIN']) AS p(op)
        WHERE has_table_privilege(r.oid,c.oid,p.op)
    UNION ALL
    SELECT c.oid,r.rolname,a.attname::text,p.op FROM clients r CROSS JOIN objects c
        JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0
        CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE','REFERENCES']) AS p(op)
        WHERE has_column_privilege(r.oid,c.oid,a.attnum,p.op)""")
    expanded=set()
    shape=json.loads(asset("shape.json", SHAPE).replace("@G@", g))
    for oid,role,col,op,_ in explicit:
        need(role in actors)
        expanded.add((oid,role,col,op))
        if not col and op in ("SELECT","INSERT","UPDATE","REFERENCES"):
            expanded.update((oid,role,k,op) for k,_,_ in shape[ids[oid]][0])
    need(len(effective)==len(expanded) and set(effective)==expanded)
    return explicit


def programs(cur, ids, g, ddl):
    funcs = rows(cur, """SELECT n.nspname,p.proname,p.oid,p.proowner::regrole::text,
        l.lanname,p.prosecdef,p.provolatile,p.proisstrict,p.proconfig,p.prosrc,
        p.prokind='f' AND NOT p.proleakproof AND p.provariadic=0 AND NOT p.proretset,
        pg_get_function_identity_arguments(p.oid),pg_get_function_result(p.oid)
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        JOIN pg_language l ON l.oid=p.prolang WHERE n.nspname !~ '^pg_'
        AND n.nspname<>'information_schema' ORDER BY p.oid""")
    source = dict(re.findall(r"(?ms)^CREATE FUNCTION ([.a-z0-9_]+)\(.*?\bAS \$\$(.*?)\$\$;",
                             ddl[ddl.index("CREATE FUNCTION nico_rx.digest_text"):]))
    lock = "nico_lock_requester_activity"
    source[g+"."+lock] = ddl.split("$fn$")[1]
    need(len(funcs) == len(source) == 13)
    need({s+"."+n for s,n,*_ in funcs} == set(source))
    for s,n,oid,owner,lang,sec,vol,strict,opts,body,ok,args,result in funcs:
        need(ok and source[s+"."+n] == body)
        need(owner == (LOCK if s==g else CONTROL))
        need(sec == (n in {lock,"burn","register","receive","finish","act","dispose","closed","observe_g"}))
        if n=="observe_g":
            need((lang,vol,strict,args,result)==("plpgsql","s",True,
                 "stage text, proof_id text, challenge text","text"))
            need([x.lower().replace(" ","") for x in opts]==["search_path=pg_catalog,pg_temp"])
            need(one(cur,"""SELECT pronargdefaults=0 AND proargmodes IS NULL AND proallargtypes IS NULL
                 AND proparallel='u' AND prosupport::oid=0 AND prosqlbody IS NULL
                 FROM pg_proc WHERE oid='nico_rx.observe_g(text,text,text)'::regprocedure""")== (True,))
            continue
        need((lang,vol,strict) == (("sql","i",True) if n=="digest_text" else ("plpgsql","v",False)))
        need(result == ({lock:"boolean","digest_text":"text","require":"void",
                         "link":"void","worker":"void"}.get(n,"trigger")))
        if n == lock:
            need(args == "p_attempt uuid")
        expected = ["search_path=pg_catalog,pg_temp"]
        if n == "receive":
            expected.extend(["timezone=utc","datestyle=iso,ymd","extra_float_digits=3","bytea_output=hex"])
        need([x.lower().replace(" ","") for x in opts] == expected)
    need(rows(cur, """SELECT p.proname,a.grantee::regrole::text,a.privilege_type,
        a.grantor=p.proowner AND NOT a.is_grantable FROM pg_proc p JOIN pg_namespace n
        ON n.oid=p.pronamespace,LATERAL aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
        WHERE n.nspname !~ '^pg_' AND n.nspname<>'information_schema'
        AND a.grantee<>p.proowner ORDER BY p.proname""") == [
            (lock,APP,"EXECUTE",True),("observe_g",OBS,"EXECUTE",True)])
    triggers = rows(cur, """SELECT t.tgrelid,t.tgname,p.proname,t.tgtype,t.tgdeferrable,
        t.tginitdeferred,t.tgenabled='O' AND t.tgnargs=0 AND t.tgqual IS NULL AND t.tgoldtable IS NULL AND t.tgnewtable IS NULL
        AND cardinality(t.tgattr::smallint[])=0 AND p.pronamespace='nico_rx'::regnamespace,t.oid
        FROM pg_trigger t JOIN pg_proc p ON t.tgfoid=p.oid
        WHERE NOT t.tgisinternal ORDER BY t.oid""")
    expected = []
    for key in ids.values():
        s,n = key.split(".")
        if s != g or n in ("nico_schema_migrations","nico_requester_activity"):
            continue
        active = f"receiver_preview AFTER INSERT OR UPDATE ON {key} " in ddl
        if active:
            expected.append((key,"receiver_preview","receive",21,False))
        expected.append((key,"receiver_write","receive" if active else "closed",21,True))
        pair = n=="nico_self_serve_retained_editions"
        expected.append((key,"receiver_delete","dispose" if pair else "closed",42,False))
        if pair:
            expected.append((key,"receiver_dispose","dispose",11,False))
    need(len(expected)==65)
    expected += [(RX+"."+table,trigger,func,kind,deferred) for table,trigger,func,kind,deferred in (
        ("burns","burn_once","burn",7,False), ("roots","register_root","register",7,False),
        ("tickets","register_ticket","register",7,False), ("used","require_whole_batch","finish",5,True),
        ("actions","act_once","act",5,False))]
    need(all(ok and a==b for _,_,_,_,a,b,ok,_ in triggers))
    need(sorted(expected)==sorted((ids[o],n,f,t,a) for o,n,f,t,a,*_ in triggers))
    need(one(cur,"SELECT NOT EXISTS(SELECT FROM pg_trigger WHERE tgenabled <> 'O')") == (True,))
    return funcs, triggers


def observer_surface(cur, *, active=False):
    # Snapshot inherited system access too. Do not globally revoke PUBLIC
    # routines on which the other roles depend. This is a sealed inventory,
    # never a LOGIN authorization or an implicit approval of the baseline.
    need(one(cur, """SELECT r.rolcanlogin AND has_database_privilege(r.oid,current_database(),'CONNECT'), r.rolpassword IS NULL
      AND NOT has_database_privilege(r.oid,current_database(),'CREATE,TEMP')
      AND has_schema_privilege(r.oid,'nico_rx','USAGE')
      AND NOT has_schema_privilege(r.oid,'nico_rx','CREATE')
      AND NOT EXISTS(SELECT FROM pg_auth_members m WHERE r.oid IN (m.roleid,m.member))
      AND NOT EXISTS(SELECT FROM pg_namespace n WHERE has_schema_privilege(r.oid,n.oid,'CREATE'))
      AND NOT EXISTS(SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        CROSS JOIN LATERAL aclexplode(p.proacl) a
        WHERE (n.nspname ~ '^pg_' OR n.nspname='information_schema') AND a.grantee=r.oid)
      AND NOT EXISTS(SELECT FROM pg_class c CROSS JOIN LATERAL aclexplode(c.relacl) a
        WHERE a.grantee=r.oid)
      AND NOT EXISTS(SELECT FROM pg_attribute c CROSS JOIN LATERAL aclexplode(c.attacl) a
        WHERE a.grantee=r.oid)
      AND NOT EXISTS(SELECT FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname !~ '^pg_' AND n.nspname<>'information_schema'
        AND has_function_privilege(r.oid,p.oid,'EXECUTE')
          IS DISTINCT FROM (p.oid='nico_rx.observe_g(text,text,text)'::regprocedure))
      FROM pg_authid r WHERE rolname='nico_receiver_observer_1953'""") == (active,True))
    # Include system functions, effective catalog/column reads, other databases,
    # languages and PUBLIC schemas. No system table contents or password values.
    surface=rows(cur, """WITH r AS (SELECT oid FROM pg_roles
      WHERE rolname='nico_receiver_observer_1953')
      SELECT 'routine',p.oid,n.nspname||'.'||p.proname,
        concat_ws('|',p.proargtypes,p.prorettype,p.prosecdef,p.proowner,p.prolang)
        FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace CROSS JOIN r
        WHERE has_function_privilege(r.oid,p.oid,'EXECUTE')
      UNION ALL SELECT 'schema',n.oid,n.nspname,'' FROM pg_namespace n CROSS JOIN r
        WHERE has_schema_privilege(r.oid,n.oid,'USAGE') AND n.nspname !~ '^pg_(toast_)?temp_'
      UNION ALL SELECT 'relation',c.oid,c.relname,p.op FROM pg_class c CROSS JOIN r
        CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE','DELETE','TRUNCATE',
        'REFERENCES','TRIGGER','MAINTAIN']) p(op)
        WHERE has_table_privilege(r.oid,c.oid,p.op)
      UNION ALL SELECT 'column',a.attrelid,a.attname,p.op FROM pg_attribute a CROSS JOIN r
        CROSS JOIN unnest(ARRAY['SELECT','INSERT','UPDATE','REFERENCES']) p(op)
        WHERE a.attnum>0 AND NOT a.attisdropped AND has_column_privilege(r.oid,a.attrelid,a.attnum,p.op)
      UNION ALL SELECT 'language',l.oid,l.lanname,'' FROM pg_language l CROSS JOIN r
        WHERE has_language_privilege(r.oid,l.oid,'USAGE')
      UNION ALL SELECT 'database',d.oid,d.datname,p.op FROM pg_database d CROSS JOIN r
        CROSS JOIN unnest(ARRAY['CONNECT','CREATE','TEMP']) p(op)
        WHERE has_database_privilege(r.oid,d.oid,p.op)
      ORDER BY 1,2,3,4""")
    need(surface and not any(k in ('relation','column') and op!='SELECT'
                             for k,_,_,op in surface))
    if active:
        # Normalize only the one separately checked observer CONNECT delta.
        db = one(cur,"SELECT oid,datname FROM pg_database WHERE datname=current_database()")
        surface.remove(("database",*db,"CONNECT"))
    return digest(surface)


def sealed(cur, target, ddl):
    return _empty_projection(cur,target,ddl,active=False)


def _empty_projection(cur, target, ddl, *, active):
    """Pre-intake only. Both modes verify the entire unchanged empty catalog."""
    g = "nico_g_" + target["generation"][:56]
    roles,names = principals(cur,g,False,active=active)
    ids,shape = relations(cur,g)
    acl = grants(cur,ids,g)
    funcs,triggers = programs(cur,ids,g,ddl)
    schema = next(o for n,o,_ in names if n==g)
    login = next(o for n,o,_ in roles if n==APP)
    need(one(cur, """SELECT singleton,generation,edition,catalog,db,ns,boot,runtime
        FROM nico_rx.epoch""") == (True,target["generation"],target["edition"],target["catalog"],
                                   target["db_oid"],schema,target["boot_us"],login))
    need(one(cur,"SELECT singleton,last_serial FROM nico_rx.watermark") == (True,0))
    need(rows(cur,"SELECT rel,name FROM nico_rx.objects ORDER BY rel") ==
         sorted((o,k.split(".")[1]) for o,k in ids.items() if k.startswith(g+".")))
    need(one(cur,f"SELECT version,contract_sha256 FROM {g}.nico_schema_migrations")
         == ("2026.09.08.1",SEED))
    # Names already equal the closed shape manifest. No user payload projection.
    seeds = {g+".nico_schema_migrations","nico_rx.epoch","nico_rx.watermark","nico_rx.objects"}
    need(one(cur,"SELECT " + " AND ".join(f"NOT EXISTS(SELECT FROM {key})"
             for key in sorted(set(ids.values())-seeds))) == (True,))
    return dict(target=digest(target), namespace=schema, roles=roles, namespaces=names,
                objects=sorted(ids.items()), topology=digest([shape,funcs,triggers]),
                acl=digest(acl), observer_surface=observer_surface(cur,active=active), core=CORE, signin=SIGNIN, ddl=DDL, sealed=not active,
                admission=False, release=False)
