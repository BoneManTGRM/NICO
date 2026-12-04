"""Retain complete checkout input evidence before dependency preparation.

An ESLint target proves JavaScript/TypeScript syntax exists. It does not prove
that npm dependency auditing or TypeScript project compilation has inputs.
"""
from __future__ import annotations

import hashlib
import fnmatch
import json
import os
import re
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Mapping

VERSION = 'nico.node-scanner-input-inventory.v1'
SCOPE = 'complete_checkout_before_dependency_preparation'
NODE_DEPENDENCY_NAMES = frozenset({
    'package.json', 'package-lock.json', 'npm-shrinkwrap.json', 'yarn.lock',
    'pnpm-lock.yaml', 'bun.lock', 'bun.lockb', 'deno.json', 'deno.jsonc', 'deno.lock',
})
_SHA = re.compile(r'[0-9a-f]{40}\Z')
_TS_COMMAND = re.compile(r'(?<![\w-])(?:tsc|ts-node|tsx)(?![\w-])')
MAX_QT_TRANSLATION_BYTES = 4 * 1024 * 1024
# Conservative across both trusted and project-aware ESLint selection.
ESLINT_INPUT_SUFFIXES = frozenset({'.js', '.jsx', '.mjs', '.cjs', '.ts', '.tsx', '.mts', '.cts'})


# Bounded named-context subset of Qt's TS 2.0/2.1 schema
# (qttools/src/linguist/shared/ts.xsd). Text/byte nodes, locations,
# source/comment history, plural forms and length variants are supported.
# Other legal Qt extensions (for example dependencies/extra-* or top-level
# messages) remain unsupported input signals; unknown nodes are never ignored.
_QT_CHILDREN = {
    'TS': ('context',),
    'context': ('name', 'comment', 'message'),
    'message': ('location', 'source', 'oldsource', 'comment', 'oldcomment',
                'extracomment', 'translatorcomment', 'translation', 'userdata'),
    'translation': ('byte', 'numerusform', 'lengthvariant'),
    'numerusform': ('byte', 'lengthvariant'),
    **{name: ('byte',) for name in ('name', 'source', 'oldsource', 'comment',
        'oldcomment', 'extracomment', 'translatorcomment', 'lengthvariant')},
    'location': (), 'byte': (), 'userdata': (),
}
_QT_ATTRIBUTES = {
    'TS': {'version', 'language', 'sourcelanguage'}, 'context': {'encoding'},
    'message': {'id', 'numerus'}, 'location': {'filename', 'line'},
    'translation': {'type', 'variants'}, 'numerusform': {'variants'},
    'byte': {'value'},
}
_QT_MIXED = frozenset({'name', 'source', 'oldsource', 'comment', 'oldcomment',
    'extracomment', 'translatorcomment', 'translation', 'numerusform',
    'lengthvariant', 'userdata'})


def _qt_structure(root: ET.Element) -> bool:
    if root.tag != 'TS' or root.get('version') not in {'2.0', '2.1'}:
        return False
    contexts = list(root)
    if not contexts or not any(message.find('source') is not None
            for context in contexts for message in context.findall('message')):
        return False
    for node in root.iter():
        allowed = _QT_CHILDREN.get(node.tag)
        if allowed is None or set(node.attrib) - _QT_ATTRIBUTES.get(node.tag, set()):
            return False
        children = list(node)
        tags = [child.tag for child in children]
        if any(tag not in allowed for tag in tags):
            return False
        if node.tag not in _QT_MIXED and (
                (node.text or '').strip() or any((child.tail or '').strip() for child in children)):
            return False
        if node.tag in {'context', 'message'}:
            order = [allowed.index(tag) for tag in tags]
            repeated = {'message'} if node.tag == 'context' else {'location'}
            if order != sorted(order) or any(tags.count(tag) > 1 for tag in set(tags) - repeated):
                return False
        if node.tag == 'context' and (
                not tags or tags[0] != 'name' or 'message' not in tags):
            return False
        if node.tag == 'message' and node.get('numerus', 'no') not in {'yes', 'no'}:
            return False
        if node.tag in {'translation', 'numerusform'}:
            if node.get('variants', 'no') not in {'yes', 'no'}:
                return False
            kinds = set(tags)
            if len(kinds) > 1 or (
                    kinds - {'byte'} and ((node.text or '').strip()
                    or any((child.tail or '').strip() for child in children))):
                return False
            if node.get('variants') == 'yes' and (
                    kinds - {'lengthvariant'} or (node.text or '').strip()
                    or any((child.tail or '').strip() for child in children)):
                return False
            if 'lengthvariant' in kinds and node.get('variants') != 'yes':
                return False
        if node.tag == 'translation':
            if node.get('type') not in {None, 'unfinished', 'vanished', 'obsolete'}:
                return False
            # Plural translations and length variants cannot be conflated.
            # An empty unfinished plural translation is still a legal document.
        if node.tag == 'message':
            translation = node.find('translation')
            if translation is not None:
                forms = any(child.tag == 'numerusform' for child in translation)
                if forms and node.get('numerus') != 'yes':
                    return False
                if node.get('numerus') == 'yes' and (
                        translation.get('variants') == 'yes'
                        or any(child.tag != 'numerusform' for child in translation)
                        or (translation.text or '').strip()):
                    return False
        if node.tag == 'byte':
            value = node.get('value', '')
            if not re.fullmatch(r'(?:[0-9]{1,7}|x[0-9a-fA-F]{1,6})', value):
                return False
            point = int(value[1:], 16) if value.startswith('x') else int(value)
            if point > 0x10ffff:
                return False
    return True


