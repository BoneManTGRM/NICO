"""Start both loopback origins for a single owned native qualification."""
import os
from pathlib import Path
import ssl
import subprocess
import sys

import httpx

from scripts import requester_mounted_webkit_proof as mounted


def _requester_client(proxy_port, tls):
    return httpx.Client(
        base_url=mounted._ORIGIN + "/", proxy=f"http://127.0.0.1:{proxy_port}", verify=tls,
        trust_env=False, follow_redirects=False, timeout=15,
        headers={"Origin": mounted._ORIGIN, "Sec-Fetch-Site": "same-origin"},
    )


def start_requester_fixture(stack, root, release, tree, backend_env, image, variant):
    # The owned dispatch prepares this exclusive runner-temp directory once,
    # from its checked index, and writes the source identity after a successful build.
    prepared = Path(os.environ["RUNNER_TEMP"]) / "nico-native-frontend"
    if ((prepared / "qualified-source").read_text(encoding="ascii").splitlines() != [release, tree]
            or release != os.environ.get("GITHUB_SHA")):
        raise RuntimeError("owned_frontend_source_mismatch")
    web = prepared / "apps/web"
    if not (web / ".next/BUILD_ID").is_file():
        raise RuntimeError("owned_frontend_build_missing")

    front, back = mounted._port(), mounted._port()
    if front == back:
        raise RuntimeError("fixture_port_collision")
    key, cert = str(root / "key"), str(root / "cert")
    subprocess.run(["openssl", "req", "-x509", "-newkey", "rsa:2048", "-noenc", "-days", "1",
                    "-subj", "/CN=nico.front.test", "-addext",
                    "subjectAltName=DNS:nico.front.test,DNS:nico.back.test,IP:127.0.0.1",
                    "-keyout", key, "-out", cert], capture_output=True, check=True, timeout=15)
    common = {k: os.environ[k] for k in ("PATH", "LANG", "LC_ALL") if k in os.environ}
    common.update(NICO_REQUESTER_ORIGIN=mounted._ORIGIN, NICO_REQUESTER_BACKEND_ORIGIN=mounted._BACKEND,
                  NICO_REQUESTER_DIRECT_RETURN_ENABLED="1", NICO_REQUESTER_ENTRY_ENABLED="1",
                  NICO_REQUESTER_HANDOFF_ENABLED="1", NICO_REQUESTER_PREFILL_ENABLED="1")
    backend = dict(common, **backend_env, NICO_REQUESTER_GITHUB_CALLBACK=mounted._BACKEND + mounted._CALLBACK,
                   NICO_REQUESTER_PREFILL_RETENTION_VERIFIED="1", NICO_REQUESTER_TERMS_REVISION="ordinary-v1")
    frontend = dict(common, NODE_ENV="production", NEXT_TELEMETRY_DISABLED="1", NODE_EXTRA_CA_CERTS=cert)
    for command, cwd, child_env, port in (
        ([sys.executable, "-m", "scripts.qualify_owned_requester_native", "--backend", str(root), str(back),
          image, variant], Path(__file__).resolve().parents[1], backend, back),
        (["node", "-e", mounted._FRONT, str(front), str(back), cert, key], web, frontend, front),
    ):
        proc = subprocess.Popen(command, cwd=cwd, env=child_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        stack.callback(mounted._stop, proc)
        mounted._ready(proc, port)

    proxy = mounted._proxy(front, back)
    stack.callback(proxy.server_close)
    stack.callback(proxy.shutdown)
    tls = ssl.create_default_context(cafile=cert)

    def new_client():
        return stack.enter_context(_requester_client(proxy.server_port, tls))

    return new_client
