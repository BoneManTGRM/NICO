// Private G observation boundary. No handler, arbitrary query, URL argument,
// signing or retry. Only the protected observer may import this module.
// Future pinned pg.Client and independent one-use authorization port.
// Neither is resolved from request data, process credentials or global config.
const CLIENT = null, AUTHORIZE = null, PIN = null;
const encoder = new TextEncoder();
const check = ok => { if (!ok) throw Error("G_OBSERVATION_DENIED"); };
const hex = a => Array.from(a,x=>x.toString(16).padStart(2,"0")).join("");
const hash = async s => hex(new Uint8Array(await crypto.subtle.digest("SHA-256",encoder.encode(s))));
const valid = s => typeof s==="string" && /^[0-9a-f]{64}$/.test(s) && !/^0+$/.test(s);
const raw = s => Uint8Array.from(s.match(/../g),x=>parseInt(x,16));
const wire = x => JSON.stringify(x,Object.keys(x).sort());
const now = () => Math.floor(Date.now()/1000);
const SQL = [
  "SELECT nico_rx.observe_g($1::text,$2::text,$3::text) AS result,",
  "pg_catalog.encode(pg_catalog.sha256(pg_catalog.convert_to(",
  "pg_catalog.concat_ws('|','g.tls.1',client_dn,client_serial,issuer_dn),'UTF8')),'hex') AS tls",
  "FROM pg_catalog.pg_stat_ssl WHERE pid=pg_catalog.pg_backend_pid() AND ssl",
  "AND version IN ('TLSv1.2','TLSv1.3') AND client_dn IS NOT NULL",
  "AND client_serial IS NOT NULL AND issuer_dn IS NOT NULL",
  "AND current_user=session_user AND session_user='nico_receiver_observer_1953'"
].join(" ");
const keys="authority binding challenge d1 epoch expires issued ledger pg post proof reservation stage target version".split(" ");
async function authorize(ctx,challenge) {
  // Decision authority checks its own originals, the signed plan, current
  // deployment/binding and durable consumption. Never echo a caller assertion.
  const {message,signature}=await AUTHORIZE(wire({...ctx,challenge}));
  check(typeof message==="string" && message.length<=2048 &&
        typeof signature==="string" && /^[a-f0-9]{128}$/.test(signature));
  const pub=await crypto.subtle.importKey("raw",raw(PIN.authority),"Ed25519",false,["verify"]);
  check(await crypto.subtle.verify("Ed25519",pub,raw(signature),
    encoder.encode("nico.g.pg.read.v1\0"+message)));
  const p=JSON.parse(message);
  check(wire(p)===message && Object.keys(p).sort().join()===keys.join());
  for(const k of keys) if(!["stage","issued","expires","version"].includes(k)) check(valid(p[k]));
  for(const k of Object.keys(ctx)) check(p[k]===ctx[k]);
  check(p.challenge===challenge && Number.isSafeInteger(p.issued) &&
        Number.isSafeInteger(p.expires) && p.expires<=p.issued+30);
  check(["epoch","root","ticket","committed","aborted","action"].includes(p.stage));
  if(p.stage==="epoch") check(p.proof===PIN.epoch);
  return p;
}

