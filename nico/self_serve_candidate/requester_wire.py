"""Finite local requester protocol. No client path, arbitrary headers or DB primitives."""
import asyncio
from hashlib import sha256
import json
from pathlib import Path
import re
import socket
import stat
import struct
from urllib.parse import parse_qsl

from .direct_return import COOKIE, PROTOCOL
from .oauth_state import TOKEN
from .requester_gateway import _SESSION, _BINDING
from .run_identity import is_requester_run_id

ROOT = Path("/run/nico-ordinary")
ADDRESS = ROOT / "exchange"
CORE, TLS = 10001, 10002
MAX_PDF = 16 * 1024 * 1024
MAX_FRAME = 16384
# Browser capability names. Preparation/activation/revocation are deliberately
# absent. Only the existing core native issuer holds those operations.
OPS = {
    "begin_consent": "sign-in", "begin_oauth": "railway-start",
    "bind_callback": "railway-callback", "consume_continuation": "complete",
    "restore_intake": "prefill", "accept_intake": "accept",
    "recover_accept": "recover", "recover_resume": "recover",
    "recover_progress": "recover", "recover_download": "recover",
    "progress": "progress", "download_en": "download", "download_es_MX": "download",
}


def need(value):
    if not value:
        raise ValueError("requester unavailable")


def digest(b):
    return sha256(b).hexdigest()


def encode(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False,
                      ensure_ascii=False).encode("utf-8")


def decode(b):
    def unique(items):
        result = dict(items)
        need(len(result) == len(items))
        return result
    result = json.loads(b.decode("utf-8"), object_pairs_hook=unique)
    need(type(result) is dict)
    return result


def packet(obj):
    raw = encode(obj)
    need(0 < len(raw) <= MAX_FRAME)
    return struct.pack("!I", len(raw)) + raw


async def read(reader):
    length, = struct.unpack("!I", await reader.readexactly(4))
    need(0 < length <= MAX_FRAME)
    raw = await reader.readexactly(length)
    result = decode(raw)
    need(encode(result) == raw)
    return result


def credentials(sock, pid, uid):
    need(sock.family == socket.AF_UNIX and sock.type == socket.SOCK_STREAM)
    observed = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    need(observed == (pid, uid, uid))


def custody():
    for path, mode in ((ROOT, 0o711), (ADDRESS, 0o660)):
        s = path.lstat()
        need(s.st_uid == 0 and s.st_gid == (TLS if path == ADDRESS else 0) and stat.S_IMODE(s.st_mode) == mode)
        need(stat.S_ISDIR(s.st_mode) if path == ROOT else stat.S_ISSOCK(s.st_mode))
    return [s.st_dev, s.st_ino]


def check(call, *, core=True):
    need(set(call) == {"op", "handles", "fields"})
    op, handles, fields = call["op"], call["handles"], call["fields"]
    step = OPS[op]
    need(type(handles) is dict and type(fields) is dict and len(encode(fields)) <= 4096)
    allowed = {"railway-start": set(), "railway-callback": {_BINDING},
               "complete": {COOKIE, _SESSION}}.get(step, {_SESSION})
    need(set(handles) <= allowed and all(TOKEN.fullmatch(v) for v in handles.values()))
    if step == "railway-start":
        need(set(fields) == {"launch"} and TOKEN.fullmatch(fields["launch"]))
    elif step == "railway-callback":
        need(_BINDING in handles and set(fields) == {"code", "state"}
             and re.fullmatch(r"[A-Za-z0-9._~-]{1,256}", fields["code"])
             and TOKEN.fullmatch(fields["state"]))
    elif step in ("complete", "prefill"):
        need(not fields and (step != "complete" or COOKIE in handles))
    else:
        # Enforce the field vocabulary before IPC. Import application models
        # only inside the core, before observation or any stateful operation.
        keys = {
            "sign-in": {"repository","full_name","launch_id","permission_attested","terms_shown","locale"},
            "accept": {"handoff_id","terms_shown","locale"},
            "recover": {"action","run_id","locale","handoff_id","terms_shown"},
            "progress": {"run_id","buffered_pdf"},
            "download": {"run_id","locale"},
        }
        need(set(fields) <= keys[step])
        for name, value in fields.items():
            if name == "buffered_pdf" and value is not None:
                need(type(value) is dict and set(value) == {"locale","sha256"}
                     and value["locale"] in ("en","es-MX") and re.fullmatch("[a-f0-9]{64}", value["sha256"]))
            else:
                need(value is None or type(value) in (str, bool))
        if not core:
            return step
        from .prefill_http import IntakeForm, AcceptForm, RecoveryForm
        from .requester_reports import _ProgressForm, _PdfForm
        model = {"sign-in": IntakeForm, "accept": AcceptForm, "recover": RecoveryForm,
                 "progress": _ProgressForm, "download": _PdfForm}[step]
        form = model.model_validate(fields, strict=True)
        if step == "recover":
            need(op == "recover_" + form.action)
            need((form.handoff_id is not None) == (form.action == "accept")
                 and (form.terms_shown is not None) == (form.action == "accept"))
        if step == "download":
            need(op == ("download_en" if form.locale == "en" else "download_es_MX"))
    return step


