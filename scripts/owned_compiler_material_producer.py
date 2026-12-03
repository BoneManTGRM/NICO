"""Compose authenticated process-local resources for the ordinary NICO proof."""
from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import AbstractContextManager, contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from nico.nico_ci_typescript_typegen_inputs_v1 import TrustedTypegenPin, seal_prepared_owned_inputs
from scripts.owned_compiler_runtime_pins import pinned_owned_runtime
from scripts.owned_compiler_vetted_factory import VerifiedCompilerMaterial

if TYPE_CHECKING:
    from scripts.owned_requester_protected_entry import ProtectedProofScope


@dataclass(frozen=True, repr=False)
class VerifiedBuildResources:
    """Borrowed for one proof after the producer has authenticated the receipts."""
    typegen_pin: TrustedTypegenPin
    stage_fd: int
    source_inventory: Mapping[str, str]
    source_mount: Mapping[str, bytes]
    archive_sha256: str
    dependency_fd: int
    compiler_lib_fd: int
    dependency_pins: tuple[tuple[str, str], ...]
    compiler_lib_pins: tuple[tuple[str, str], ...]
    mount_digests: tuple[tuple[str, str], ...]
    runtime_root: Path


def _open_verified_resources(
    *, checkout: Path, expected: ProtectedProofScope,
) -> AbstractContextManager[VerifiedBuildResources]:
    """Authenticate the exact source, preparation, and dependency/resource receipts.

    The protected producer must bind these to the authorized proof scope and
    own the opened descriptors until context exit. Its expected member lists
    and digests must come from independently verified provenance.
    """
    raise ValueError("owned_compiler_verified_resource_producer_unavailable")


@contextmanager
def open_compiler_material(
    *, checkout: Path, expected: ProtectedProofScope,
) -> Iterator[VerifiedCompilerMaterial]:
    with _open_verified_resources(checkout=checkout, expected=expected) as resources:
        archive = seal_prepared_owned_inputs(resources.stage_fd, resources.typegen_pin)
        yield VerifiedCompilerMaterial(
            source_inventory_sha256=resources.typegen_pin.source_inventory_sha256,
            source_inventory=resources.source_inventory,
            source_mount=resources.source_mount,
            archive_sha256=resources.archive_sha256,
            generated_archive=archive,
            dependency_fd=resources.dependency_fd,
            compiler_lib_fd=resources.compiler_lib_fd,
            dependency_pins=resources.dependency_pins,
            compiler_lib_pins=resources.compiler_lib_pins,
            mount_digests=resources.mount_digests,
            runtime=pinned_owned_runtime(resources.runtime_root),
        )
        return
    # A producer's cleanup must never convert a proof failure into success.
    raise ValueError("owned_compiler_material_context_incomplete")
