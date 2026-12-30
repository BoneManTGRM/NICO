"""Bounded public metadata only. No scanner invocation, permit or receipt."""
from hashlib import sha256
from importlib import metadata
import json
import os
import re
import stat
import sys


# Never print unvalidated scanner strings, including unknown alias formats.
PUBLIC_ID = re.compile(
    r"(?:GHSA-[23456789cfghjmpqrvwx]{4}-[23456789cfghjmpqrvwx]{4}-[23456789cfghjmpqrvwx]{4}"
    r"|(?:CVE|PYSEC|OSV)-[0-9]{4}-[0-9]{1,12})"
)


def public_id(value):
    if isinstance(value, str) and PUBLIC_ID.fullmatch(value):
        return value
    return None


def summarize(path):
    result = {"membership": None, "findings": [], "complete": False}
    try:
        if path is None:
            rows = [{"name": d.metadata["Name"], "version": d.version}
                    for d in metadata.distributions()]
        else:
            with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
                if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
                    return result
                raw = f.read(8_388_609)
            if len(raw) > 8_388_608:
                return result
            result["report_sha256"] = sha256(raw).hexdigest()
            rows = json.loads(raw.decode("utf-8"))["dependencies"]
        if not isinstance(rows, list) or not 0 < len(rows) <= 512:
            return result
        pairs = {}
        ok = True
        for row in rows:
            name = re.sub("[-_.]+", "-", row["name"].lower())
            version = row.get("version")
            if name in pairs or "skip_reason" in row or not isinstance(version, str):
                ok = False
            else:
                pairs[name] = version
        if ok:
            lines = sorted(k + "==" + v for k, v in pairs.items())
            result.update(count=len(lines), membership=sha256("\n".join(lines).encode()).hexdigest())
        if path is not None:
            for row in rows:
                if not isinstance(row.get("vulns"), list):
                    ok = False
                    continue
                for issue in row["vulns"]:
                    if len(result["findings"]) == 12:
                        return result
                    aliases = issue["aliases"]
                    if not isinstance(aliases, list):
                        return result
                    ids = [public_id(v) for v in [issue["id"], *aliases[:8]]]
                    name = re.sub("[-_.]+", "-", row["name"].lower())
                    # Associate findings without exporting arbitrary package names or versions.
                    version = row.get("version")
                    pair = None
                    if isinstance(version, str):
                        pair = sha256((name + "==" + version).encode()).hexdigest()
                    result["findings"].append({
                        "pair_sha256": pair, "id": ids[0], "aliases": ids[1:],
                    })
                    if None in ids or len(aliases) > 8:
                        ok = False
        result["complete"] = ok
    except Exception:
        pass
    return result


if __name__ == "__main__":
    source = {"security": "pip-audit.json", "remediation": "remediation-evidence/pip-audit.json"}[sys.argv[1]]
    for label, path in (("requirements", source), ("runtime", "pip-audit-runtime.json"),
                        ("installed", None)):
        print("NICO_AUDIT_DIAGNOSTIC_V1", label, json.dumps(summarize(path), sort_keys=True), flush=True)
