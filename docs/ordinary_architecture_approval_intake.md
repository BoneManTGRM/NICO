# Ordinary Architecture approval intake for Atlas

Repository `BoneManTGRM/NICO` · Proposed evaluator source revision `8c71217c94e1587cb0f891bf1492bf20c10f4edb`

Start with the [unsigned rubric and independent decision sheet](ordinary_architecture_candidate/proposal/README.md). The packet under review is separate from the original blank forms.

**Decision pending.** Keep Architecture and Delivery Capacity blank. No matching independent calibration, frozen holdout result or approval was found in the repository or supplied intake. The reviewed-source pins, function-maintainability profile and draft 0.1.0 cannot supply a grade. This document grants no authorization to assess, publish or deploy.

## Deliver one release packet

Atlas coordinates the authority decision. The authority authenticates three distinct people and their roles. Keep the private manifests, labels, source, raw measurements and custody records with the independent reviewers. The release owner needs the four canonical files below, one reviewed native evaluator in the release and the SHA-256 of `approval.json` confirmed by the approver through an authenticated channel independent of the packet. The proposed function is `nico.ordinary_architecture_evaluator_v1.evaluate`. No decision digest is supplied.

| File | Responsible person | Attestation |
| --- | --- | --- |
| `rubric.json` | Rubric author, with the authority’s acceptance criteria | Define the construct, population, languages, coverage, weights, rationale, uncertainty, abstention, reliability and measurement procedure. Specify the units, precision, rounding, thresholds and sample requirements before opening the holdout. |
| `calibration.json` | Independent adjudicator | Verify independently labeled cases, adjudication and the split. Exclude NICO development examples and related or duplicated cases from the holdout. Freeze the split, rubric, evaluator, input scope and calibration record before evaluation. Retain time-stamped evidence of custody. |
| `holdout_result.json` | Same independent adjudicator | Under separate authorization, evaluate the frozen function on the untouched holdout and attest to the measured result and evidence digest for every predeclared check. Preserve the exact frozen calibration bytes. |
| `approval.json` | Independent authorized approver | Verify identities, source code, population, split membership, custody, chronology, measurements and implementation against the rubric. Approve the exact byte commitments and validity interval or withhold approval. |

Keep withheld decisions outside the release. A missing check, failed requirement or changed measured scope requires independent review. Never tune against the holdout, date a freeze retroactively, or select thresholds for a target control count.

## Before the freeze

The release owner supplies a reviewed, synchronous, top-level function from a versioned `nico.*` Python module. It accepts exactly one required positional dictionary argument, without defaults, variadic arguments or a closure. Keep its scoring logic and constants self-contained. Use a clean process loading the immutable release, including its local helpers. Neither the packet nor an assessed repository may select a Python import.

Call `candidate_pins(evaluate)` in `nico.ordinary_architecture_approval` with that already imported function. It returns `evaluator` (fully qualified name), `evaluator_sha256` (entire module bytes) and `scope`. Use those outputs verbatim. The intake compares the loaded entry point to the compiled module definition without invoking the evaluator. Independent review still has to establish that the helpers and rubric implement the intended measurement.

## Exact input scope

Use the identical `scope` object in all four documents.

```json
{"control":"architecture_debt","evaluator_input_version":"nico.architecture-evaluator-input.v2","evidence":"static_source","observation_version":"nico.source_architecture_observation.v1","observer_sha256":"63c6401d74a48badd795c4278447b57c990b2e99e683d0bb29b2d5a81f1ab7df","projector_sha256":"dde87c39dd63f5ad7676b7e72f0425cbae8bb2b87fb0458ce4bf56f619d6a946","receipt_version":"nico.ordinary-architecture-receipt.v4","source_dependencies_sha256":"288b80310f009fe427fbcdf4b7cebf21f51ae0b00c8547680fb47cb08063de51"}
```

The observer and projector pins cover `nico/source_architecture_evidence_v1.py` and `nico/ordinary_architecture_receipt.py` respectively. The dependency pin covers the canonical manifest in `_source_dependencies_sha256`. Regenerate all pins on the final integrated review tree before freezing. A changed measurement or pin requires fresh independent review.

