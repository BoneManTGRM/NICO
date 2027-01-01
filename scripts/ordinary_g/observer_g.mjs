// G-only derivative of 761da620981073cc0f60b44a20ca2e26a18290f769f123851b8d113d84b59224.
// No installed entrypoint, signer, binding, recovery, SQL input or retry.
const ENROLLMENT = null;
const VERIFY = null;
const ACCOUNT = "07f4bb66aac7e2cfa26cf2e6c1388520";
const DATABASE = "61ad6a73-d2dd-42e9-85e3-0cf37386a070";
const SCHEMA = "9412e33a5832ad0cdda37e08b5c8dd16f2213617e4bdf9148a91bddccbf0cbd0";
const WITNESS = "8301a76a2a7e4a439b1a4f2739ee1884";
const NS = "9529046194ac44c2af9cb9fe15936559";
const D = "nico.rx.do.2";
const now = () => Math.floor(Date.now()/1000);
const need = ok => { if (!ok) throw Error("quarantine"); };
function hex(s) {
  need(typeof s === "string" && /^[a-f0-9]{64}$/.test(s) && !/^0+$/.test(s));
  return s;
}
const uint = n => { need(Number.isSafeInteger(n) && n>=0); return n; };
const hash = async v => Array.from(new Uint8Array(await crypto.subtle.digest(
  "SHA-256", new TextEncoder().encode(JSON.stringify(v)))),
  b => b.toString(16).padStart(2,"0")).join("");
const cursorHash = v => hash(Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])));
const fields = "pos,previous,checkpoint,phase,serial,slot,packet,evidence";
const first = `INSERT INTO nico_reservations (${fields}) VALUES (?,?,?,?,?,?,?,?)`;
// An old predecessor already has a successor at pos+1. Its UNIQUE failure
// must never be interpreted as confirmation, even for identical bytes.
const next = `INSERT INTO nico_reservations (${fields})
 SELECT pos+1,checkpoint,?,?,?,?,?,? FROM nico_reservations
 WHERE pos=? AND checkpoint=? AND phase=? AND serial=?`;
const read = `SELECT ${fields} FROM nico_reservations WHERE pos=?`;
function meter(r, changes) {
  const m = r.meta;
  need(r.success === true && m.changes === changes &&
       uint(m.rows_read) <= 32 && uint(m.rows_written) <= (changes ? 6 : 0) &&
       (!changes || m.rows_written >= 1) && uint(m.size_after) <= 64000000 &&
       m.total_attempts === 1);
}

// Fresh G library only. No public handler, default enrollment, signer or I/O adapter.
// An authenticated, exclusive execution must deliver only the two exact results
// computed by Ledger.before_d1 and Ledger.finish. No callback from invocation data.
const G = null;
const PORT = null;
const SIGNING_KEY = null;
const randomNonce = () => Array.from(crypto.getRandomValues(new Uint8Array(32)),
  b=>b.toString(16).padStart(2,"0")).join("");
let stateG="idle";

async function checked(reply,stage,pin,keys) {
  const v=structuredClone(reply);
  exact(v,"result signature");
  exact(v.result,keys);
  await authentic(pin,"nico.g.r2.barrier."+stage+".v1",v.result,v.signature);
  return v.result;
}