// Private PG leg of PORT.finish, after primary D1 read. postBytes are
// b35145a6's canonical {reservation,nonce,d1}; pg is the original plan.pg.
// The separate independent observer MUST join its own D1 and ledger reads.
// This return value alone is never an _OBSERVE receipt.
async function observePost(env,postBytes,pg,stage,proof) {
  let client;
  try {
    check(PIN && CLIENT && AUTHORIZE && valid(pg) &&
      env.G_OBSERVER_PG &&
      postBytes instanceof Uint8Array && postBytes.length<=1024);
    // Version is assigned post-upload. The independent authorizer must
    // authenticate the actual deployment and binding, not echo this hint.
    const version=env.CF_VERSION_METADATA.id;
    check(typeof version==="string" && /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(version)
      && version!=="08a8c511-b743-4850-877d-acacdf7b4f5a" && !/^0[-0]+$/.test(version));
    const post=new TextDecoder("utf-8",{fatal:true,ignoreBOM:true}).decode(postBytes);
    const q=JSON.parse(post);
    check(Object.keys(q).sort().join()==="d1,nonce,reservation" && wire(q)===post &&
          Object.values(q).every(valid));
    const {authority,binding,epoch,ledger,target,peer,tls}=PIN;
    check([authority,binding,epoch,ledger,target,peer,tls].every(valid));
    const challenge=hex(crypto.getRandomValues(new Uint8Array(32)));
    const ctx={version,authority,binding,epoch,ledger,target,post:await hash(post),
      reservation:q.reservation,d1:q.d1,pg};
    const start=Date.now();
    const p=await authorize(ctx,challenge);
    check(p.stage===stage && p.proof===proof);
    const fresh=()=>check(Date.now()>=start && p.issued<=now() && now()<p.expires);
    fresh();
    // One unshared client, transaction-pinned primary, never a cached SELECT.
    // Binding origin TLS and disabled caching require external control proof.
    client=new CLIENT({connectionString:env.G_OBSERVER_PG.connectionString,
      connectionTimeoutMillis:3000,query_timeout:4000});
    await client.connect();
    check((await client.query("BEGIN ISOLATION LEVEL READ COMMITTED READ ONLY")).command==="BEGIN");
    fresh();
    const result=await client.query({text:SQL,values:[p.stage,p.proof,challenge],rowMode:"array"});
    check(result.command==="SELECT" && result.rowCount===1 && result.rows.length===1 &&
      result.rows[0].length===2 && result.rows[0][1]===tls);
    const [line]=result.rows[0];
    check(typeof line==="string" && line.length<=300);
    const fields=line.split("|");
    const [db,principal,actual,stamp,reply]=fields;
    check(fields.length===5 && db===epoch && principal===peer && actual===pg &&
      /^[1-9][0-9]{15}$/.test(stamp) && Number.isSafeInteger(Number(stamp)) &&
      p.issued*1e6<=Number(stamp) && Number(stamp)<p.expires*1e6 &&
      reply===await hash(["g.read.1",challenge,epoch,peer,pg,stamp].join("|")));
    check((await client.query("ROLLBACK")).command==="ROLLBACK");
    const closing=client;
    client=null;
    await closing.end();
    const read=await hash(wire(p)+"|"+reply+"|"+tls);
    fresh();
    return Object.freeze({pg:actual,post:ctx.post,d1:ctx.d1,reservation:ctx.reservation,
      read,expires:p.expires,
      evidence_only:true,admission:false,release:false});
  } catch {
    if(client) { try { await client.end(); } catch {} }
    throw Error("G_OBSERVATION_QUARANTINE_NO_RETRY");
  }
}

// Bind exactly one private PG read to a verified Ledger.before_d1 result.
// Retain this closure only inside the independent observation execution.
// It consumes the same post bytes as Ledger.finish. Never accept a caller
// selected PG digest at the RPC boundary. No authority is returned here.
export async function bindReservedRead(env,reservedBytes) {
  check(PIN && CLIENT && AUTHORIZE && reservedBytes instanceof Uint8Array &&
        reservedBytes.length<=2048);
  const data=new TextDecoder("utf-8",{fatal:true,ignoreBOM:true}).decode(reservedBytes);
  const r=JSON.parse(data);
  check(wire(r)===data && Object.keys(r).sort().join()===
    "challenge,decision,head,intent,inventory,ledger,lock,pg,position,prior,proof,stage" &&
    Number.isSafeInteger(r.position) && r.position>=0 && r.position<=12292 &&
    Object.entries(r).every(([k,v])=>k==="position" || k==="stage" || valid(v)) &&
    r.ledger===PIN.ledger && r.lock===PIN.lock && r.head!==r.prior);
  const reservation=await hash(data);
  let spent=false;
  return async postBytes=>{
    check(!spent);
    spent=true;
    check(postBytes instanceof Uint8Array && postBytes.length<=1024);
    const bytes=postBytes.slice();
    const q=JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(bytes));
    check(q.reservation===reservation && q.nonce!==r.challenge);
    return observePost(env,bytes,r.pg,r.stage,r.proof);
  };
}

// Only the protected PG execution binds env. No public/RPC entrypoint.
export async function observe(env,reservation,post) {
  const once=await bindReservedRead(env,reservation);
  return once(post);
}