async def from_browser(step, headers, query, receive):
    # Only reached after the original exact TLS host, origin, fetch and cookie gates.
    h = dict(headers)
    handles = {}
    if b"cookie" in h:
        for pair in h[b"cookie"].decode("ascii").split("; "):
            k, v = pair.split("=", 1)
            need(k not in handles)
            handles[k] = v
    data = bytearray()
    while True:
        event = await receive()
        need(event["type"] == "http.request")
        chunk = event.get("body", b"")
        need(len(data)+len(chunk) <= 4096)
        data.extend(chunk)
        if not event.get("more_body"):
            break
    mime = h.get(b"content-type", b"").split(b";")[0].strip()
    if step == "railway-start":
        need(mime == b"application/x-www-form-urlencoded" and len(data) == 50
             and data.startswith(b"launch="))
        fields = {"launch": data[7:].decode("ascii")}
    elif step == "railway-callback":
        need(not data and 0 < len(query) <= 1024)
        pairs = parse_qsl(query.decode("ascii"), strict_parsing=True, keep_blank_values=True,
                          max_num_fields=2, errors="strict")
        need(len(pairs) == 2)
        fields = dict(pairs)
    elif step in ("complete", "prefill"):
        need(not data)
        fields = {}
    else:
        need(mime == b"application/json")
        fields = decode(data)
    if step == "recover":
        op = "recover_" + fields["action"]
    elif step == "download":
        op = {"en": "download_en", "es-MX": "download_es_MX"}[fields["locale"]]
    else:
        op, = [k for k, v in OPS.items() if v == step]
    call = dict(op=op, handles=handles, fields=fields)
    need(check(call, core=False) == step)
    return call