// Single D1 mutation site shared by receiver, IPC, stop and enrollment.
// The private Python verifier owns the R2 state machine. This side binds
// two protected transport replies to the actual local cursor and D1 tuple.
async function barrier(db,s,c,operation) {
  if(stateG!=="idle") { stateG="dead"; throw Error("quarantine"); }
  stateG="busy";
  need(G && PORT && hex(G.scope)===c.scope && new Set([G.reader,G.observer,G.control].map(hex)).size===3);
  need(operation==="enroll" ? s===null && c.pos===0 && c.previous===G.scope :
       s!==null && c.pos===s.pos+1 && c.previous===s.checkpoint);
  const fresh=()=>need(stateG==="busy" && uint(c.issued)<=now() &&
      now()<uint(c.expiresAt) && c.expiresAt<=c.issued+30);
  fresh();
  const values=tuple(c);
  const prior=async()=>{
    if(s!==null) return current(db,tuple(s));
    const r=await db.withSession("first-primary").prepare(
      "SELECT pos FROM nico_reservations LIMIT 1").run();
    meter(r,0);
    need(r.results.length===0);
  };
  await prior();
  const request={ledger:hex(G.ledger),scope:c.scope,pos:uint(c.pos),prior_cursor:hex(c.previous),
    operation,phase:c.phase,serial:uint(c.serial),nonce:randomNonce(),
    slot:hex(c.slot??c.checkpoint),packet:hex(c.packet??c.checkpoint),
    evidence:hex(c.evidence),checkpoint:hex(c.checkpoint),issued:c.issued,expires:c.expiresAt};
  fresh();
  const pre=await checked(await PORT.reserve(text.encode(canonical(request))),"reserved",G.reader,
    "intent ledger position prior head decision inventory lock challenge pg stage proof");
  need(pre.intent===await ipcHash(request) && pre.ledger===G.ledger && pre.position===c.pos &&
       hex(pre.lock)===hex(G.lock) && hex(pre.prior)!==hex(pre.head) &&
       ["epoch","root","ticket","committed","aborted","action"].includes(pre.stage) && hex(pre.proof) &&
       hex(pre.pg) && hex(pre.decision) && hex(pre.inventory) && hex(pre.challenge));
  await prior();
  const session=db.withSession("first-primary");
  const stmt=s===null ? session.prepare(first).bind(...values) :
    session.prepare(next).bind(...values.slice(2),s.pos,s.checkpoint,s.phase,s.serial);
  fresh();
  meter(await stmt.run(),1);
  await current(db,values);
  const post={reservation:await ipcHash(pre),nonce:randomNonce(),d1:await ipcHash(values)};
  fresh();
  const proof=await checked(await PORT.finish(text.encode(canonical(post)),
      text.encode(canonical(c.phase==="ready"?c:null))),"observed",G.observer,
    "post head completed checkpoint d1 pg read until evidence_only admission release");
  need(proof.post===await ipcHash(post) && proof.head===pre.head && proof.checkpoint===c.checkpoint &&
       hex(proof.completed)!==pre.head && hex(proof.read) &&
       now()<uint(proof.until) && proof.until<=c.expiresAt &&
       proof.d1===post.d1 && proof.pg===pre.pg && proof.evidence_only===true &&
       proof.admission===false && proof.release===false);
  await current(db,values);
  fresh();
  need(now()<proof.until);
  return proof;
}

function completeG() {
  need(stateG==="busy");
  stateG="idle";
}

