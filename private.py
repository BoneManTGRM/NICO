"""TH01. Only the prepare phase has network. No history mounted there."""
import base64, hashlib, json, os, re, subprocess, sys, tempfile
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, "/code")
BIN = "379a9a7c66ec0494c0ce4b00dfdfe5173e3f9138fc2adf2efca6d6930c79c749"
ENGINE = "e3817d5378b54f86967a782b0ff127e5f7e9c347caa63c4648f8683024acf0f1"
EXE = Path("/tools/trufflehog")


def need(ok):
    if not ok:
        raise ValueError


def sha(data):
    return hashlib.sha256(data).hexdigest()


def prepare():
    os.environ["NICO_SCANNER_INSTALL_DIR"] = "/tools"
    import install_hosted_scanner_binaries as install
    tool, = [t for t in install.TOOLS if t["name"]=="trufflehog"]
    need(tool["default_tag"]=="v3.95.0")
    install._install_direct_pinned_asset(tool,"v3.95.0")
    need(sha(EXE.read_bytes())==BIN)
    subprocess.run([sys.executable,"-I","-m","pip","--disable-pip-version-check","install",
                    "--no-cache-dir","--retries","0","--no-deps","--only-binary=:all:",
                    "--require-hashes","--target=/tools","-r","/code/crypto.lock"],check=True)