class _QtTreeBuilder(ET.TreeBuilder):
    def pi(self, target, text):
        # Qt TS does not support processing instructions. The XML declaration
        # is handled by the parser itself and never invokes this callback.
        raise ValueError('unsupported_qt_processing_instruction')


def is_supported_qt_translation_bytes(raw: bytes) -> bool:
    """Recognize the existing bounded Qt schema without reconstructing identity."""
    if not isinstance(raw, bytes) or not 0 < len(raw) <= MAX_QT_TRANSLATION_BYTES:
        return False
    try:
        # Decode without parsing or expanding entities. BOM-less UTF-16 and
        # UTF-32 are unsupported and cannot establish TypeScript absence.
        utf16 = raw.startswith((b'\xff\xfe', b'\xfe\xff'))
        if raw.startswith((b'\xff\xfe\x00\x00', b'\x00\x00\xfe\xff')):
            return False
        text = raw.decode('utf-16' if utf16 else 'utf-8-sig')
        if '\x00' in text or '<!ENTITY' in text.upper():
            return False
        declaration = re.match(r'<\?xml\s+[^?]*\?>', text)
        encoding = re.search(r'\bencoding\s*=\s*["\']([^"\']+)["\']',
                             declaration.group() if declaration else '', re.IGNORECASE)
        if encoding:
            supported = {'utf-16', 'utf-16le' if raw.startswith(b'\xff\xfe') else 'utf-16be'} if utf16 else {'utf-8', 'utf8'}
            if encoding.group(1).lower() not in supported:
                return False
        if any(re.fullmatch(r'<!DOCTYPE\s+TS\s*>', item) is None
               for item in re.findall(r'<!DOCTYPE[^>]*>', text, re.IGNORECASE)):
            return False
        root = ET.fromstring(raw, parser=ET.XMLParser(target=_QtTreeBuilder()))
        if not _qt_structure(root):
            return False
        return True
    except (ET.ParseError, ValueError, UnicodeError):
        return False


def _qt_translation(path: Path, relative: str) -> dict[str, Any] | None:
    """Recognize bounded supported Qt XML only after encoding-aware rejection."""
    try:
        if not 0 < path.stat().st_size <= MAX_QT_TRANSLATION_BYTES:
            return None
        with path.open('rb') as source:
            raw = source.read(MAX_QT_TRANSLATION_BYTES + 1)
        if not is_supported_qt_translation_bytes(raw):
            return None
        return {'path': relative, 'format': 'qt-ts-xml-v1',
                'sha256': hashlib.sha256(raw).hexdigest(), 'size_bytes': len(raw)}
    except OSError:
        return None

