"""Private process-local compiler factory for the exact protected NICO proof.

Only independently authenticated build inputs may come from the caller. This
factory is not an authentication primitive or an entry point; never populate it
from requester input, a submitted manifest, job logs alone, or ambient env.
"""
from dataclasses import dataclass
from hashlib import sha256
from hmac import compare_digest
from pathlib import Path
import re
from types import MappingProxyType
from typing import Mapping

from nico.nico_ci_typescript_typegen_inputs_v1 import MAX_ARCHIVE, TrustedTypegenPin
from nico.nico_commissioned_typescript_closure_v1 import load_vetted_mounts
from nico.nico_commissioned_typescript_inputs_v1 import COMMIT, REPOSITORY, TREE, Commission
from nico.nico_owned_proof_compiler_v1 import OwnedProofCompiler
from nico.nico_typescript_confined_bridge_v1 import (
    AssessedIdentity, OwnedTypeScriptPolicy, TrustedCompiler, _prepare_owned_input,
)
from scripts.owned_compiler_runtime_pins import pinned_owned_runtime

_PRODUCER = "d2fff0acb8638aebca8408947bea3ebec1583435"
_PREPARATION_RECEIPT = "8a23b79c8c2f0d81a1fed3e4794ed339f4f468aa2c93a6c3fc8d05d10798d2a5"
_COMPILER_LIBS = "812f56c8d8a031e359fada05d4820b4a1d5b48b5c3fdd862f653f2a5e34affec"
_GENERATED = (
    ("cache-life.d.ts", "4f984436b10cfb43ccf7fc3114dcb851cbefa4d58b7d8ae741aaae0f6e330129"),
    ("root-params.d.ts", "f3387dd7800eec3c34273f7a8efad13e864598c7e8f788d321e407390989bb59"),
    ("routes.d.ts", "b964ddf5bc213e55e4795fb8048fc434d76694903e5ac413747351805364c7a7"),
    ("validator.ts", "9d6a4a77ec94d611cb33ba67fd6d65d2fe84b2998c3a3ec011c8d56b7837c142"),
)
_HEX = re.compile(r"[a-f0-9]{64}")
_SCAN = re.compile(r"scan_snapshot_requester_[a-f0-9]{64}")


@dataclass(frozen=True)
class VerifiedCompilerMaterial:
    """Produced by the protected verifier, not a payload/schema to deserialize."""
    source_inventory_sha256: str
    source_inventory: Mapping[str, str]
    source_mount: Mapping[str, bytes]
    archive_sha256: str
    generated_archive: bytes
    # Borrow already-open immutable descriptors for the protected proof's lifetime.
    dependency_fd: int
    compiler_lib_fd: int
    dependency_pins: tuple[tuple[str, str], ...]
    compiler_lib_pins: tuple[tuple[str, str], ...]
    mount_digests: tuple[tuple[str, str], ...]
    runtime: TrustedCompiler


def build_vetted_factory(material: VerifiedCompilerMaterial):
    """Adapt verified process-local material to the original reservation join."""
    if type(material) is not VerifiedCompilerMaterial or type(material.runtime) is not TrustedCompiler:
        raise ValueError("owned_compiler_factory_material_missing")
    if not isinstance(material.runtime.node, Path):
        raise ValueError("owned_compiler_factory_runtime_mismatch")
    runtime = pinned_owned_runtime(material.runtime.node.parent.parent)
    if material.runtime != runtime:
        raise ValueError("owned_compiler_factory_runtime_mismatch")
    digests = dict(material.mount_digests)
    if (type(material.mount_digests) is not tuple
            or len(material.mount_digests) != 4
            or set(digests) != {"source", "generated", "dependencies", "compilerLibs"}
            or any(not isinstance(v, str) or not _HEX.fullmatch(v) for v in digests.values())
            or digests["compilerLibs"] != _COMPILER_LIBS
            or not _HEX.fullmatch(material.source_inventory_sha256)
            or not _HEX.fullmatch(material.archive_sha256)
            or type(material.generated_archive) is not bytes
            or not 0 < len(material.generated_archive) <= MAX_ARCHIVE
            or not compare_digest(sha256(material.generated_archive).hexdigest(), material.archive_sha256)):
        raise ValueError("owned_compiler_factory_material_mismatch")
    # Freeze in-memory source maps so subsequent mutation cannot alter a retry.
    inventory = MappingProxyType(dict(material.source_inventory))
    source = MappingProxyType(dict(material.source_mount))
    dependencies, compiler_libraries = load_vetted_mounts(
        dependency_fd=material.dependency_fd, compiler_lib_fd=material.compiler_lib_fd,
        dependency_pins=material.dependency_pins, compiler_lib_pins=material.compiler_lib_pins,
    )
    pin = TrustedTypegenPin(
        _PRODUCER, COMMIT, TREE, material.source_inventory_sha256, _PREPARATION_RECEIPT, _GENERATED,
    )
    # The real bridge validates all four mount digests and both byte ceilings,
    # and the final runtime ancestry, before there can be a reservation.
    _prepare_owned_input(
        policy=OwnedTypeScriptPolicy(_PRODUCER, pin, material.mount_digests),
        verified_producer_commit=_PRODUCER, assessed=AssessedIdentity(REPOSITORY, COMMIT, TREE),
        verified_source_inventory=inventory, source_mount=source,
        private_generated_bundle=material.generated_archive, dependency_mount=dependencies,
        compiler_lib_mount=compiler_libraries, runtime=runtime,
    )

    def bind(assessment_id, reserved_scan_id):
        if (not isinstance(assessment_id, str) or not assessment_id
                or not isinstance(reserved_scan_id, str) or not _SCAN.fullmatch(reserved_scan_id)):
            raise ValueError("owned_compiler_factory_reservation_missing")
        commission = Commission(
            producer_commit=_PRODUCER, producer_run_id="47150863312", producer_attempt="1",
            assessment_id=assessment_id, scan_id=reserved_scan_id, next_version="16.3.5",
            source_inventory_sha256=material.source_inventory_sha256,
            verified_producer_receipt_sha256=_PREPARATION_RECEIPT, generated_hashes=_GENERATED,
            archive_sha256=material.archive_sha256, mount_digests=material.mount_digests,
            runtime=runtime,
        )
        # The descriptor loader already returned frozen, verified bytes.
        # The bridge rechecks the runtime and inputs at compiler execution.
        return OwnedProofCompiler(commission, inventory, source, material.generated_archive,
                                  dependencies, compiler_libraries)

    return bind
