"""Observe direct Actions declarations without executing or resolving them."""
from __future__ import annotations

import re
import shlex

import yaml


class _Loader(yaml.BaseLoader):
    # Keep "on" a string and bound traversal by the source, even for nested aliases.
    def compose_node(self, parent, index):
        if self.check_event(yaml.AliasEvent) or self.peek_event().tag is not None:
            raise ValueError("unsupported workflow alias or explicit tag")
        node = super().compose_node(parent, index)
        if isinstance(node, yaml.MappingNode):
            # Also reject duplicate keys inside trigger filters and action
            # inputs that the direct-control reader does not otherwise visit.
            _mapping(node)
        return node


def _mapping(node):
    if node is None:
        return {}
    if not isinstance(node, yaml.MappingNode):
        raise ValueError("expected workflow mapping")
    result = {}
    for key, value in node.value:
        if not isinstance(key, yaml.ScalarNode) or not key.value.strip() or key.value in result:
            raise ValueError("ambiguous workflow key")
        result[key.value] = value
    return result


def _scalar(node):
    text = node.value.strip() if isinstance(node, yaml.ScalarNode) else ""
    return "" if text.lower() in ("null", "~") else text


def _named(node):
    if isinstance(node, yaml.SequenceNode):
        return bool(node.value) and all(_scalar(item) for item in node.value)
    return bool(_scalar(node))


def _default_shell(scope):
    return _scalar(_mapping(_mapping(scope.get("defaults")).get("run")).get("shell"))


_COMMANDS = {
    "test_command": r"(?:python3? -m )?pytest|(?:npm|pnpm|yarn) test",
    "lint_command": r"npm run lint|(?:pnpm|yarn) lint|(?:npx )?eslint|(?:python3? -m )?(?:ruff|flake8)",
    "build_command": r"npm run build|(?:pnpm|yarn|next|docker) build",
    "security_command": r"(?:python3? -m )?(?:semgrep|bandit|pip_audit)|codeql|pip-audit|npm audit|osv-scanner|gitleaks",
    "deployment_command": r"(?:npx )?vercel (?:deploy|--prod)|railway up|render deploy|kubectl apply|terraform apply|docker push",
}
_SETUP_CACHES = {
    "actions/setup-node": {"npm", "pnpm", "yarn"},
    "actions/setup-python": {"pip", "pipenv", "poetry"},
    "actions/setup-java": {"maven", "gradle", "sbt"},
    "actions/setup-go": {"true"},
}


def _deployment_invocation(head):
    # Inspect only the matched command. A comment or a subsequent command
    # on the same line must not change the meaning of its arguments.
    lexer = shlex.shlex(head, posix=True, punctuation_chars=";&|")
    lexer.whitespace_split = True
    path_expected = False
    for word in lexer:
        if re.fullmatch(r"[;&|]+", word):
            break
        if word in ("-h", "--help", "-help", "--version"):
            return False
        if head.startswith("kubectl apply "):
            # A manifest or kustomization path can itself be named like a subcommand.
            if not path_expected and word in ("view-last-applied", "edit-last-applied", "set-last-applied"):
                return False
            path_expected = word in ("-f", "--filename", "-k", "--kustomize")
            if word.partition("=")[0] == "--dry-run" and word not in ("--dry-run=none", "--dry-run=false"):
                return False
    return True


def _commands(script):
    """Match literal command heads only. Stop before ambiguous multiline data."""
    in_array = False
    for line in script.replace("\\\n", "").split("\n"):
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if len(line) > 4096 or "<<" in line or "`" in line or line.endswith("\\"):
            break
        try:
            shlex.split(line, comments=True)  # Detect open quotes crossing a newline.
        except ValueError:
            break
        # A line starting with pytest or vercel inside a Bash compound
        # assignment is array data. Resume only after a standalone close.
        # Stop on nested or mixed syntax instead of guessing shell context.
        if in_array:
            if re.fullmatch(r"\)(?:\s+#.*)?", line):
                in_array = False
            elif "(" in line or ")" in line:
                break
            continue
        if "=(" in line:
            start = r"(?:(?:declare|local|readonly|typeset)\s+-[aA]\s+)?[A-Za-z_][A-Za-z_0-9]*\+?=\("
            if re.fullmatch(start + r"[^()#\\]*\)(?:\s+#.*)?", line):
                continue
            if re.fullmatch(start + r"(?:\s+#.*)?", line):
                in_array = True
                continue
            break
        head = re.sub(r"^(?:[A-Za-z_][A-Za-z_0-9]*=[\w./-]+ )*", "", " ".join(line.split()))
        for key, pattern in _COMMANDS.items():
            if re.match(rf"(?:{pattern})(?: |$)", head):
                if key == "deployment_command" and not _deployment_invocation(head):
                    continue
                yield key


