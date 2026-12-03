"""Runtime pins for the reviewed ordinary proof, not installation or execution."""
from pathlib import Path

from nico.nico_typescript_confined_bridge_v1 import TrustedCompiler


def pinned_owned_runtime(root: Path) -> TrustedCompiler:
    """Construct pins only; the consumer must verify immutable paths as non-root.

    Root must name the independently installed, root-owned runtime, beneath
    immutable ancestors. Place neither the runtime nor an ancestor inside the
    runner's writable work directory. All five digests are reviewed source
    bytes; never replace these with hashes of the installation under review.
    """
    if not isinstance(root, Path) or not root.is_absolute():
        raise ValueError("owned_runtime_root_invalid")
    return TrustedCompiler(
        node=root / "bin/node",
        node_sha256="a7ec1b37e6ff9d187e4198c5b6df9a4eb1c74dd31804fb3bac55cc4ceca1ac01",
        node_version="v24.22.3",
        driver=root / "proof/nico_typecheck_confined_driver_v1.cjs",
        driver_sha256="f40666b9326a7c373c5f21319c129a78e563d36de029ccb00506a920b15d9888",
        host=root / "proof/nico_typecheck_virtual_host_v1.cjs",
        host_sha256="ef0a5595e7bc9c0c64906b1feca3ee678a00d9d9a709d637261cdbda112eeb37",
        compiler_entry=root / "typescript/lib/typescript.js",
        compiler_entry_sha256="569177652966bd528c319171c7dd22860dbf72bde116cbc4f644f1d02bb12e39",
        package_json_sha256="9332e97c30d3e53ed54910b89207ed657fb444066484df6e5b6965bf130865e9",
        compiler_version="6.0.3",
    )