REASONS = {
    'npm-audit': 'The complete assessed checkout contains no JavaScript dependency manifest or lockfile; npm-audit is not applicable. Standalone JavaScript remains in ESLint scope.',
    'typescript': 'The complete assessed checkout contains no TypeScript source, configuration, or declared compiler input; TypeScript compilation is not applicable. JavaScript remains in ESLint scope.',
}
PYTHON_INPUT_NAMES = frozenset({
    'pyproject.toml', 'poetry.lock', 'pipfile', 'pipfile.lock', 'uv.lock',
    'pdm.lock', 'setup.py', 'setup.cfg', 'environment.yml', 'environment.yaml',
})
SOURCE_REASONS = {
    **REASONS,
    "eslint": "The complete assessed checkout contains no JavaScript or TypeScript source files for ESLint.",
    "cppcheck": "The complete assessed checkout contains no C/C++ source or header inputs; Cppcheck is not applicable.",
    "pip-audit": "The complete assessed checkout contains no Python source, dependency manifest, or lockfile; pip-audit is not applicable. Other applicable scanners remain in scope.",
}


def inventory_digest(inventory: Mapping[str, Any]) -> str:
    value = {key: item for key, item in inventory.items() if key != 'inventory_sha256'}
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()).hexdigest()


def inspect_node_inputs(repo: Path, commit_sha: str, *, max_entries: int = 100_000, requester_scope: bool = False) -> dict[str, Any]:
    paths: list[str] = []
    dependencies: list[str] = []
    typescript: list[str] = []
    eslint_sources: list[str] = []
    qt_translations: list[dict[str, Any]] = []
    python: list[str] = []
    cpp: list[str] = []
    manifests: list[dict[str, str]] = []
    errors: list[str] = []
    root = repo.resolve()
    if not root.is_dir() or not _SHA.fullmatch(commit_sha) or max_entries < 1:
        errors.append('exact_checkout_identity_unavailable')

    def unreadable(_: OSError) -> None:
        errors.append('checkout_directory_unreadable')

    for current, directories, files in os.walk(root, followlinks=False, onerror=unreadable):
        directories[:] = sorted(name for name in directories if name != '.git')
        for name in [*directories, *sorted(files)]:
            path = Path(current) / name
            relative = path.relative_to(root).as_posix()
            if relative == '.git':
                continue
            paths.append(relative)
            if len(paths) > max_entries:
                errors.append('checkout_inventory_limit_exceeded')
                break
            if path.is_symlink():
                errors.append('checkout_symlink_not_inspected')
                continue
            lower = name.casefold()
            from nico.full_assessment_complexity_evidence import CPP_SOURCE_SUFFIXES
            if lower.endswith(CPP_SOURCE_SUFFIXES) and path.is_file():
                cpp.append(relative)
            if lower.endswith(('.py', '.pyi', '.pyx')) or lower in PYTHON_INPUT_NAMES or any(
                fnmatch.fnmatchcase(lower, pattern) for pattern in ('requirements*.txt', 'requirements*.in')
            ):
                python.append(relative)
            if lower in NODE_DEPENDENCY_NAMES:
                dependencies.append(relative)
            translation = _qt_translation(path, relative) if lower.endswith('.ts') else None
            # Requester inventories retain the existing file-based rule. Native
            # inventories exclude positively identified Qt translation documents.
            if requester_scope:
                eslint_input = path.suffix.casefold() in ESLINT_INPUT_SUFFIXES and path.is_file()
            else:
                eslint_input = path.suffix.lower() in ESLINT_INPUT_SUFFIXES and translation is None
            if eslint_input:
                eslint_sources.append(relative)
            if lower.endswith(('.ts', '.tsx', '.mts', '.cts')) or (
                lower.startswith(('tsconfig', 'jsconfig')) and lower.endswith('.json')
            ):
                if translation is not None:
                    qt_translations.append(translation)
                else:
                    typescript.append(relative)
            if lower == 'package.json':
                try:
                    if path.stat().st_size > 1_048_576:
                        raise ValueError('manifest exceeds limit')
                    raw = path.read_bytes()
                    package = json.loads(raw)
                    if not isinstance(package, dict):
                        raise ValueError('invalid package object')
                    manifests.append({'path': relative, 'sha256': hashlib.sha256(raw).hexdigest()})
                    if any(key in package and not isinstance(package[key], dict) for key in (
                        'dependencies', 'devDependencies', 'peerDependencies', 'optionalDependencies'
                    )):
                        raise ValueError('invalid dependency declaration')
                    declared = any(
                        isinstance(package.get(key), dict) and 'typescript' in package[key]
                        for key in ('dependencies', 'devDependencies', 'peerDependencies', 'optionalDependencies')
                    )
                    scripts = package.get('scripts') or {}
                    if not isinstance(scripts, dict):
                        raise ValueError('invalid scripts object')
                    if declared or package.get('types') or package.get('typings') or any(
                        isinstance(command, str) and _TS_COMMAND.search(command)
                        for command in scripts.values()
                    ):
                        typescript.append(relative)
                except (OSError, ValueError, UnicodeError):
                    errors.append('package_manifest_not_completely_inspected')
        if len(paths) > max_entries:
            break
    inventory: dict[str, Any] = {
        'schema': VERSION, 'scope': SCOPE, 'commit_sha': commit_sha,
        'inventory_complete': not errors, 'inspected_path_count': len(paths),
        'inspected_paths_sha256': hashlib.sha256(json.dumps(sorted(paths), ensure_ascii=False, separators=(',', ':')).encode()).hexdigest(),
        'node_dependency_paths': sorted(set(dependencies)),
        # Retain the existing sealed inventory schema for non-requester,
        # non-native checkouts. Only scoped applicability consumes this field.
        **({'eslint_source_paths': sorted(set(eslint_sources))} if requester_scope or cpp else {}),
        **({'requester_scope': True} if requester_scope else {}),
        'typescript_input_paths': sorted(set(typescript)),
        'qt_translation_files': sorted(qt_translations, key=lambda item: item['path']),
        'python_input_paths': sorted(set(python)),
        'cpp_input_paths': sorted(set(cpp)),
        'package_manifests': sorted(manifests, key=lambda item: item['path']),
        'errors': sorted(set(errors)),
        'submodule_content_scope': 'only_content_present_in_the_assessed_checkout',
    }
    inventory['inventory_sha256'] = inventory_digest(inventory)
    return inventory