def _scope(scope, found):
    permissions = scope.get("permissions")
    if permissions is not None:
        if isinstance(permissions, yaml.MappingNode):
            # An explicit empty mapping disables all token permissions.
            if any(_scalar(value) not in ("read", "write", "none") for value in _mapping(permissions).values()):
                raise ValueError("invalid permissions")
        elif _scalar(permissions) not in ("read-all", "write-all"):
            raise ValueError("invalid permissions")
        found.add("permissions")
    concurrency = scope.get("concurrency")
    if _scalar(concurrency) or _scalar(_mapping(concurrency).get("group")):
        found.add("concurrency")


def _timeout(scope, found):
    if re.fullmatch(r"[1-9][0-9]*", _scalar(scope.get("timeout-minutes"))):
        found.add("timeout")


def _step(step, found, shell):
    _timeout(step, found)
    run, uses = _scalar(step.get("run")), _scalar(step.get("uses"))
    if ("run" in step) == ("uses" in step) or not (run or uses):
        raise ValueError("expected one step invocation")
    if run:
        if not any(line.strip() and not line.lstrip().startswith("#") for line in run.splitlines()):
            raise ValueError("empty run block")
        if (_scalar(step.get("shell")) or shell) in ("", "bash", "sh"):
            found.update(_commands(run))
        return
    action, _, ref = uses.partition("@")
    if uses.startswith(("./", "docker://")):
        return  # Local and container action internals are outside this observation.
    if not re.fullmatch(r"[\w.-]+/[\w./-]+", action) or not re.fullmatch(r"[\w./-]+", ref):
        raise ValueError("unsupported action reference")
    action = action.lower()
    if action == "actions/upload-artifact":
        found.add("artifact_upload")
    elif action in ("actions/cache", "actions/cache/save", "actions/cache/restore"):
        found.add("cache")
    elif (action in _SETUP_CACHES
          and _scalar(_mapping(step.get("with")).get("cache")).lower() in _SETUP_CACHES[action]):
        found.add("cache")
    elif action == "github/codeql-action/analyze":
        found.add("security_command")
    elif action == "actions/deploy-pages":
        found.add("deployment_command")


def configuration(text: str) -> set[str] | None:
    """An empty set is observed configuration. None means unsupported evidence."""
    try:
        root = _mapping(yaml.compose(text, Loader=_Loader))
        trigger = root.get("on")
        jobs = _mapping(root.get("jobs"))
        if not jobs or not (_named(trigger) or isinstance(trigger, yaml.MappingNode) and _mapping(trigger)):
            return None
        found = set()
        _scope(root, found)
        default_shell = _default_shell(root)
        for node in jobs.values():
            job = _mapping(node)
            _scope(job, found)
            matrix = _mapping(job.get("strategy")).get("matrix")
            if isinstance(matrix, yaml.MappingNode) and any(
                    key != "exclude" and isinstance(axis, yaml.SequenceNode) and axis.value
                    for key, axis in _mapping(matrix).items()):
                found.add("matrix")
            if "uses" in job:
                if ("steps" in job or "runs-on" in job or not re.fullmatch(
                        r"(?:\./\.github/workflows/[\w.-]+\.ya?ml|[\w.-]+/[\w.-]+/\.github/workflows/[\w.-]+\.ya?ml@[\w./-]+)",
                        _scalar(job["uses"]))):
                    return None
                continue  # Reusable workflow internals are outside this observation.
            runner = job.get("runs-on")
            if not (_named(runner) or isinstance(runner, yaml.MappingNode)
                    and (_scalar(_mapping(runner).get("group")) or _named(_mapping(runner).get("labels")))):
                return None
            steps = job.get("steps")
            if not isinstance(steps, yaml.SequenceNode) or not steps.value:
                return None
            _timeout(job, found)
            environment = job.get("environment")
            if _scalar(environment) or _scalar(_mapping(environment).get("name")):
                found.add("environment_gate")
            shell = _default_shell(job) or default_shell
            for step in steps.value:
                _step(_mapping(step), found, shell)
        return found
    except (yaml.YAMLError, RecursionError, ValueError, OverflowError):
        return None