The evaluator takes one dictionary with `version`, `receipt`, `source_modules`, `package_manifests`, `python_import_base_matches`, `import_classifications`, `runtime_verified` and `ownership_verified`. It returns an integer from 0 through 100 or `None` to abstain. The receipt binds run, customer, project, repository, snapshot, commit, tree, source observation, membership and scope. The protected application also binds the evidence ledger.

The v4 receipt records the full eligible count, observed count, missing count and separate unsupported count. Its `facts.imports` binds the inventory, static sites, any trusted origin pin, local conflicts and detected dynamic sites. Its private `facts.supplement` maps additional verified paths to Git blob ID, SHA-256, byte and line counts, and structural sites. Each site records its kind, line and Python import base where applicable. It holds no file bodies or manifest values. `facts.gaps` accounts for all missing eligible inputs. Verified Qt XML exclusions remain unsupported. Missing reads never reduce the eligible count. The shared primary observation and source coverage measurement stay separate.

Module rows carry language, text digest, same-directory marker or null, and unresolved import count. Markers are observed `__init__.py` or `package.json` files. Static Python import-base matches carry source, target, line and observation count. Explicit unambiguous source packages permit these matches. Runtime resolution, imported symbol identity, ownership, deployed service boundaries, JS/TS resolution, namespace packages and ambiguous or missing targets remain unknown. Review gaps and exclusions even for complete eligible populations. Abstain if required evidence is unsupported.

## Exact package in dependency order

Use precisely the listed keys. Encode each document with Python `json.dumps(document, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("utf-8")` without a trailing newline. Hash those exact bytes. Digests are nonzero lowercase 64-character SHA-256 hex strings. Use timezone-aware ISO 8601 timestamps.

### A · Rubric

| Field | Required content |
| --- | --- |
| `version` | Final major.minor.patch with optional v prefix, excluding 0.1.0 |
| `status` | `approved` for the rubric frozen for evaluation |
| `author` | Identified rubric author |
| `scope` | Exact object above |
| `criteria` | Nonempty object with the reviewed scoring contract |
| `holdout_criteria` | Nonempty object keyed by nonblank check ID. Each value contains exactly `metric` (nonblank definition), `operator` (`<=`, `>=` or `==`) and `threshold` (decimal string) |

