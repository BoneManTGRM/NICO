# Modified Semgrep Community Edition 1.185.0 for NICO qualification

Copyright (C) Semgrep Inc. and the original contributors. No warranty.
This is a locally modified Linux x86-64 build, not an official binary.
The combined executable is offered under GPL version 3. Original components
retain their notices and licenses, including LGPL 2.1 for Semgrep. The
budget modifications are available under LGPL 2.1. You may modify, relink
and reverse engineer for debugging those modifications. No registry
snapshot, commercial engine, NICO application or NICO assessment is bundled.

On 2026-12-24 NICO changed src/tainting/OSS_dataflow_tainting.ml and
src/engine/Match_rules.ml to give selected rule computations bounded
additional time. The patch identifies every change. The output
from xz -dc core.xz is semgrep-core, SHA-256
2c26456ec2d25988e90b494b542a1186bab3225003fe8689aa9f8c5fdc9b8344.

## Corresponding source at the same Git revision

Extract the three source tars into an empty directory. distribution/
contains COPYRIGHT, LICENSE, licenses/ (including GPL-3), the exact
Semgrep source archive at 9240f708f8d7e2fbd38b67aa6cd17704b1f81e14,
the upstream tree-sitter archive, engine.diff, source checksums, package
versions, opam metadata and the final clean compile script. The OCaml
archive includes original licenses in dep-doc, archive inputs addressed
by opam checksum under download-cache and Git inputs by commit under
git-source (for pyro-caml only the instrumentation and PPX project
sources are needed, not the independent Rust and Windows vendor tree).
The native archive includes curl 8.5.0 and the Alpine library recipes,
sources, notices and patches. See the contained source archives for
respective copyright holders, licensing terms and linking exceptions.

To rebuild or relink, use Alpine 3.23 amd64 and the listed alpine.versions.
Unpack src.tar.gz with one leading component removed at /src/semgrep.
Follow its Dockerfile and Makefile for opam-init, switch (OCaml fork
4046c817ed2ed5c2431300902d1bd306230bf3dd) and install-deps-for-semgrep-core
with the provided source inputs and opam.versions. Use the supplied
curl source for scripts/build-static-libcurl.sh. Build Alpine dependencies
with the supplied APKBUILD files if replacing libraries. In a clean
/src/semgrep, apply engine.diff with patch -p1. Use the supplied ts.tar.gz
for v0.26.3.tar.gz as in clean.sh. Set SEMGREP_GIT_COMMIT to the upstream
SHA above, OPAMJOBS=4 and MAKEFLAGS=-j4. Run opam exec -- make core.
Check compiled.sha against the source tree. The retained clean.sh expects
the prepared compiler environment on stdin, src.tar.gz and ts.tar.gz at
the filesystem root, engine.diff at /review.diff and compiled.sha at
/source.sha. No compiler image or private build environment is distributed.
