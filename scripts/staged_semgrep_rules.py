"""Freeze the CE 1.185.0 Registry input and check the native planner retained it."""
import hashlib
import os
import json
from pathlib import Path
from urllib.parse import urljoin, urlsplit
from uuid import uuid4

import requests
from requests.adapters import HTTPAdapter
from urllib3.util import Retry
import yaml


# Preserve the pinned CLI's auto Registry resource, anonymous request headers,
# and redirect handling within the approved first-party HTTPS boundary.
AUTO_RULES_URL = "https://semgrep.dev/c/auto"
_REGISTRY_HOSTS = frozenset({"semgrep.dev", "www.semgrep.dev", "app.semgrep.dev"})
_REDIRECTS = frozenset({301, 302, 303, 307, 308})


def _unique(pairs):
    result = {}
    for key, value in pairs:
        if not isinstance(key, str) or key in result:
            raise ValueError("ambiguous-rule-mapping")
        result[key] = value
    return result


class _RulesLoader(getattr(yaml, "CSafeLoader", yaml.SafeLoader)):
    def construct_mapping(self, node, deep=False):
        # Never silently discard a duplicate key in a rule or its metadata.
        return _unique(self.construct_pairs(node, deep=deep))


def _bad_json_constant(_value):
    raise ValueError("invalid-requested-rules")


def _validate_pro_advisory(document):
    # Semgrep 1.185.0 calls this the number of unavailable Pro rules, not
    # omitted CE rules. It is metadata, never a rule or proof of coverage.
    # Require a real nonnegative integer, without coercing booleans or strings.
    count = document.get("missed", 0)
    if type(count) is not int or count < 0:
        raise ValueError("invalid-registry-pro-advisory")


def _configs(raw):
    # The pinned Semgrep parser selects JSON for documents starting with
    # an object. YAML 1.1 can silently reinterpret valid JSON scalars,
    # e.g. exponent-only floats, before the byte-exact rule comparison.
    try:
        text = raw.decode("utf-8")
        if text.lstrip().startswith("{"):
            doc = json.loads(text, object_pairs_hook=_unique,
                             parse_constant=_bad_json_constant)
        else:
            loader = _RulesLoader(text)
            try:
                doc = loader.get_single_data()
            finally:
                loader.dispose()
    except (UnicodeDecodeError, json.JSONDecodeError, yaml.YAMLError):
        raise ValueError("invalid-requested-rules") from None
    if not isinstance(doc, dict) or set(doc) - {"rules", "missed"} or not isinstance(doc.get("rules"), list):
        raise ValueError("invalid-rule-config-root")
    _validate_pro_advisory(doc)
    result = {}
    for rule in doc["rules"]:
        if not isinstance(rule, dict):
            raise ValueError("invalid-requested-rule")
        rule_id = rule.get("id")
        if not isinstance(rule_id, str) or not rule_id.strip() or rule_id in result:
            raise ValueError("duplicate-or-missing-requested-rule")
        result[rule_id] = rule
    if not result:
        raise ValueError("empty-requested-rules")
    return result


def read_requested(path: Path) -> dict:
    return _configs(path.read_bytes())


def _anonymous(request):
    return request


def _registry_config():
    headers = {"Accept": "application/json", "User-Agent": "Semgrep/1.185.0 (command/scan)",
               "X-Semgrep-Scan-ID": str(uuid4())}
    url = AUTO_RULES_URL
    try:
        with requests.Session() as session:
            session.auth = _anonymous
            session.mount("https://", HTTPAdapter(max_retries=Retry(
                total=2, backoff_factor=1, allowed_methods={"GET"},
                status_forcelist={500, 502, 504}, raise_on_status=False,
                respect_retry_after_header=False,
            )))
            for _ in range(4):
                with session.get(url, headers=headers, timeout=70, allow_redirects=False) as response:
                    if response.status_code == 200:
                        raw = response.content
                        break
                    if response.status_code not in _REDIRECTS:
                        status = response.status_code
                        reason = f"registry-http-{status}" if 400 <= status <= 599 else "registry-rules-unavailable"
                        raise ValueError(reason)
                    destination = urljoin(url, response.headers.get("Location") or "")
                    try:
                        target = urlsplit(destination)
                        if (target.scheme != "https" or target.hostname not in _REGISTRY_HOSTS
                                or target.port not in (None, 443) or target.username is not None
                                or target.password is not None or destination == url):
                            raise ValueError("registry-redirect-rejected")
                    except ValueError:
                        raise ValueError("registry-redirect-rejected") from None
                    url = destination
            else:
                raise ValueError("registry-redirect-rejected")
    except requests.Timeout:
        raise ValueError("registry-transport-timeout") from None
    except requests.RequestException:
        raise ValueError("registry-rules-unavailable") from None
    # ConfigLoader accepts both YAML and a JSON response with an embedded rule_config.
    try:
        envelope = json.loads(raw, object_pairs_hook=_unique, parse_constant=_bad_json_constant)
    except json.JSONDecodeError:
        return raw
    if isinstance(envelope, dict) and "rules" not in envelope and "rule_config" in envelope:
        config = envelope["rule_config"]
        _validate_pro_advisory(envelope)
        return config.encode() if isinstance(config, str) else json.dumps(config, allow_nan=False).encode()
    return raw


