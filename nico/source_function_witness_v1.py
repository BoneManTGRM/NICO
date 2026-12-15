"""Read-only reference from trusted server persistence, not cryptographic attestation."""
from __future__ import annotations

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from nico.source_function_collection_v1 import validate_collection
from nico.source_function_measurements_v1 import _json

STORE_STATE_KEY = '_source_function_conformance_store'
_CURRENT = ContextVar('source_function_witness', default=None)
_ARCHITECTURE_DECISION = ContextVar('ordinary_architecture_decision', default=None)
_TOKEN = object()


def _binding(context: dict, repository: dict, complexity: dict) -> str:
    identity = {key: context[key] for key in ('run_id','customer_id','project_id','repository','commit_sha','evidence_ledger_id')}
    snapshot = context['prior_stage_results']['immutable_repository_snapshot']['snapshot']
    return _json({'identity':identity, 'snapshot':snapshot, 'repository':repository, 'complexity':complexity})


@dataclass(frozen=True, init=False)
class _Witness:
    binding: str

    def __init__(self, binding: str, token: object):
        if token is not _TOKEN:
            raise TypeError('witness_requires_trusted_reader')
        object.__setattr__(self, 'binding', binding)

    def matches(self, context: dict, repository: dict, complexity: dict) -> bool:
        return self.binding == _binding(context, repository, complexity)


def valid_witness(witness: object, context: dict, repository: dict, complexity: dict) -> bool:
    return type(witness) is _Witness and witness.matches(context, repository, complexity)


class _RepositoryWitness(_Witness):
    """A snapshot/receipt match grants no function conformance authority."""


def _repository_binding(context: dict, repository: dict) -> str:
    # Only the scoring inputs need to cross this boundary. Never clone the
    # full source observation or the complexity and scanner populations here.
    scope = {k: repository.get(k) for k in (
        'status', 'run_id', 'customer_id', 'project_id', 'repository', 'evidence_id',
        'snapshot_id', 'snapshot_commit_sha', 'snapshot_tree_sha', 'idempotent_reuse',
        'architecture_receipt', 'architecture_approval', 'workflow_receipt',
    )}
    architecture = repository.get('architecture_evidence')
    observation = architecture.get('source_observation') if isinstance(architecture, dict) else None
    scope['observation_sha256'] = observation.get('observation_sha256') if isinstance(observation, dict) else None
    # The workflow join recomputes this commitment before using the tree
    # paths. Bind the stored digest without copying the whole acquisition.
    manifest = repository.get('execution_input_manifest')
    scope['manifest_sha256'] = manifest.get('manifest_sha256') if isinstance(manifest, dict) else None
    return _binding(context, scope, {})


def witnessed_repository(context: dict, repository: dict) -> bool:
    witness = current_witness()
    return type(witness) is _RepositoryWitness and witness.binding == _repository_binding(context, repository)


def record_architecture_decision(proof: dict) -> None:
    """Carry the native v2 decision into v3 only within this scoring call."""
    if type(current_witness()) is _RepositoryWitness:
        _ARCHITECTURE_DECISION.set(_json(proof))


def witnessed_architecture_decision(proof: dict) -> bool:
    return type(current_witness()) is _RepositoryWitness and _ARCHITECTURE_DECISION.get() == _json(proof)


def load_witness(store, context: dict, *, for_scoring: bool = False) -> _Witness | None:
    """Store is supplied by server wiring only; never resolve it from context."""
    from nico.comprehensive_run_record import validate_comprehensive_run_record
    from nico.comprehensive_run_store import ComprehensiveRunStore, _decode_run_payload
    if not isinstance(store, ComprehensiveRunStore):
        return None

    def consume(row, restore):
        # restore() initializes absent commitments. Reject first: this reader cannot write.
        if row[1] is None or row[2] is None:
            return None
        payload = _decode_run_payload(row[0])
        if not isinstance(payload, dict) or validate_comprehensive_run_record(payload)['status'] != 'valid':
            return None
        identity = payload['identity']
        expected = [identity[k] for k in ('run_id','customer_id','project_id','repository','commit_sha','evidence_ledger_id')]
        expected += [payload[k] for k in ('status','revision','terminal','integrity_sha256','updated_at')]
        if list(row[3:]) != expected:
            return None
        if any(context.get(k) != identity.get(k) for k in ('run_id','customer_id','project_id','repository','commit_sha','evidence_ledger_id')):
            return None
        restored = restore()  # Same row; validates review history, without legacy commitment writes.
        stage = 'repository_and_delivery_evidence'
        if stage not in restored['completed_stages']:
            return None
        stages = restored['stage_results']
        repository = stages[stage]['repository_evidence']
        trusted_context = {**identity, 'prior_stage_results': stages}
        if for_scoring:
            for name in ('immutable_repository_snapshot', stage):
                result = stages[name]
                if (name not in restored['completed_stages'] or result['status'] != 'complete'
                        or result['stage_id'] != name
                        or any(result[k] != identity[k] for k in ('run_id','repository','commit_sha','evidence_ledger_id'))):
                    return None
            return _RepositoryWitness(_repository_binding(trusted_context, repository), _TOKEN)
        complexity = stages[stage]['complexity_evidence']
        if not validate_collection(complexity):
            return None
        # Canonical serialization creates an immutable defensive copy. No row/closure escapes.
        return _Witness(_binding(trusted_context, repository, complexity), _TOKEN)

    try:
        return store._consume_read_snapshot(context['run_id'], consume)
    except Exception:
        # Optional read-only evidence: unavailable storage cannot grant numeric credit
        # or turn an existing report into a new acceptance failure.
        return None


def current_witness():
    return _CURRENT.get()


@contextmanager
def witness_scope(witness):
    token = _CURRENT.set(witness)
    decision = _ARCHITECTURE_DECISION.set(None)
    try:
        yield
    finally:
        _ARCHITECTURE_DECISION.reset(decision)
        _CURRENT.reset(token)
