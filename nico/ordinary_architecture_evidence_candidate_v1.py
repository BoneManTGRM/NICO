"""Inert Architecture evidence contract candidate; no release or scoring authority."""
import hashlib
import json
import re
from dataclasses import dataclass

PREFIX = b'NICO:PRIVATE:architecture-host:v1\0'
MAX_AGE = 900

_RULES = ('scan-cli-forbidden','scan-config-required','scan-governance-required','scan-store-required')

@dataclass(frozen=True)
class Pins:
    owner: str
    owner_key: bytes
    evidence_authority: str
    evidence_key: bytes
    deployment: str
    deployed_commit: str
    deployed_tree: str
    nonce: str
    binding: tuple
    policy_sha256: str

_HOST_PINS = None

def canonical(doc):
    return json.dumps(doc, sort_keys=True, separators=(',', ':'), ensure_ascii=True, allow_nan=False).encode('ascii')

def _read(raw, sig, public, purpose, authority):
    if type(raw) is not bytes or not 0 < len(raw) <= 65536 or type(sig) is not bytes or len(sig) != 64:
        raise ValueError('envelope limits')
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey

    Ed25519PublicKey.from_public_bytes(public).verify(sig, PREFIX + purpose.encode('ascii') + b'\0' + raw)
    doc = json.loads(raw)
    if type(doc) is not dict or canonical(doc) != raw or doc['purpose'] != purpose or doc['authority'] != authority:
        raise ValueError('envelope binding')
    return doc

def _candidate(pins, now, owner, providers):
    """Private adapter boundary: pins, time and shape must come from the host, not requests."""
    if pins is None:
        return 'disabled-no-private-pins'
    try:
        from cryptography.exceptions import InvalidSignature
    except ImportError:
        return "unavailable-verifier"
    try:
        if (pins.owner == pins.evidence_authority or pins.owner_key == pins.evidence_key or
            any(type(x) is not str or not x or x != x.strip()
                for x in (pins.owner,pins.evidence_authority,pins.deployment,pins.nonce))):
            return 'authority-boundary'
        for ident, size in ((pins.deployed_commit,40),(pins.deployed_tree,40),(pins.policy_sha256,64)):
            if type(ident) is not str or not re.fullmatch(f'[0-9a-f]{{{size}}}',ident) or ident == '0'*size:
                return 'invalid-pins'
        a = _read(*owner,pins.owner_key,'owner-adoption',pins.owner)
        r = _read(*providers,pins.evidence_key,'deployment-evidence',pins.evidence_authority)
        if (a['nonce'] != pins.nonce or r['nonce'] != pins.nonce or
            a['policy_sha256'] != pins.policy_sha256 or
            r['adoption_sha256'] != hashlib.sha256(owner[0]).hexdigest()):
            return 'detached-binding'
        b = dict(pins.binding)
        deployment = (pins.deployment,pins.deployed_commit,pins.deployed_tree)
        if len(b) != len(pins.binding) or any(
            tuple(item[k] for k in ('deployment','deployed_commit','deployed_tree')) != deployment
            for item in (a,r)
        ):
            return 'deployment-binding'
        adoption, receipt = a['adoption'], r['receipt']
        for item in (adoption,receipt):
            if (type(now) is not int or type(item['issued']) is not int or type(item['expires']) is not int or
                not item['issued'] <= now < item['expires'] <= item['issued'] + MAX_AGE):
                return 'time-window'
        result = _shape(b, adoption, receipt, now)
        if result != 'protected-host-verification-required':
            return result
        return 'private-authenticated-contract-only'
    except (InvalidSignature, ValueError, AttributeError, KeyError, TypeError, RecursionError):
        return 'invalid-envelope'

def _shape(expected, adoption, receipt, now):
    """Only rejects inconsistent projections; no caller-supplied trust or PASS path."""
    keys = {'repo','run','commit','snapshot_tree','ledger','customer','project','snapshot_id',
            'rule_digest','inventory_digest','observation_digest','membership_digest','import_digest'}
    try:
        if set(expected) != keys or expected['repo'] != 'BoneManTGRM/NICO':
            return 'binding'
        if any(type(v) is not str or not v or v != v.strip() for v in expected.values()):
            return 'binding'
        if any((not re.fullmatch('[0-9a-f]{40}',expected[k]) or expected[k] == '0'*40) for k in ('commit','snapshot_tree')):
            return 'binding'
        if any((not re.fullmatch('[0-9a-f]{64}',v) or v == '0'*64) for k,v in expected.items() if k.endswith('_digest')):
            return 'binding'
        if adoption['kind'] != 'owner-adoption' or receipt['kind'] != 'production-assessment':
            return 'wrong-purpose'
        for item in (adoption,receipt):
            if item['binding'] != expected:
                return 'binding'
            if any(type(n) is not int for n in (now,item['issued'],item['expires'])) or not item['issued'] <= now < item['expires']:
                return 'stale'
        if adoption['issued'] > receipt['issued']:
            return 'chronology'
        if receipt['scope'] != 'verified-complete' or receipt['origin'] != 'live':
            return 'incomplete-or-not-live'
        readers = receipt['readers']
        ids = adoption['reader_ids']
        if type(ids) is not list or len(ids)!=2 or not all(type(i) is str and i and i == i.strip() for i in ids) or len(set(ids))!=2:
            return 'reader-identities'
        if type(readers) is not list or [r['id'] for r in readers] != ids:
            return 'reader-identities'
        for reader in readers:
            rows = reader['rows']
            if type(rows) is not list or tuple(x['rule'] for x in rows)!=_RULES:
                return 'rule-inventory'
            for row in rows:
                if set(row) != {'outcome','rule','lines','uncertain_lines','dynamic_lines'} or row['outcome'] not in ('pass','violation'):
                    return 'unresolved'
                if row['uncertain_lines'] != [] or row['dynamic_lines'] != []:
                    return 'unresolved'
                sites = row['lines']
                if type(sites) is not list or any(type(x) is not int or x<1 for x in sites) or sorted(set(sites)) != sites:
                    return 'sites'
                requires_site = (row['rule'] == _RULES[0]) == (row['outcome'] == 'violation')
                if bool(sites) != requires_site:
                    return 'site-disposition'
        if readers[0]['rows'] != readers[1]['rows']:
            return 'reader-disagreement'
    except (KeyError,TypeError,ValueError):
        return 'malformed'
    # These are only compatibility checks. Neither labels nor hashes prove authority.
    return 'protected-host-verification-required'


def status():
    """No callable production integration or caller-supplied trust keys."""
    return 'disabled-no-private-pins'
