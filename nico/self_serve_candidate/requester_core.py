"""Core end of the Ordinary protocol. Browser input cannot select an ASGI target."""
import asyncio
from contextlib import asynccontextmanager
from secrets import token_hex
import socket
from urllib.parse import urlencode

from fastapi import FastAPI
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import State

from . import receiver_runtime as rx
from .direct_return import PREFIX, PROTOCOL
from .requester_wire import (ADDRESS, CORE, TLS, MAX_PDF, check, credentials, digest,
                             encode, need, packet, read)


def observe(epoch, nonce, operation, subject):
    from .ipc_authority import authorize
    if rx._G_PROFILE is not None:
        # First intake uses the separate transaction-bound branch in exchange.
        need(operation == "open" and subject == epoch.pin)
        return authorize(epoch, nonce, operation, subject)
    authorize(epoch, nonce, operation, subject)


async def run_operation(private, epoch, call):
    """Re-enter the same private FastAPI dependencies, activity and retention guards."""
    step = check(call)
    fields, handles = call["fields"], call["handles"]
    verb = "GET" if step in ("railway-callback", "prefill") else "POST"
    raw = step in ("railway-start", "railway-callback")
    path = PREFIX + ("" if raw else "direct-v1/") + step
    origin = epoch.admission.origin.encode("ascii")
    headers = [(b"host", origin[8:])]
    if verb == "POST":
        headers.append((b"origin", origin))
    if not raw:
        headers.append((b"x-nico-requester-protocol", PROTOCOL.encode("ascii")))
    if handles:
        headers.append((b"cookie", "; ".join(k+"="+v for k,v in handles.items()).encode("ascii")))
    query, body = b"", b""
    if step == "railway-callback":
        query = urlencode(fields).encode("ascii")
    elif step == "railway-start":
        body = b"launch=" + fields["launch"].encode("ascii")
        headers.append((b"content-type", b"application/x-www-form-urlencoded"))
    elif fields:
        body = encode(fields)
        headers.append((b"content-type", b"application/json"))
    headers.append((b"content-length", str(len(body)).encode("ascii")))
    scope = {"type":"http", "asgi":{"version":"3.0","spec_version":"2.4"},
             "scheme":"https", "http_version":"1.1", "method":verb, "path":path,
             "raw_path":path.encode("ascii"), "root_path":"", "query_string":query,
             "headers":headers, "server":("requester.nicoaudit.com", epoch.admission.listener_port),
             "client":None, "state":{}, "nico.requester":epoch.admission}
    started = complete = received = False
    meta = {"cookies":[], "location":None, "file":None, "mime":None, "language":None}
    data = bytearray()

    async def receive():
        nonlocal received
        need(not received)
        received = True
        return {"type":"http.request", "body":body, "more_body":False}

    async def send(event):
        nonlocal started, complete
        if event["type"] == "http.response.start":
            need(not started)
            started = True
            meta["status"] = event["status"]
            keys = {b"content-disposition":"file", b"content-type":"mime",
                    b"content-language":"language", b"location":"location"}
            for k, v in event.get("headers", []):
                if k.lower() == b"set-cookie":
                    meta["cookies"].append(v.decode("ascii"))
                elif k.lower() in keys:
                    key = keys[k.lower()]
                    need(meta[key] is None)
                    meta[key] = v.decode("ascii")
            return
        need(started and not complete and event["type"] == "http.response.body")
        part = event.get("body", b"")
        need(len(data)+len(part) <= (MAX_PDF if meta["mime"] == "application/pdf" else 16384))
        data.extend(part)
        complete = not event.get("more_body", False)

    await private(scope, receive, send)
    need(started and complete)
    meta.update(size=len(data), digest=digest(data))
    from .requester_wire import response
    response(meta, data, call)
    return meta, data


async def exchange(reader, writer, private, epoch):
    try:
        async with asyncio.timeout(30):
            epoch.current(CORE)
            credentials(writer.get_extra_info("socket"), epoch.requester, TLS)
            # One fresh server challenge per accepted stream. Require EOF before
            # spending it and never admit a second frame, even after lost reply.
            hello = {"epoch":epoch.pin, "nonce":token_hex(32)}
            writer.write(packet(hello))
            await writer.drain()
            request = await read(reader)
            need(await reader.read(1) == b"" and request == dict(hello, call=request["call"]))
            call = request["call"]
            check(call)
            subject = digest(encode(request))
            from . import ipc_authority
            first = rx._G_PROFILE is not None and call["op"]=="accept_intake"
            if first:
                need(rx._first.get() is None)
                tx = await run_in_threadpool(ipc_authority.start_first, epoch, hello["nonce"], subject)
                token = rx._first.set(tx)
            else:
                await run_in_threadpool(observe, epoch, hello["nonce"], call["op"], subject)
            try:
                epoch.current(CORE)
                meta, body = await run_operation(private, epoch, call)
                if first:
                    from .requester_wire import decode
                    ipc_authority.check_exchange(tx)
                    need(meta["status"]==200
                         and decode(body)=={"run_id":tx["run"]})
                epoch.current(CORE)
                writer.write(packet(dict(hello, reply=meta)))
                writer.write(body)
                await writer.drain()
                if first:
                    # Local transport errors veto continuation. Never credit delivery.
                    ipc_authority.finish_exchange(tx)
            finally:
                if first:
                    rx._first.reset(token)
    except Exception:
        # No exception text, compensating action or retry on ambiguous outcome.
        pass
    finally:
        writer.close()


def install(app, epoch, listener):
    from .generation_mount import install_observed_requester
    epoch.current(CORE)
    need(rx.enabled() and listener.family == socket.AF_UNIX and
         listener.type == socket.SOCK_STREAM and listener.getsockname() == str(ADDRESS)
         and not listener.getsockopt(socket.SOL_SOCKET, socket.SO_ACCEPTCONN))
    original = app.router.lifespan_context

    @asynccontextmanager
    async def lifespan(public):
        async with original(public) as state:
            # Separate router. Only the controller, persistence and evidence
            # objects already created by the live core are shared in process.
            private = FastAPI(openapi_url=None, docs_url=None, redoc_url=None,
                              redirect_slashes=False, debug=False)
            private.state = State(dict(public.state._state))
            private.state.requester_tls_admission = epoch.admission
            private.state.requester_ipc_epoch = epoch
            install_observed_requester(private)
            need(private.state.requester_reports_enabled is True)
            opened = await run_in_threadpool(observe, epoch, token_hex(32), "open", epoch.pin)
            if rx._G_PROFILE is not None:
                need(rx.root._hex(opened) and rx.enabled())
                # External enrollment is absent. Do not expose an accepting
                # socket or signal application readiness on a control receipt.
                raise RuntimeError("g_customer_operations_sealed")
            async with private.router.lifespan_context(private):
                epoch.current(CORE)
                listener.setblocking(False)
                # Linux snapshots SO_PEERCRED on listen. No root listen or
                # unlink/rebind. TLS independently verifies the post-drop PID.
                listener.listen(16)
                tasks = set()

                def connected(reader, writer):
                    if len(tasks) >= 16:
                        writer.close()
                        return
                    task = asyncio.create_task(exchange(reader, writer, private, epoch))
                    tasks.add(task)
                    task.add_done_callback(tasks.discard)

                server = await asyncio.start_unix_server(connected, sock=listener, backlog=16)
                try:
                    async with server:
                        yield state
                finally:
                    for task in tuple(tasks):
                        task.cancel()
                    if tasks:
                        await asyncio.gather(*tasks, return_exceptions=True)

    app.router.lifespan_context = lifespan
    return app