For `nico.ordinary_architecture_evaluator_v1.evaluate`, current intake also requires the exact `criteria.static_measurement` and the author’s [review minimums](ordinary_architecture_candidate/proposal/REVIEW.md#2-obtain-the-first-decision) in `criteria.review_protocol`. These requirements apply to new decisions for this evaluator. Archived projection keeps its original contract.

Both `threshold` and `measured` use decimal strings matching `-?(?:0|[1-9][0-9]*)(?:\.[0-9]+)?`. Comparisons use exact decimals. Specify two checks for a two-sided bound.

### Common fields in B, C and D

Each includes all five fields in addition to its own table.

| Field | Required content |
| --- | --- |
| `rubric_version` | A.version |
| `rubric_sha256` | Digest of A |
| `evaluator` | Fully qualified function name |
| `evaluator_sha256` | Digest of the evaluator module |
| `scope` | Exact object above |

### B · Adjudicated calibration and frozen split

| Field | Required content |
| --- | --- |
| `version` | `nico.architecture-calibration.v2` |
| `status` | `accepted` |
| `adjudicator` | Identified independent adjudicator |
| `independently_adjudicated`, `holdout_frozen`, `holdout_disjoint` | Each boolean true |
| `frozen_at` | Time of the independent freeze |
| `calibration_set_sha256`, `holdout_sha256` | Respective private manifest digests |
| `split_evidence_sha256`, `adjudication_sha256` | Digests of the private split audit and adjudication record |

The four private evidence digests in B must be distinct. Preserve B unchanged when evaluating the holdout.

### C · Frozen holdout result

| Field | Required content |
| --- | --- |
| `version` | `nico.architecture-holdout-result.v2` |
| `status` | `accepted` |
| `adjudicator` | Exact B.adjudicator |
| `independent_calibration_sha256` | Digest of B |
| `evaluated_at` | Evaluation time strictly after B.frozen_at |
| `checks` | Exactly the IDs in A.holdout_criteria. Each value contains only `passed` (boolean true), `measured` (decimal string satisfying the frozen comparison) and `evidence_sha256` (digest of private measured evidence) |

### D · Approval decision

| Field | Required content |
| --- | --- |
| `version` | `nico.architecture-approval.v2` |
| `status` | `approved` |
| `approved_by` | Identified independent approver |
| `valid_from`, `valid_until` | Start at or after C.evaluated_at, inclusive. End strictly later, exclusive |
| `independent_calibration_sha256`, `holdout_result_sha256` | Digests of B and C respectively |

## Exact acceptance check

Use a private directory containing the four regular files named above. Supply the approved native function directly and obtain the decision digest separately. The following release-side check requires those three inputs and does not install a release.

```python
from pathlib import Path
from nico.ordinary_architecture_approval import read_candidate, valid_candidate

def check_packet(directory, evaluate, independently_confirmed_sha256):
    candidate = read_candidate(
        Path(directory),
        evaluate=evaluate,
        approval_sha256=independently_confirmed_sha256,
    )
    if valid_candidate(candidate) is not True:
        raise ValueError("architecture_approval_package_mismatch")
    return candidate
```

Acceptance for intake requires a returned `PolicyRelease` and `valid_candidate(candidate) is True`. A missing or noncanonical file, wrong pin, inconsistent scope, mismatched evaluator, invalid order, or failed decimal comparison blocks intake. B must freeze before C is evaluated. D must start at or after C and end after its start. This check neither runs the evaluator nor establishes current validity, authorization, independent custody, label quality or human independence.

## Protected release and automatic application

Only the authorized release owner can embed the approved bytes, independently authenticated decision pin and reviewed function as `_RELEASE` in `nico/ordinary_architecture_approval.py`. No request, environment setting, checkout under assessment or historical report can install one. No release is installed here.

Fresh scoring requires the v2 decision, calibration and holdout contracts together with a v4 receipt and v2 evaluator input. For historical readback only, `_PROJECTION_ONLY` can retain an explicitly trusted older package and its original evaluator module. The v1 decision used a v2 source receipt and committed to its holdout through the calibration document. Its declarations cannot qualify for a new grade or grant. Historical projection validates the original application and receipt without invoking a retired evaluator.

Under separate authorization, a fresh verified receipt with observed modules and no missing eligible input allows `bind_approval` to create `nico.architecture-application.v1` before stage persistence. The protected store witness and `matching_approval` recheck identity, ledger, scope, receipt and current approval. `evaluation_input` verifies source rows. Native v2 records the accepted decision, v3 combines that exact score with verified nonempty direct workflow measurements at 60/40, and v4 reconciles included rows. CI history, workflow counts, parser success and coverage alone cannot establish either grade. Delivery speed remains unmeasured.

## Separate release proof

Under separate authorization verify the fresh application, both receipts, seven supported control rows, agreement of score pair and evidence model across both private final PDFs, release checks and sealed bytes. Code review alone cannot establish seven supported rows.

Retain and independently verify both scoring ledgers. The provider ledger records original row digests, the included-control mean and completeness deductions before publication. The publication ledger recomputes the weighted scores and assurance factors after scanner reconciliation. The two models can produce different totals. Reject a mismatch within either ledger, an unexplained control change or disagreement between the published editions. Neither ledger authorizes an Architecture grade.

## Independent sampling safeguard

Freeze adjudicated opportunities drawn from the full in-scope inventory before showing reviewers any evaluator output. Include places where the evaluator emits no result, to measure misses. Keep nearby versions and near-duplicate modules together when separating calibration from the holdout. The scope above is source pinning only, not an approval.

## Exact import-origin evidence

Use the v4 receipt and v2 evaluator input above. A separately authenticated, release-owned static-origin record may classify exact-snapshot imports. Follow the [candidate review guide](ordinary_architecture_candidate/README.md); an origin record is evidence only, not approval. Keep unproven origins and dynamic imports unresolved.