def valid_input_inventory(value: Any, expected_commit: str) -> bool:
    if not isinstance(value, Mapping):
        return False
    if (
        value.get('schema') != VERSION or value.get('scope') != SCOPE
        or not _SHA.fullmatch(str(expected_commit)) or value.get('commit_sha') != expected_commit
        or value.get('inventory_complete') is not True or value.get('errors') != []
        or type(value.get('inspected_path_count')) is not int
        or value['inspected_path_count'] < 0
        or not re.fullmatch(r'[0-9a-f]{64}', str(value.get('inspected_paths_sha256') or ''))
        or value.get('inventory_sha256') != inventory_digest(value)
    ):
        return False
    if not isinstance(value.get('typescript_input_paths'), list):
        return False
    translations = value.get('qt_translation_files', [])
    if not isinstance(translations, list):
        return False
    seen: set[str] = set()
    for item in translations:
        if not isinstance(item, Mapping):
            return False
        path = item.get('path')
        if (not isinstance(path, str) or not path.lower().endswith('.ts')
                or path.startswith('/') or '..' in path.split('/') or path in seen
                or path in value.get('typescript_input_paths', [])
                or item.get('format') != 'qt-ts-xml-v1'
                or not re.fullmatch(r'[0-9a-f]{64}', str(item.get('sha256') or ''))
                or type(item.get('size_bytes')) is not int
                or not 0 < item['size_bytes'] <= MAX_QT_TRANSLATION_BYTES):
            return False
        seen.add(path)
    return True


def justified_inapplicability(value: Any, scanner: str, expected_commit: str) -> bool:
    if scanner not in SOURCE_REASONS or not valid_input_inventory(value, expected_commit):
        return False
    if scanner == 'eslint' and value.get('requester_scope') is not True and not value.get('cpp_input_paths'):
        # The native route adds this observation for its pinned C/C++ sources.
        # Existing ordinary report applicability and scoring retain their contract.
        return False
    field = {'npm-audit': 'node_dependency_paths', 'eslint': 'eslint_source_paths', 'typescript': 'typescript_input_paths',
             'pip-audit': 'python_input_paths', 'cppcheck': 'cpp_input_paths'}[scanner]
    return value.get(field) == []


def observation_bytes(inventory: Mapping[str, Any], scanner: str) -> bytes:
    return json.dumps({
        'schema': 'nico.node-applicability-observation.v1', 'scanner': scanner,
        'execution_observed': False, 'inventory': inventory,
    }, sort_keys=True, separators=(',', ':'), ensure_ascii=False).encode()
