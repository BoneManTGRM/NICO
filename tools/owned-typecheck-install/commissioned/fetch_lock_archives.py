import base64, concurrent.futures, hashlib, json, pathlib, re, sys, urllib.request
class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, hdrs, newurl):
        return None
src=pathlib.Path(sys.argv[1]).read_bytes()
assert hashlib.sha1(f"blob {len(src)}\0".encode()+src).hexdigest()=="7a4616bbd023f531925ec77f63614c80dc7e94c3"
locked=json.loads(src)["packages"]
def allowed(values,value):
    return values is None or ("!"+value not in values and (value in values or all(x.startswith("!") for x in values)))
selected={}
for path,entry in locked.items():
    if not path:
        continue
    sri=entry["integrity"]
    url=entry["resolved"]
    assert re.fullmatch(r"https://registry\.npmjs\.org/[A-Za-z0-9@._+%/-]+\.tgz",url)
    assert re.fullmatch(r"sha512-[A-Za-z0-9+/]{86}==",sri)
    assert not entry.get("link")
    if all(allowed(entry.get(k),v) for k,v in (("cpu","x64"),("os","linux"),("libc","glibc"))):
        selected[path]=(url,sri)
    else:
        assert entry["optional"] is True
assert len(locked)==64 and len(selected)==35
out=pathlib.Path(sys.argv[2])
out.mkdir(mode=0o700,exist_ok=False)
def fetch(pair):
    url,sri=pair
    expected=base64.b64decode(sri[7:],validate=True)
    name=expected.hex()+".tgz"
    part=out/(name+".part")
    req=urllib.request.Request(url,headers={"Accept-Encoding":"identity","User-Agent":"NICO build input verifier"})
    opener=urllib.request.build_opener(NoRedirect())
    with opener.open(req,timeout=20) as response, part.open("xb") as dest:
        assert response.status==200 and response.geturl()==url
        dig=hashlib.sha512()
        dig256=hashlib.sha256()
        count=0
        for b in iter(lambda:response.read(65536),b""):
            count+=len(b)
            assert count<=100*1024**2
            dig.update(b); dig256.update(b); dest.write(b)
    assert count>0 and dig.digest()==expected
    part.rename(out/name)
    return (pair,{"name":name,"bytes":count,"sha256":dig256.hexdigest(),"integrity":sri,"url":url})
pairs=sorted(set(selected.values()))
assert len({sri for url,sri in pairs})==len(pairs)
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
    files=dict(pool.map(fetch,pairs))
assert sum(v["bytes"] for v in files.values())<=150*1024**2
doc={"schema":"nico.owned-typegen-npm-archives.v1","platform":"linux-x64-glibc","target_commit":"faaa10b037eb58e4175561b96dadf0d929764df4","lock_git_blob":"7a4616bbd023f531925ec77f63614c80dc7e94c3","entries":{p:files[i] for p,i in selected.items()}}
(out/"manifest.json").write_text(json.dumps(doc,sort_keys=True,separators=(",",":"))+"\n")
print(f"Verified {len(files)} official registry archives for {len(selected)} lock entries; {sum(v['bytes'] for v in files.values())} bytes, no execution")