def observe(head,tree,run,inventory,ref_count,tip_count,graph_hash):
    sys.path.insert(1,"/tools")
    import audit_rejection_envelope as original
    import security_audit_gate as gate
    import sanitize_security_audit_trufflehog as sanitizer
    from cryptography.hazmat.primitives import hashes,serialization
    from cryptography.hazmat.primitives.asymmetric import padding,rsa
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM
    canonical,b64 = original.canonical,original.b64
    need(original.__version__=="51.0.1" and sha(original.PUBLIC_PEM)==original.PEM_SHA)
    key=serialization.load_pem_public_key(original.PUBLIC_PEM)
    need(isinstance(key,rsa.RSAPublicKey) and key.key_size==3072)
    need(sha(key.public_bytes(serialization.Encoding.DER,serialization.PublicFormat.SubjectPublicKeyInfo))==original.KID)
    need(sha(EXE.read_bytes())==BIN)
    env=dict(PATH="/usr/local/bin:/usr/bin:/bin", HOME="/tmp", GIT_TERMINAL_PROMPT="0",
             GIT_ALLOW_PROTOCOL="file",GIT_NO_REPLACE_OBJECTS="1",GIT_CONFIG_NOSYSTEM="1")
    def cmd(*args):
        return subprocess.check_output(args,env=env,cwd="/history",timeout=60,stderr=subprocess.DEVNULL).strip()
    version=subprocess.check_output([EXE,"--version"],env=env,cwd="/tmp",timeout=10,stderr=subprocess.STDOUT)
    need(re.fullmatch(rb"(?:trufflehog )?v?3[.]95[.]0",version.strip()))
    graph=set(cmd("git","rev-list","--all").splitlines())
    need(sha(b"".join(x+b"\n" for x in sorted(graph)))==graph_hash)
    tips=cmd("git","for-each-ref","--format=%(objectname)").splitlines()
    need(len(set(tips))==len(tips)==int(tip_count))
    with tempfile.TemporaryDirectory(dir="/dev/shm") as d:
        root=Path(d)
        raw,err=root/"stdout",root/"stderr"
        with raw.open("xb") as stdout,err.open("xb") as stderr:
            result=subprocess.run([EXE,"git","file:///history","--json","--no-update","--no-verification"],
                                  cwd="/tmp",env=env,stdout=stdout,stderr=stderr,timeout=1200)
        need(result.returncode in (0,183) and raw.stat().st_size<=100*1024**2 and err.stat().st_size<=8*1024**2)
        with err.open("rb") as stream:
            for line in stream:
                if line.strip():
                    item=json.loads(line)
                    need(item.get("level") in ("info","debug") and not item.get("error"))
        summary=sanitizer.capture(raw,err,result.returncode,root)
        raw.unlink()
        err.unlink()
        need(summary["status"]=="completed" and 177<=summary["finding_count"]<=8192)
        locations=[]
        tool=gate._trufflehog(root,require_sanitized=True,locations=locations)
        need(tool["status"]=="completed" and tool["engine_history"]==dict(count=177,sha256=ENGINE)
             and tool["finding_count"]==summary["finding_count"] and tool["blocking"]==len(locations)<=64)
        selected=Counter(t[:5] for t in locations)
        pool=defaultdict(list)
        with (root/"trufflehog.json").open("rb") as stream:
            for record in stream:
                row=json.loads(record)
                g=row["SourceMetadata"]["Data"]["Git"]
                ident=(g.get("commit"),g.get("file"),g.get("line"),row.get("DetectorType"),row["Verified"])
                if ident in selected:
                    # Full sanitized occurrence commitment. Never retain the individual value hash.
                    pool[ident].append(sha(b"nico-th01-row\0"+canonical(row)))
        need(set(pool)==set(selected))
        groups=[]
        for ident,count in selected.items():
            commit,path,line,detector,verified=ident
            need(re.fullmatch("[0-9a-f]{40}",commit) and 0<len(path)<=4096 and 0<line<2**31
                 and (detector is None or 0<=detector<2**31))
            # No inference about which archive member, line or diff side supplied a finding.
            need(commit.encode() in graph)
            source=cmd("git","rev-parse","--verify",commit+"^{tree}").decode()
            need(re.fullmatch("[0-9a-f]{40}",source))
            blob=None
            listing=cmd("git","--literal-pathspecs","ls-tree","-z",commit,"--",path)
            if listing:
                info,name=listing.split(b"\t",1)
                need(name==path.encode()+b"\0")
                if re.fullmatch(rb"100(?:644|755) blob [0-9a-f]{40}",info):
                    blob=info.split()[2].decode()
            need(len(pool[ident])>=count)
            groups.append([commit,source,blob,sha(b"nico-path-v1\0"+path.encode()),line,detector,
                           verified,count,sorted(pool[ident]) if len(pool[ident])==count else None])
        data=canonical(groups)
        need(len(data)<=32768)
        scope=dict(repo=1282576027,actor=235159333,ref="refs/heads/qualification/trufflehog-evidence-01",
                   workflow=original.WORKFLOW,job="observation",event="workflow_dispatch",
                   head=head,tree=tree,run=run,attempt="1",inventory=inventory,refs=int(ref_count),
                   tips=int(tip_count),graph=graph_hash,binary=BIN,version="3.95.0",engine=ENGINE,
                   summary=tool["summary_artifact_hash"],total=tool["finding_count"],
                   blocked=len(locations),release=False)
        aad=b64(canonical(dict(alg="RSA-OAEP-256",enc="A256GCM",kid=original.KID,nico_th01=scope)))
        cek,iv=AESGCM.generate_key(bit_length=256),os.urandom(12)
        wrapped=key.encrypt(cek,padding.OAEP(mgf=padding.MGF1(hashes.SHA256()),algorithm=hashes.SHA256(),label=None))
        sealed=AESGCM(cek).encrypt(iv,data.ljust(32768,b" "),aad)
        token=b".".join([aad,b64(wrapped),b64(iv),b64(sealed[:-16]),b64(sealed[-16:])])
    Path("/out/receipt.jwe").write_bytes(token)
    Path("/out/summary").write_bytes(canonical(scope))


if __name__=="__main__":
    os.umask(0o077)
    if sys.argv[1:]==["prepare"]:
        prepare()
    elif sys.argv[1]=="observe":
        observe(*sys.argv[2:])
    else:
        raise SystemExit(1)
