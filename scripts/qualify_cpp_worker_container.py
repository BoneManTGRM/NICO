"""Trusted, bounded execution-boundary probe; never assesses repository code."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess


PROBE = r'''
import errno, json, os, signal, socket
signal.alarm(10)
def ceiling(name):
    with open('/sys/fs/cgroup/' + name) as stream:
        return stream.read(128).strip()
with open('/proc/self/status') as stream:
    status = dict(line.split(':', 1) for line in stream if ':' in line)
checks = {
    'nonroot': os.getuid() == 1000 and os.getgid() == 1000,
    'no_new_privileges': status['NoNewPrivs'].strip() == '1',
    'no_effective_capabilities': int(status['CapEff'].strip(), 16) == 0,
    'no_docker_socket': not os.path.exists('/var/run/docker.sock'),
    'no_host_workspace': not os.path.exists('/github/workspace'),
    'no_forwarded_credentials': not any(
        key.startswith(('GITHUB_', 'ACTIONS_', 'RAILWAY_', 'NICO_'))
        for key in os.environ
    ),
}
try:
    with open('/nico-readonly-probe', 'w') as stream:
        stream.write('unexpected')
    checks['readonly_root'] = False
except OSError as exc:
    checks['readonly_root'] = exc.errno in (errno.EROFS, errno.EACCES)
with open('/work/writable-control', 'w') as stream:
    stream.write('bounded local control')
checks['writable_workspace'] = True
sock = socket.socket()
sock.settimeout(1)
try:
    sock.connect(('192.0.2.1', 443))
    checks['network_denied'] = False
except OSError as exc:
    checks['network_denied'] = exc.errno in (errno.ENETUNREACH, errno.EHOSTUNREACH)
finally:
    sock.close()
limits = {key: ceiling(key) for key in ('cpu.max', 'memory.max', 'pids.max')}
quota, period = map(int, limits['cpu.max'].split())
checks['cpu_ceiling'] = 0 < quota / period <= 0.5
checks['memory_ceiling'] = 0 < int(limits['memory.max']) <= 268435456
checks['process_ceiling'] = 0 < int(limits['pids.max']) <= 32
print(json.dumps({'checks': checks, 'observed_limits': limits}, sort_keys=True))
raise SystemExit(0 if all(checks.values()) else 1)
'''


def run(*args: str, timeout: int = 30) -> str:
    result = subprocess.run(args, check=True, capture_output=True, text=True, timeout=timeout)
    if len(result.stdout) + len(result.stderr) > 65536:
        raise RuntimeError('Trusted probe command exceeded output budget')
    return result.stdout.strip()


CHECKS = {
    "nonroot", "no_new_privileges", "no_effective_capabilities", "no_docker_socket",
    "no_host_workspace", "no_forwarded_credentials", "readonly_root", "writable_workspace",
    "network_denied", "cpu_ceiling", "memory_ceiling", "process_ceiling",
}
LIMITS = {"cpu": 0.5, "memory_bytes": 268435456, "pids": 32,
          "workspace_bytes": 16777216, "container_timeout_seconds": 20}
REMAINING = ["production job dispatch and durable recovery",
             "production evidence ingestion and artifact trust",
             "build/test/fuzz scope and aggregate resource qualification"]
PASSED = "boundary_probe_passed_not_production_qualified"
IMAGE_ID = re.compile(r"sha256:[a-f0-9]{64}")


def checked_json(raw):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("duplicate probe evidence field")
        return result
    return json.loads(raw, object_pairs_hook=unique)


def public_receipt(path, identity, *, expected_image=None):
    if path.is_symlink() or not path.is_file() or path.stat().st_size > 128 * 1024:
        raise ValueError("missing or oversized probe evidence")
    raw = path.read_bytes()
    data = checked_json(raw)
    if (not isinstance(data, dict) or set(data) != {
            "schema", "status", "repository_executed", "source_sha", "repository",
            "run_id", "run_attempt", "probe_sha256", "limits", "remaining", "image_id",
            "image_repo_digests", "exit_code", "result", "container_removed"}
            or data["schema"] != "nico.cpp_worker_boundary_qualification.v1"
            or data["source_sha"] != identity["commit"] or data["repository"] != identity["repository"]
            or data["run_id"] != identity["run_id"] or data["run_attempt"] != identity["attempt"]
            or data["probe_sha256"] != hashlib.sha256(PROBE.encode()).hexdigest()
            or data["status"] != PASSED or data["repository_executed"] is not False
            or data["container_removed"] is not True or type(data["exit_code"]) is not int
            or data["exit_code"] != 0 or data["limits"] != LIMITS or data["remaining"] != REMAINING
            or not isinstance(data["image_id"], str) or not IMAGE_ID.fullmatch(data["image_id"])):
        raise ValueError("invalid runtime probe identity, result or cleanup")
    digests = data["image_repo_digests"]
    if expected_image is not None:
        if not IMAGE_ID.fullmatch(expected_image) or data["image_id"] != expected_image or digests != []:
            raise ValueError("runtime probe is not bound to the expected local image")
    elif (not isinstance(digests, list) or not digests
            or not all(re.fullmatch(r"(?:docker\.io/library/)?python@sha256:[a-f0-9]{64}", x)
                       for x in digests)):
        raise ValueError("invalid runtime image digest")
    result = data["result"]
    if (not isinstance(result, dict) or set(result) != {"checks", "observed_limits"}
            or not isinstance(result["checks"], dict) or set(result["checks"]) != CHECKS
            or not all(value is True for value in result["checks"].values())):
        raise ValueError("incomplete runtime isolation checks")
    observed = result["observed_limits"]
    number = r"[1-9][0-9]{0,18}"
    if (not isinstance(observed, dict) or set(observed) != {"cpu.max", "memory.max", "pids.max"}
            or not re.fullmatch(number + " " + number, observed["cpu.max"])
            or not re.fullmatch(number, observed["memory.max"])
            or not re.fullmatch(number, observed["pids.max"])):
        raise ValueError("incomplete runtime resource observations")
    quota, period = map(int, observed["cpu.max"].split())
    if (2 * quota > period or int(observed["memory.max"]) > LIMITS["memory_bytes"]
            or int(observed["pids.max"]) > LIMITS["pids"]):
        raise ValueError("runtime resource ceiling exceeded")
    return {"schema": "nico.cpp_worker_boundary_receipt.v1", "identity": identity,
            "status": PASSED, "checks_passed": len(CHECKS), "image_id": data["image_id"],
            "probe_sha256": data["probe_sha256"], "evidence_sha256": hashlib.sha256(raw).hexdigest()}


def collect(output: Path, *, local_image: str | None = None) -> None:
    # Controller holds CI authentication; it is never passed into the container.
    if local_image is not None and not IMAGE_ID.fullmatch(local_image):
        raise ValueError("expected a local sha256 image configuration ID")
    image = local_image if local_image is not None else 'python:3.13-slim'
    name = 'nico-boundary-' + str(os.getpid())
    receipt = {
        'schema': 'nico.cpp_worker_boundary_qualification.v1',
        'status': 'UNPROVEN',
        'repository_executed': False,
        'source_sha': run('git', 'rev-parse', 'HEAD'),
        'probe_sha256': hashlib.sha256(PROBE.encode()).hexdigest(),
        'repository': os.environ.get('GITHUB_REPOSITORY'),
        'run_id': os.environ.get('GITHUB_RUN_ID'),
        'run_attempt': os.environ.get('GITHUB_RUN_ATTEMPT'),
        'limits': LIMITS, 'remaining': REMAINING,
    }
    created = False
    try:
        if local_image is None:
            run('docker', 'pull', image, timeout=120)
        metadata = json.loads(run('docker', 'image', 'inspect', image))[0]
        image_id = metadata['Id']
        if not IMAGE_ID.fullmatch(image_id) or (local_image is not None and image_id != local_image):
            raise ValueError("inspection did not return the expected image configuration")
        receipt['image_id'] = image_id
        # Local build qualification attests to the config ID, not a registry manifest.
        receipt['image_repo_digests'] = [] if local_image is not None else metadata['RepoDigests']
        run('docker', 'create', '--name', name, '--interactive', '--network=none',
            '--read-only', '--user=1000:1000', '--cap-drop=ALL',
            '--security-opt=no-new-privileges', '--cpus=0.5', '--memory=256m',
            '--memory-swap=256m', '--pids-limit=32',
            '--tmpfs=/work:rw,nosuid,nodev,size=16777216,mode=1777',
            '--log-driver=none', '--entrypoint=python', image_id, '-I', '-S', '-')
        created = True
        result = subprocess.run(['docker', 'start', '--attach', '--interactive', name],
                                input=PROBE, text=True, capture_output=True, timeout=20)
        if len(result.stdout) + len(result.stderr) > 65536:
            raise RuntimeError('Trusted probe exceeded output budget')
        receipt['exit_code'] = result.returncode
        receipt['result'] = checked_json(result.stdout)
        if result.returncode or not all(receipt['result']['checks'].values()):
            raise RuntimeError('Runtime isolation check failed')
        receipt['status'] = PASSED
    except Exception as exc:
        receipt['status'] = 'FAIL'
        receipt['error_type'] = type(exc).__name__
        raise
    finally:
        try:
            if created:
                run('docker', 'rm', '--force', name)
                receipt['container_removed'] = True
        except Exception:
            receipt['status'] = 'FAIL'
            receipt['container_removed'] = False
            raise
        finally:
            output.write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--evidence", type=Path, default=Path("cpp-worker-boundary-evidence.json"))
    parser.add_argument("--verify-receipt", type=Path)
    parser.add_argument("--image", help="Exact local sha256 image configuration ID; never pulled")
    args = parser.parse_args()
    if args.verify_receipt is None:
        collect(args.evidence, local_image=args.image)
    else:
        # The workflow exposes the stdlib-only receipt module without importing the application.
        from ci_audit_receipt import workflow_identity

        verified = public_receipt(args.evidence, workflow_identity(os.environ["GITHUB_SHA"]),
                                  expected_image=args.image)
        args.verify_receipt.write_text(json.dumps(verified, sort_keys=True) + "\n")