def freeze_config(config: str, destination: Path) -> dict:
    raw = _registry_config() if config == "auto" else Path(config).read_bytes()
    rules = _configs(raw)
    destination.write_bytes(raw)
    return rules


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)


def verify_rules(requested: dict, resolved: dict) -> None:
    if requested.keys() != resolved.keys():
        raise ValueError("requested-rule-omitted-or-added")
    # Rule.__init__ in the pinned release rewrites language IDs and adds TS
    # when JS is present. Accept the known transformations only. Future rule
    # options or language spellings that change another field require review.
    aliases = {"javascript": "js", "typescript": "ts", "sh": "bash"}
    for rule_id, raw in requested.items():
        planned = resolved[rule_id]
        langs = raw.get("languages")
        if not isinstance(langs, list) or not all(isinstance(lang, str) for lang in langs):
            raise ValueError("unsupported-rule-languages")
        if "javascript" in langs or "js" in langs:
            langs = sorted({"ts", *(aliases.get(lang, lang) for lang in langs)})
        if _canonical(dict(raw, languages=langs)) != _canonical(planned):
            raise ValueError("requested-rule-changed")


# Exact NICO CE build. The upstream CLI looks in semgrep/bin before PATH.
CORE_SHA = "2c26456ec2d25988e90b494b542a1186bab3225003fe8689aa9f8c5fdc9b8344"
CORE_URL = ("https://raw.githubusercontent.com/BoneManTGRM/NICO/"
            "3daaee356fa3fc977bc88c8ebf19693f4371f659/artifacts/semgrep-1.185.0-2c26456ec2d2/core.xz")
QUALIFICATION_REF = "refs/heads/qualification/pillow-13.0.0-6ecba8f6934c"
QUALIFIED = {
    "rules": (1074, "ce0df9e46ed19cc7fa7b51342004fc36f488441f469022d6574a134a84b2d7c2"),
    "targets": (5955, "3cbbe610521da72855bd9a74f3b55f2723e7f522d444f2739db68f4ee3158d59"),
    "findings": (166, "5f24a1e1ef929be39d3b04bd8d962362bd385b1d7d21c95dbfe187f18f567c99"),
}


def _file_sha(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def install(core, chunks):
    import lzma
    import tempfile

    if (core.is_symlink() or not core.is_file()
            or _file_sha(core) != "38fd08794fa488263b4a324f1b71eb6c0817f0ddaff372d46fe3629b3f78672d"):
        raise ValueError("unexpected-stock-core")
    with tempfile.TemporaryDirectory(dir=core.parent) as temp:
        archive = Path(temp) / "core.xz"
        binary = Path(temp) / "core"
        with archive.open("xb") as stream:
            for chunk in chunks:
                if stream.tell() + len(chunk) > 48998652:
                    raise ValueError("oversized-engine-archive")
                stream.write(chunk)
        if _file_sha(archive) != "d832251efb4cc4fdef8484566f61528e1ea6ee16404a9bc724602ae7eb67049f":
            raise ValueError("engine-archive-drift")
        with lzma.open(archive) as source, binary.open("xb") as dest:
            while chunk := source.read(1024 * 1024):
                if dest.tell() + len(chunk) > 257743904:
                    raise ValueError("oversized-core")
                dest.write(chunk)
        if _file_sha(binary) != CORE_SHA:
            raise ValueError("engine-drift")
        binary.chmod(0o555)
        binary.replace(core)
    if _file_sha(core) != CORE_SHA:
        raise ValueError("installed-engine-drift")


def require_engine(core, digest):
    if "NICO_SEMGREP_CORE" in os.environ:
        if (core != Path(os.environ["NICO_SEMGREP_CORE"]) or digest != CORE_SHA
                or _file_sha(core) != CORE_SHA):
            raise ValueError("engine-changed")


def check_population(**groups):
    if os.environ.get("GITHUB_REF") != QUALIFICATION_REF:
        return
    if (os.environ.get("GITHUB_EVENT_NAME") != "workflow_dispatch"
            or os.environ.get("GITHUB_RUN_ATTEMPT") != "1"):
        raise ValueError("unexpected-qualification-event")
    for key, values in groups.items():
        members = sorted(hashlib.sha256(_canonical(v).encode()).hexdigest() for v in values)
        if (len(members), hashlib.sha256(_canonical(members).encode()).hexdigest()) != QUALIFIED[key]:
            raise ValueError("qualification-" + key + "-drift")


if __name__ == "__main__":
    root = Path(os.environ["RUNNER_TEMP"]).resolve() / "nico-semgrep"
    core, = root.glob("lib/python*/site-packages/semgrep/bin/semgrep-core")
    if core.resolve() != core or root.is_relative_to(Path.cwd()):
        raise SystemExit("unexpected Semgrep environment")
    with requests.Session() as session:
        session.trust_env = False
        with session.get(CORE_URL, stream=True, timeout=(10, 60), allow_redirects=False) as response:
            if response.status_code != 200 or response.url != CORE_URL:
                raise SystemExit("Semgrep engine unavailable")
            install(core, response.iter_content(1024 * 1024))
    with Path(os.environ["GITHUB_ENV"]).open("a") as out:
        print(f"NICO_SEMGREP_CORE={core}", file=out)
    print("Verified NICO Semgrep CE engine", CORE_SHA)
