"""Freeze the CE 1.185.0 Registry input and check the native planner retained it."""
import json
from pathlib import Path

import requests
import yaml


# Semgrep 1.185.0 ConfigLoader resolves "auto" to a single GET of this resource.
# Fetch that resource before scanning, without initializing a scanner metrics session.
AUTO_RULES_URL = "https://semgrep.dev/c/auto"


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


def _configs(raw):
    try:
        loader = _RulesLoader(raw)
        try:
            doc = loader.get_single_data()
        finally:
            loader.dispose()
    except yaml.YAMLError:
        raise ValueError("invalid-requested-rules") from None
    if not isinstance(doc, dict) or set(doc) != {"rules"} or not isinstance(doc["rules"], list):
        raise ValueError("invalid-requested-rules")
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
    headers = {"Accept": "application/json", "User-Agent": "Semgrep/1.185.0 (command/scan)"}
    try:
        with requests.get(AUTO_RULES_URL, headers=headers, timeout=70, auth=_anonymous, allow_redirects=False) as response:
            if response.status_code != 200:
                raise ValueError("registry-rules-unavailable")
            raw = response.content
    except requests.RequestException:
        raise ValueError("registry-rules-unavailable") from None
    # ConfigLoader accepts both YAML and a JSON response with an embedded rule_config.
    try:
        envelope = json.loads(raw, object_pairs_hook=_unique)
    except json.JSONDecodeError:
        return raw
    if isinstance(envelope, dict) and "rules" not in envelope and "rule_config" in envelope:
        rules = envelope["rule_config"]
        return rules.encode() if isinstance(rules, str) else json.dumps(rules).encode()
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