def response(meta, body, call):
    need(set(meta) == {"status", "location", "cookies", "mime", "language", "file", "size", "digest"})
    status = meta["status"]
    need(type(status) is int and status in (200, 204, 303, 400, 401, 403, 404, 409, 413, 415, 503))
    need(meta["size"] == len(body) and meta["digest"] == digest(body))
    need(type(meta["cookies"]) is list and len(meta["cookies"]) <= 2)
    need(meta["language"] in (None, "en", "es-MX"))
    need(bool(meta["location"]) == (status == 303))
    if meta["mime"] == "application/pdf":
        need(status == 200 and body.startswith(b"%PDF-") and len(body) <= MAX_PDF)
        match = re.fullmatch(r'attachment; filename="nico-(comprun_5251[0-9a-f]{28})-(en|es-MX)\.pdf"', meta["file"])
        need(match and match[2] == meta["language"])
        if call["op"] != "consume_continuation":
            need(call["op"] in ("download_en", "download_es_MX") and
                 (match[1], match[2]) == (call["fields"]["run_id"], call["fields"]["locale"]))
    else:
        need(meta["file"] is None and len(body) <= 16384)
        if status in (204, 303):
            need(not body)
        elif meta["mime"] == "text/html; charset=utf-8":
            need(status == 200 and call["op"] == "consume_continuation")
        else:
            need(meta["mime"] == "application/json")
            data = decode(body)
            if status != 200:
                need(set(data) == {"reason"} and re.fullmatch("[a-z_]{1,80}", data["reason"]))
            elif call["op"] == "accept_intake":
                need(set(data) == {"run_id"} and is_requester_run_id(data["run_id"]))
            elif call["op"] == "progress":
                need(set(data) == {"run_id","status","completed_stages","total_stages","available_locales"}
                     and data["run_id"] == call["fields"]["run_id"]
                     and data["status"] in {"completed","failed","blocked","running","queued"}
                     and type(data["completed_stages"]) is type(data["total_stages"]) is int
                     and 0 <= data["completed_stages"] <= data["total_stages"]
                     and type(data["available_locales"]) is list
                     and set(data["available_locales"]) <= {"en","es-MX"})
            elif call["op"] == "restore_intake":
                need(data["locale"] in ("en","es-MX"))
                if "recovered" in data:
                    need(set(data) == {"run_id","locale","recovered"} and data["recovered"] is True
                         and is_requester_run_id(data["run_id"]))
                else:
                    base = {"repository","full_name","permission_attested","terms_shown","locale"}
                    need(base <= data.keys() and type(data["permission_attested"]) is bool
                         and all(type(data[k]) is str for k in ("repository","full_name","terms_shown")))
                    if data["permission_attested"]:
                        base.update(("handoff_id","request_run_id"))
                        need(TOKEN.fullmatch(data["handoff_id"]) and is_requester_run_id(data["request_run_id"]))
                        if "run_id" in data:
                            need(data["run_id"] == data["request_run_id"])
                            base.add("run_id")
                        if "launch_id" in data:
                            need(re.fullmatch("[a-f0-9]{32}", data["launch_id"]))
                            base.add("launch_id")
                    elif "automatic_draft" in data:
                        need(data["automatic_draft"] is True)
                        base.add("automatic_draft")
                    need(set(data) == base)
            else:
                need((call["op"] == "begin_consent" or call["op"].startswith("recover_"))
                     and set(data) == {"launch","action","protocol"} and TOKEN.fullmatch(data["launch"])
                     and data["protocol"] == PROTOCOL)
    headers = [(b"content-length", str(len(body)).encode())]
    for name, value in [("location", meta["location"]), ("content-type", meta["mime"]),
                        ("content-language", meta["language"]), ("content-disposition", meta["file"]),
                        *(("set-cookie", c) for c in meta["cookies"])]:
        if value is not None:
            need(re.fullmatch(r"[ -~]{1,4096}", value))
            headers.append((name.encode(), value.encode()))
    return {"type":"http.response.start", "status":status, "headers":headers}


class Client:
    def __init__(self, epoch):
        self.epoch = epoch

    async def call(self, step, headers, query, receive, send):
        e = self.epoch
        async with asyncio.timeout(30):
            call = await from_browser(step, headers, query, receive)
            e.current(TLS)
            reader, writer = await asyncio.open_unix_connection(str(ADDRESS))
            try:
                credentials(writer.get_extra_info("socket"), e.core, CORE)
                hello = await read(reader)
                nonce = hello["nonce"]
                need(hello == {"epoch":e.pin,"nonce":nonce} and re.fullmatch("[a-f0-9]{64}", nonce))
                writer.write(packet(dict(hello, call=call)))
                writer.write_eof()
                await writer.drain()
                reply = await read(reader)
                need(reply == dict(hello, reply=reply["reply"]))
                meta = reply["reply"]
                size = meta["size"]
                need(type(size) is int and 0 <= size <= (MAX_PDF if meta["mime"]=="application/pdf" else 16384))
                body = await reader.readexactly(size)
                need(await reader.read(1) == b"")
            finally:
                writer.close()
            event = response(meta, body, call)
            if meta["status"] == 200 and (step == "sign-in" or step == "recover"):
                from .requester_gateway import _START
                need(decode(body)["action"] == e.admission.origin + _START)
            e.current(TLS)
            await send(event)
            await send({"type":"http.response.body","body":body})
