# NICO Comprehensive Coverage Verifier

Read-only operator tool for reconciling the path counts behind the complexity-coverage
section of one Comprehensive assessment. It does not scan repositories, approve a
report, verify seals, or change release gates. Ordinary does not depend on it.

## Build

Use the existing approved native toolchain. This component has no external dependencies.

    cmake -S native/coverage-verify -B build/coverage-verify
    cmake --build build/coverage-verify

## Evidence stream v1

Supply only an authorized retained NICO export through stdin. The upstream operator
or adapter must verify identity, provenance, and completeness of both source
records before export: matching strings here are not proof of authenticity. Do not
derive both streams from published report totals.

From the NICO repository root, in an existing NICO Python environment, the
operator can project an authorized retained assessment record without rerunning
its scan. Keep the record and pipe private. With Bash, use:

    set -o pipefail
    PYTHONPATH=. python3 native/coverage-verify/export_retained.py < "$retained_record" |
        build/coverage-verify/nico-coverage-verify

The adapter requires existing snapshot accounting to verify and projects path
membership and observations rather than copying totals. Its per-export opaque IDs
cannot be joined across exports.

- First line: tab-separated version (`NICO-COVERAGE-1`), GitHub repository ID
  (`1282576027`, BoneManTGRM/NICO), run ID (`comprun_` plus 32 lowercase hex
  digits), exact commit and tree (40 lowercase hex digits each).
- Inventory rows: 64-lowercase-hex opaque, per-run path ID, tab, then `E`
  (complexity-eligible) or `X` (supported but excluded). One row per supported
  path, sorted by ID, with no duplicates.
- One blank line, then the exact same binding header for the evidence section.
- Evidence rows: same IDs in the same order, then tab and `A` (analyzed),
  `N` (sampled without a result), `U` (eligible but unsampled) or `X`
  (outside eligibility). One row per inventory path; an absent row is not a
  coverage category. End at EOF immediately after the terminating LF.

The independent inventory and evidence projections should use the same opaque
ID mapping in memory; don't send paths, file content, or credentials into the
tool. ASCII and LF only. At most 100,000 paths and 16 MiB total input. The tool
emits only aggregate counts, not identities. Bind the result back to the exact
export in the caller; do not save unbound counts as release evidence.

Use analyzed/eligible and analyzed/supported as two distinct fractions (the
eligible fraction is not applicable at zero eligible). Exit 0 means input
accounting reconciled, not that coverage was complete. A binding, membership,
syntax, eligibility or budget failure yields a nonzero exit and a short,
non-identifying reason.

## Qualification still required

An authorized retained evidence readback is still required. Before commissioning,
verify exact counts and four reason buckets against the
existing Python report on a real retained NICO run, and compare both localized
editions. Record the exact source commit/tree, native compiler, build inputs
and baseline separately. Do not count this build as a provider run or a native
release pass.

## Retained-record qualification mode

The normal build does not run assessments. To qualify, configure with
`-DNICO_COVERAGE_REQUIRE_BASELINE=ON` and supply these explicitly approved
CMake cache variables:

- `NICO_COVERAGE_BASELINE_INPUT`: absolute path to one approved, read-only
  coverage export from a real retained NICO assessment.
- `NICO_COVERAGE_BASELINE_INPUT_SHA256`: digest of those exact exported bytes.
  Save that one export privately; the opaque IDs change on every new export.
- `NICO_COVERAGE_BASELINE_COUNTS_SHA256`: digest of the independent, canonical
  one-line expected counts in the executable's documented output format.
  Derive the reference from reviewed original evidence, not from this executable.

Build, then run `ctest --test-dir build/coverage-verify --output-on-failure`.
Qualification mode refuses missing inputs at configuration and registers one
test. The test rejects a changed export, unsuccessful reconciliation, or
different counts. Neither assessment rows nor output counts are printed by
the harness. Pin the build's source tree and compilation database separately.
An ordinary build with zero tests is not qualification evidence.