// VERIFY is deliberately absent. A reviewed independent observer must derive
// this flat transition from authenticated originals and its retained cursor.
// No HTTP/request-to-transition translation is permitted. Never return signatures.
export async function advance(env, originals) {
  try {
    need(ENROLLMENT && typeof VERIFY === "function");
    const p = ENROLLMENT;
    // The binding does not attest its UUID. VERIFY must independently join
    // owner authorization, sole effective binding and current provider version.
    // Version is allocated after upload. Never embed it in its own bundle.
    const version = env.CF_VERSION_METADATA?.id;
    need(p.account === ACCOUNT && p.namespace === NS && p.database === DATABASE &&
         typeof version === "string" && /^[a-f0-9]{8}(-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(version));
    const db = env.NICO_OBSERVER;
    const scope = await hash(["nico.d1.2",ACCOUNT,NS,DATABASE,SCHEMA,"NICO_OBSERVER",
      p.worker,version,hex(p.object),hex(p.epoch),hex(p.coordinator),hex(p.root),hex(p.policy),uint(p.activeUntil)]);
    const q = structuredClone(await VERIFY(originals,scope));
    const x = q.execution;
    need(x.account===ACCOUNT && x.database===DATABASE && x.schema===SCHEMA &&
         x.binding==="NICO_OBSERVER" && x.version===version && x.scope===scope &&
         typeof x.worker==="string" && /^[a-f0-9]{32}$/.test(x.worker) &&
         x.worker!==WITNESS && x.worker!==NS && !/^0+$/.test(x.worker) &&
         x.worker===p.worker);
    const {op,prior:s,issued,expires} = q;
    // The observer, never a runtime input, supplies independent current custody
    // and admission-veto originals. Their opaque commitments enter every link.
    const custody=hex(q.custody), veto=hex(q.veto);
    need(uint(issued)<=now() && now()<uint(expires) && expires<=issued+30);
    const evidence = hex(q.evidence);
    let slot=null, packet=null, t;
    if (op==="enroll") {
      need(s===null && expires<=p.activeUntil);
      t={phase:"ready",serial:0,head:p.epoch,resolution:p.epoch};
    } else {
      need(uint(s.pos)<12292 && uint(s.serial)<=4096 && s.scope===scope);
      const {checkpoint,...state} = s;
      need(hex(checkpoint)===await cursorHash(state));
      if (op==="stop") {
        need(!["stopped","disposed","closed"].includes(s.phase));
        t={phase:"stopped",serial:s.serial};
      } else if (op==="reserve") {
        need(["ready","abort_only"].includes(s.phase) && s.serial<4096);
        const r=q.row;
        need(Array.isArray(r) && r.length===15 && r[0]===D && r[1]===p.object &&
          r[2]===p.epoch && r[5]===s.serial+1 && r[6]===s.head &&
          r[10]===p.coordinator && r[11]===s.resolution &&
          uint(r[13])<=issued && r[14]===expires && expires<=r[13]+30 &&
          expires<=p.activeUntil && q.root===p.root);
        hex(r[4]); hex(r[9]); hex(q.challenge);
        slot=hex(r[7]); packet=hex(r[8]);
        // p.root is the immutable enrollment anchor. The actual consent root
        // is assigned after sign-in. The barrier independently checks its slot
        // against the root fixed in the signed, committed first reservation.
        const boundRoot=s.serial ? hex(q.boundRoot) : null;
        const kind=r[3], action=r[12];
        if (!s.serial) {
          need(kind==="roots" && action==="roots" &&
               slot===await hash([p.epoch,"roots","only-root"]));
        } else if (kind==="tickets") {
          need(action==="tickets" && s.phase==="ready" &&
               slot===await hash([p.epoch,kind,boundRoot,hex(q.previous),
                 q.replaces==="first" ? "first" : hex(q.replaces)]));
        } else {
          need(kind==="actions" && ["approve","en","es-MX","confirm","close","expire","abort"].includes(action));
          need(slot===await hash([p.epoch,kind,boundRoot,action,hex(q.subject)]));
          if (s.phase==="abort_only") need(action==="abort" && q.subject===s.ticket);
          else need(action!=="abort");
        }
        if (r[5]>4080) need(kind==="actions" && ["confirm","close","expire","abort"].includes(action));
        t={phase:"pending",serial:r[5],head:await hash(r),action,
           ticket:kind==="tickets" ? hex(q.ticket) : null,
           ticketExpiry:kind==="tickets" ? uint(q.ticketExpiry) : null,
           challenge:q.challenge};
        if (kind==="tickets") need(t.ticketExpiry>=expires && t.ticketExpiry<=issued+30);
      } else if (op==="decide") {
        need(s.phase==="pending" && q.head===s.head && expires<=p.activeUntil);
        const abort=q.outcome==="expired-ticket-aborted-no-effect";
        need(abort ? s.ticket!==null && issued>=s.ticketExpiry : q.outcome==="exact-committed");
        t={phase:"decided",serial:s.serial,head:s.head,decision:hex(q.decision),
           ticket:abort ? s.ticket : null,close:s.action==="close"};
      } else if (op==="seal") {
        // Stage the exact signed resolve document only after durable decision.
        // VERIFY recomputes digest([document, signature.hex()]) as in bridge.
        need(s.phase==="decided" && q.decision===s.decision && expires<=p.activeUntil);
        t={phase:s.close ? "closed" : s.ticket ? "abort_only" : "ready",
           serial:s.serial,head:s.head,ticket:s.ticket,resolution:hex(q.resolution)};
        need(t.resolution!==p.epoch);
      } else if (op==="freeze") {
        need(s.phase==="ready" && s.serial>0 && s.serial<4096 && expires<=p.activeUntil &&
             q.head===s.head && q.resolution===s.resolution);
        t={phase:"frozen",serial:s.serial,reason:hex(q.reason),due: uint(q.deadlineUs)};
        need(t.due>0);
      } else if (op==="retired") {
        need(s.phase==="frozen" && q.reason===s.reason && expires<=p.activeUntil);
        t={phase:"retired",serial:s.serial,reason:s.reason,due:s.due};
      } else if (op==="due") {
        need(s.phase==="retired" && q.reason===s.reason && q.counter===s.serial+1 &&
             q.attempt===1 && issued*1000000>=s.due && expires===issued+30);
        // Sorted keys reproduce terminal._intent's canonical request bytes.
        const request = await hash({action:hex(q.action),attempt:1,challenge:hex(q.challenge),
          counter:q.counter,expires,job:hex(q.job),reason:s.reason});
        need(request===q.request);
        slot=await hash(["terminal-only-v1",p.epoch,p.root,s.reason]);
        packet=hex(q.action);
        t={phase:"due",serial:q.counter,request:hex(q.request),expires};
      } else if (op==="burned") {
        need(s.phase==="due" && q.request===s.request && expires<=s.expires);
        t={phase:"burned",serial:s.serial,request:s.request};
      } else {
        need(op==="disposed" && s.phase==="burned" && q.request===s.request);
        t={phase:"disposed",serial:s.serial};
      }
    }
    const state={scope,custody,veto,issued,expiresAt:expires,pos:s===null ? 0 : s.pos+1,previous:s===null ? scope : s.checkpoint,
                 evidence,slot,packet,...t};
    const checkpoint=await cursorHash(state);
    need(!["reserve","decide"].includes(op) || (op==="reserve" ? t.action===q.row[12] :
      ["exact-committed","expired-ticket-aborted-no-effect"].includes(q.outcome)));
    const operation=op==="reserve"?t.action:op==="decide"?q.outcome:op;
    await barrier(db,s,{...state,checkpoint},operation);
    completeG();
    return Object.freeze({...state,checkpoint});
  } catch {
    stateG="dead";
    throw Error("observer_uncertain_quarantine_no_retry");
  }
}

// Private Ordinary entry, called only inside the independently controlled
// observer. No fetch, public RPC, SQL input, key material or caller-selected
// signer. The reviewed origin PUBLIC pin is installed offline before upload.
const IPC_ORIGIN = null;
const OBSERVER = "3e8e1c47934246ee9705290c7ee7a517";
const TRANSPORT = "6cd43653eda2af4a8c411a271068bf805c050029b594ab58646aa23125633a56";
const PROFILE = new Set([
  "open","begin_consent","begin_oauth","bind_callback","consume_continuation",
  "restore_intake","accept_intake","recover_accept","recover_resume",
  "recover_progress","recover_download","progress","download_en","download_es_MX",
  "prepare_pair","activate_pair"
]);
const text = new TextEncoder();
const canonical = v => JSON.stringify(v, (_,x) => x && typeof x === "object" && !Array.isArray(x)
  ? Object.fromEntries(Object.keys(x).sort().map(k=>[k,x[k]])) : x);
const ipcHash = v => hash(JSON.parse(canonical(v)));
function exact(v, keys) {
  need(v && Object.getPrototypeOf(v)===Object.prototype &&
       canonical(Object.keys(v).sort())===canonical(keys.split(" ").sort()));
}
function bytes(s, n) {
  need(typeof s==="string" && s.length===n*2 && /^[0-9a-f]+$/.test(s));
  return Uint8Array.from(s.match(/../g), b=>parseInt(b,16));
}
function message(domain, doc) {
  const b=text.encode(domain+"\0"+canonical(doc));
  need(b.length<=8192);
  return b;
}
async function authentic(key, domain, doc, signature) {
  const pub=await crypto.subtle.importKey("raw",bytes(hex(key),32),"Ed25519",false,["verify"]);
  need(await crypto.subtle.verify("Ed25519",pub,bytes(signature,64),message(domain,doc)));
}
async function enrollment(env, e, signature, stopping=false) {
  exact(e,"account worker database namespace schema transport version owner scope instance launch frame origin issuer storage catalog keys issued expires object epoch coordinator root policy custody module");
  need(e.account===ACCOUNT && e.worker===OBSERVER && e.database===DATABASE && e.namespace===NS &&
       e.schema===SCHEMA && e.transport===TRANSPORT && e.owner===235159333 &&
       e.version===env.CF_VERSION_METADATA.id && typeof e.version==="string" &&
       /^[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}$/.test(e.version) &&
       e.version!=="08a8c511-b743-4850-877d-acacdf7b4f5a" &&
       e.version!=="00000000-0000-0000-0000-000000000000");
  need(Array.isArray(e.keys) && e.keys.length===6 && e.keys[0]===hex(IPC_ORIGIN) &&
       new Set(e.keys.map(hex)).size===6);
  for(const k of "launch frame origin issuer storage catalog object epoch coordinator root policy custody module".split(" ")) hex(e[k]);
  need(Array.isArray(e.instance) && e.instance.length===6 && e.instance.every(i=>uint(i)>0) &&
       Array.isArray(e.scope) && e.scope.length===7 && hex(e.scope[0]) && hex(e.scope[2]) &&
       typeof e.scope[1]==="string" && /^[a-f0-9]{40}$/.test(e.scope[1]) && !/^0+$/.test(e.scope[1]) &&
       canonical(e.scope.slice(3))===canonical(e.instance.slice(0,4)));
  need(uint(e.issued)<=now() && (stopping || now()<uint(e.expires)) && e.expires<=e.issued+3600);
  await authentic(IPC_ORIGIN,"nico.ipc.enroll.v1",e,signature);
  need(e.root===await hash(["nico.g.root-authority.v1",e.keys[5],e.scope]));
  return hash(["nico.d1.2",ACCOUNT,NS,DATABASE,SCHEMA,"NICO_OBSERVER",OBSERVER,e.version,
               e.object,e.epoch,e.coordinator,e.root,e.policy,e.expires]);
}
async function current(db, values) {
  const r=await db.withSession("first-primary").prepare(
    "SELECT "+fields+" FROM nico_reservations ORDER BY pos DESC LIMIT 1").run();
  meter(r,0);
  need(r.results.length===1 && fields.split(",").every((k,i)=>r.results[0][k]===values[i]));
}
const tuple = s => fields.split(",").map(k=>s[k]);

// Neither the core nor the coordinator can inject this execution context.
// Keep this function private to the observer bundle. 'authority' is a
// non-extractable CryptoKey held there. No raw signing callback.
export async function ordinaryIPC(env, input) {
  try {
    need(typeof SIGNING_KEY==="function" && G && PORT);
    const {enrolled:e, seal, request:r, decision:p, signature, prior:s}=structuredClone(input);
    const scope=await enrollment(env,e,seal), pin=await ipcHash(e);
    exact(r,"kind enrollment launch owner scope operation subject nonce challenge");
    need(r.kind==="ordinary_ipc" && r.enrollment===pin && r.launch===e.launch &&
         r.owner===e.owner && canonical(r.scope)===canonical(e.scope) &&
         ["open","accept_intake","prepare_pair","activate_pair"].includes(r.operation) && PROFILE.has(r.operation) && hex(r.subject) && hex(r.nonce)!==hex(r.challenge));
    exact(p,"request pos serial issued expires permit custody previous veto evidence head resolution");
    need(canonical(p.request)===canonical(r) && p.permit===true && p.custody===e.custody);
    for(const k of ["previous","head","resolution","veto","evidence"]) hex(p[k]);
    const fresh=()=>need(uint(p.issued)>=e.issued && p.issued<=now() && now()<uint(p.expires)
      && p.expires<=Math.min(p.issued+30,e.expires));
    fresh();
    await authentic(e.keys[3],"nico.ipc.decision.v1",p,signature);
    const db=env.NICO_OBSERVER;
    const {pos,serial}=p;
    need(uint(pos)>=1 && pos<=12236 && uint(serial)<=4080);
    // Never bootstrap the receiver, replace enrollment or mint a root here.
    need(s && s.scope===scope && s.phase==="ready" && uint(s.pos)+1===pos &&
         s.checkpoint===p.previous && s.serial===serial && s.head===p.head &&
         s.resolution===p.resolution && s.custody===e.custody);
    const {checkpoint:previous,...rest}=s;
    need(await cursorHash(rest)===previous);
    if(r.operation==="open"){
      need(pos===1 && serial===0 && r.subject===e.launch && s.previous===scope &&
           s.slot===null && s.packet===null);
    } else {
      need(pos>1);
      if(r.operation==="accept_intake") need(pos===2 && serial===0);
      else need(serial>0);
      // An unrelated 'ready' cursor cannot replace the enrolled open.
      const opened=await db.withSession("first-primary").prepare(read).bind(1).run();
      meter(opened,0);
      need(opened.results.length===1 && opened.results[0].phase==="ready" &&
           opened.results[0].slot===await hash(["ipc.slot",pin,"open"]));
    }
    await current(db,tuple(s));
    if(!serial) need(p.head===e.epoch && p.resolution===e.epoch);
    else need(p.head!==e.epoch && p.resolution!==e.epoch);
    const state={scope,custody:e.custody,veto:p.veto,issued:p.issued,expiresAt:p.expires,
      pos,previous:p.previous,phase:"ready",serial,head:p.head,resolution:p.resolution,
      slot:await hash(["ipc.slot",pin,pos===1?"open":r.nonce]),
      packet:await hash(["ipc.challenge",pin,r.challenge]),evidence:await ipcHash(p)};
    const checkpoint=await cursorHash(state);
    const cursor={...state,checkpoint}, values=tuple(cursor);
    need([G.reader,G.observer,G.control].every(k=>!e.keys.includes(hex(k))));
    fresh();
    const final=await barrier(db,s,cursor,r.operation);
    const receipt={decision:p,signature,checkpoint};
    const claim={ledger:G.ledger,completed:final.completed,checkpoint,post:final.post,
      evidence:cursor.evidence,until:final.until,challenge:randomNonce(),receipt:await ipcHash(receipt)};
    fresh();
    const spent=await checked(await PORT.claim(text.encode(canonical(claim))),"claim",G.control,
      "ledger completed checkpoint post evidence until challenge receipt");
    need(canonical(spent)===canonical(claim) && now()<final.until);
    fresh();
    const authority=await SIGNING_KEY(e.keys[2]);
    await current(db,values);
    need(stateG==="busy" && authority.type==="private" && authority.algorithm.name==="Ed25519" &&
         authority.extractable===false && authority.usages.join()==="sign");
    fresh();
    need(now()<final.until);
    const domain="nico.ipc.committed.v1";
    const proof=new Uint8Array(await crypto.subtle.sign("Ed25519",authority,message(domain,receipt)));
    const signed=Array.from(proof,b=>b.toString(16).padStart(2,"0")).join("");
    await authentic(e.keys[2],domain,receipt,signed);
    await current(db,values);
    fresh();
    need(now()<final.until);
    // The independent coordinator must retain this cursor before releasing
    // only (canonical receipt bytes, 64 signature bytes) on the readback port.
    completeG();
    return {cursor,raw:canonical(receipt),signature:signed};
  } catch {
    stateG="dead";
    throw Error("ipc_quarantine_no_retry");
  }
}

// Revocation is terminal for this epoch. Use only after blocking new decisions
// and independently retaining the deny record. No resolution of pending work.
export async function stopIPC(env, input) {
  try {
    const {enrolled:e,seal,stop,signature,prior:s}=structuredClone(input);
    const scope=await enrollment(env,e,seal,true);
    exact(stop,"enrollment previous reason issued expires");
    need(stop.enrollment===await ipcHash(e) && stop.previous===hex(s.checkpoint) &&
         s.scope===scope && s.phase==="ready" && uint(s.pos)<12292 && hex(stop.reason));
    const {checkpoint,...state}=s;
    need(await cursorHash(state)===checkpoint);
    await authentic(IPC_ORIGIN,"nico.ipc.stop.v1",stop,signature);
    const db=env.NICO_OBSERVER;
    await current(db,tuple(s));
    const denied={scope,custody:e.custody,veto:stop.reason,issued:uint(stop.issued),
      expiresAt:uint(stop.expires),pos:s.pos+1,previous:checkpoint,phase:"stopped",
      serial:s.serial,slot:null,packet:null,evidence:await ipcHash(stop)};
    const cursor={...denied,checkpoint:await cursorHash(denied)};
    need(stop.issued<=now() && now()<stop.expires && stop.expires<=stop.issued+30);
    await barrier(db,s,cursor,"stop");
    completeG();
    return cursor;
  } catch {
    stateG="dead";
    throw Error("ipc_stop_unconfirmed_no_retry");
  }
}

// Sole position-zero transition. Match the existing advance(enroll) shape
// exactly, including the original D1 scope and null grant columns. Neither
// an empty D1 read nor a restored head can authorize this operation.
export async function enrollIPC(env,input) {
  try {
    const {enrolled:e,seal,genesis:g,signature}=structuredClone(input);
    const scope=await enrollment(env,e,seal);
    exact(g,"enrollment scope issued expires custody veto evidence challenge");
    need(g.enrollment===await ipcHash(e) && g.scope===scope && g.custody===e.custody &&
         hex(g.veto) && hex(g.challenge) && hex(g.evidence));
    await authentic(e.keys[3],"nico.ipc.genesis.v1",g,signature);
    const state={scope,custody:e.custody,veto:g.veto,issued:uint(g.issued),
      expiresAt:uint(g.expires),pos:0,previous:scope,evidence:await ipcHash(g),
      slot:null,packet:null,phase:"ready",serial:0,head:e.epoch,resolution:e.epoch};
    const cursor={...state,checkpoint:await cursorHash(state)};
    const db=env.NICO_OBSERVER;
    need(e.issued<=g.issued && g.issued<=now() && now()<g.expires &&
         g.expires<=Math.min(g.issued+30,e.expires));
    await barrier(db,null,cursor,"enroll");
    need(now()<g.expires);
    completeG();
    return cursor;
  } catch {
    stateG="dead";
    throw Error("ipc_enrollment_uncertain_no_retry");
  }
}

// Internal independent D1 leg of the quiescent-prefix attestation.
// Comparisons only. Never restore from a supplied tip or release a signature.
export async function comparePrefix(env,ctx) {
  try {
    need(G && PORT && ctx.scope===hex(G.ledger) && ctx.lock===hex(G.lock) &&
      hex(ctx.challenge) && hex(ctx.records) && uint(ctx.position)<12292 &&
      ctx.count===2*(ctx.position+1)+(ctx.position>=1?1:0));
    const db=env.NICO_OBSERVER;
    let chain=await hash(["nico.g.d1.prefix.v1",ctx.scope]);
    let previous=hex(G.scope), last;
    // At most 39 indexed pages for the entire allowed prefix. Do not
    // relax the original point-read or mutation budgets for live traffic.
    let pos=0;
    const session=db.withSession("first-primary");
    while(pos<=ctx.position) {
      const count=Math.min(320,ctx.position-pos+1);
      const result=await session.prepare("SELECT "+fields+
        " FROM nico_reservations WHERE pos>=? ORDER BY pos LIMIT ?").bind(pos,count).run();
      const m=result.meta;
      need(result.success===true && result.results.length===count && m.total_attempts===1 &&
           m.changes===0 && m.rows_written===0 && uint(m.rows_read)<=count+32 &&
           uint(m.size_after)<=64000000);
      for(const row of result.results) {
        need(row.pos===pos && row.previous===previous);
        previous=hex(row.checkpoint);
        last=tuple(row);
        chain=await hash([chain,await hash(last)]);
        pos++;
      }
    }
    need(chain===hex(ctx.d1_chain) && previous===ctx.checkpoint &&
      last[3]==="ready" && await hash(last)===ctx.d1);
    await current(db,last);
    return Object.freeze({challenge:ctx.challenge,d1_chain:chain,checkpoint:previous,
      admission:false,release:false});
  } catch {
    stateG="dead";
    throw Error("prefix_quarantine_no_retry");
  }
}
