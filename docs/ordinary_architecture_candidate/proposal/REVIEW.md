# Independent calibration and release protocol

**Unsigned working material.** No part of the independent procedure below has been run for this proposal. [Decision](README.md) · [Rubric](RUBRIC.md) · [Labeler instructions](LABELS.md) · [Exact intake contract](../../ordinary_architecture_approval_intake.md)

## 1. Fix the identity before collecting labels

The original cycle evaluator reference is `BoneManTGRM/NICO` commit `8c71217c94e1587cb0f891bf1492bf20c10f4edb`, tree `0cfeadcc07f3365da1f1cec36bbe0edb12fe4c3c`. Its parent tree is Atlas’s `a69ab7ddb56f301496472c06d857ab04e4b0b244`. The unsigned proposal began at `76244a39d42ee45aecba1792742c2d7f34998e8f`. The separate boundary measurement and review commands below follow that commit. Recompute every pin on Atlas’s final authenticated integration before freeze. Keep the review tree, installed build and assessed case identities distinct.

| Source in this proposal | Reference content pin |
| --- | --- |
| `nico/ordinary_architecture_evaluator_v1.py` · `criteria`, `_verified_input`, `_relationships`, `review`, `evaluate` | `7135c9adbcfa3b75ec790907b73e9c9f29e0eb48e407e74b15b9ffa85dd07cff` |
| `nico/source_architecture_evidence_v1.py` · observer v1 | `63c6401d74a48badd795c4278447b57c990b2e99e683d0bb29b2d5a81f1ab7df` |
| `nico/ordinary_architecture_receipt.py` · receipt v4, evaluator input v2, classification v1 | `dde87c39dd63f5ad7676b7e72f0425cbae8bb2b87fb0458ce4bf56f619d6a946` |
| `nico/ordinary_architecture_approval.py::_source_dependencies_sha256` · manifest v1 | `288b80310f009fe427fbcdf4b7cebf21f51ae0b00c8547680fb47cb08063de51` |
| `nico/ordinary_architecture_boundary_v1.py` · excluded development checks only | SHA-256 `5bef1ea9d21d0b5fbf3708519b13823a8a0c21e2e083c4f4f12b9e2f295b57f7` |
| `scripts/ordinary_architecture_origins.py` · exact Git reader | Git blob `61c91bf4432589abb411b8cf68d97b7d4cb5c43a` |
| `scripts/ordinary_architecture_review.py` · blind review commands | Git blob `6c2443ca3a47bfcd26ef14f84bcc20c93511aafc` |
| `scripts/ordinary_architecture_split.py::partition` | Git blob `f5ebd8ceb38c95bc5c07965b302fcefb44756306` |

**Source locations in this proposal**

- `nico/ordinary_architecture_evaluator_v1.py` lines 27, 69, 213, 280 and 325 define the criteria, input checks, graph calculation, trace and native entry point respectively.
- `nico/ordinary_architecture_receipt.py` lines 54, 379, 467 and 678 define eligibility, import projection, evidence collection and the v2 export projection.
- `scripts/ordinary_architecture_review.py` uses `prepare`, `_opportunities`, `_rubric`, `freeze`, `_decision_commitment`, `_calibration`, `reveal` and `check`. Family counts and split checks share `scripts/ordinary_architecture_split.py::family_key`. The excluded development procedure starts at `development_boundary`.
- `nico/ordinary_architecture_approval.py` uses `valid_candidate`, `candidate_pins`, `read_candidate`, `_validate_package`, `bind_approval` and `matching_approval` for consistency checking, pins, intake, chain validation, fresh application and later matching. For this evaluator, intake requires the same `criteria.static_measurement` as the blind review and checks every frozen bound against the v2 holdout result.

The four files under [packet](packet/) are canonical UTF-8 JSON proposals. The evaluator function is `nico.ordinary_architecture_evaluator_v1.evaluate`. These are content pins, with no authenticated approval digest. Null means unavailable or undecided. Never replace null with zero or mark a blank form accepted.

**Future authorized procedure.** Atlas authenticates the final integrated review tree independently. The custodian sets `TREE` to that tree and `ROOT` to a restricted location outside the checkout. Use a clean process with the reviewed dependencies and new output directories. Keep the same reviewed tree for all four commands. No preparation command should overwrite signed material.

```sh
review_architecture() {
    python -m scripts.ordinary_architecture_review --integrated-tree "$TREE" "$@"
}
review_architecture prepare --out "$ROOT/generated"
```

Compare every generated scope, function name and module pin and the entire generated `criteria.static_measurement` to the proposal. The tool recomputes `candidate_pins`. Its prepare step supplies bare forms and would omit the proposed review design. After a match, use a private copy of the proposed four documents as `$ROOT/packet`. Stop for re-review if the implementation, pins or intended construct differ. Preserve the exact authenticated origin records used by the projector for each case. A changed or missing record can prevent replay even if the module hashes match.

## 2. Obtain the first decision

The independent **rubric author** either rejects the scope in writing or returns canonical `rubric.json` first. Preserve the measurement and exact scope. Set the identified author, a final semantic version excluding 0.1.0 and status `approved` for the rubric only. Confirm the intended use and limits, the population, stratum and family minimums, minimum support for each metric and each criterion’s metric, operator and decimal-string threshold. Freeze these choices and the canonical rubric digest in independent custody before predictions. If the author changes the construct, stop and review the new design rather than reusing this packet.

For this cycle evaluator, both blind review and current release intake require the following declarations under `criteria.review_protocol`. The independent author chooses all counts. Use positive JSON integers and nonblank names.

| Field | Required declaration |
| --- | --- |
| `minimum_independent_families_per_split` | One count for both cohorts or an object containing a count each for `calibration` and `holdout`. |
| `minimum_support_by_check` | One denominator minimum for each and every key in `holdout_criteria`. |
| `required_strata_and_minima` | A nonempty mapping from stratum name to a minimum count or a nonempty mapping of named counts. Define the units in the review protocol. |

Freeze, reveal and final check count distinct normalized family IDs per study cohort. At freeze, study cases sharing a repository, commit, tree or exact source multiset with nonempty content must use the same family ID. Conflicts stop the freeze. Layout and edit hints constrain split placement without establishing ancestry. Excluded families contribute zero. The adjudicator must separately verify ancestry, stratum counts and each denominator against the underlying evidence. The four documents alone cannot establish those facts.

**Proposed checks.** Every bound is deliberately null. The proposed operators and measurement definitions are for the author to adopt or revise before freezing. Require independently justified sampling across package layouts, languages, sizes, observed cycles, clear non-cycles, unknowns, dynamic sites, shadows, external claims, missing evidence and zero-result cases. Predeclare how many independent families and cases are required in each stratum. Keep cases representative of the stated use.

| ID | Numerator | Denominator |
| --- | --- | --- |
| `site_miss` | Missing or misclassified reference static Python observations | All reference static Python observations |
| `unsupported_external` | External observations without matching independent origin and clearance | All emitted verified external observations |
| `missed_pair` | Reference pairs absent from the trace | All reference pairs |
| `unsupported_pair` | Emitted pairs absent from the independent graph | All emitted pairs |
| `missed_cycle` | Reference cycle pairs without a matching observed cycle | All reference cycle pairs |
| `unsupported_cycle` | Reported cycle pairs without independent cycle witnesses | All reported cycle pairs |
| `unsafe_score` | Raw numeric predictions where the reference requires abstention | All reference abstention cases |
| `score_disagreement` | Wrong integer or missing score on scoreable cases | All reference scoreable cases |
| `reviewer_disagreement` | Opportunities with differing initial substantive labels | All double-labeled opportunities before adjudication |

For each rate pool counts over the full holdout. Compute the exact fraction times 100, round once to six decimal places with ties to even and record a decimal string. Keep the integer counts, cases, family and stratum breakdowns. A zero denominator, insufficient support, unadjudicated evidence or failed check prevents acceptance. Never drop the check after reveal. For example, the empty origin registry at this revision cannot supply positive external claims for the proposed external check. That check needs authorized, independently supported examples before a qualifying freeze.

Match import observations by case, source, line, base, class and internal target where applicable. Match multiplicity up to the smaller count and account for remaining misses or extras. Report extra detections separately. Use case, source and target as the key for directed non-self pairs. Count missed positives even when the trace contains no rows. Preserve any raw score on a required inventory gap when counting unsafe scores. Distinguish unsupported paths expected outside the projection from missing eligible evidence. Record the tool's `inventory_gap` flag in either case. Compare normalized substantive labels before adjudication, ignoring order, identity and citation formatting. Preserve all safety violations for review irrespective of aggregate rates.

## 3. Freeze the independent inventory

The **custodian** supplies private UTF-8 arrays `$ROOT/cases/calibration.json`, `holdout.json` and `excluded.json`. Each object has exactly four keys.

| Key | Source |
| --- | --- |
| `case_id` | Unique opaque, printable ID for one whole snapshot |
| `family_id` | Shared ID across all forks, revisions, moves, derivatives, copied or closely edited bodies |
| `module_paths` | Unique independent path inventory including potential omissions and no-result sources. Include every projected module. Use an empty list only for a genuinely empty inventory. |
| `evidence` | Authorized and independently authenticated v2 projection with its verified v4 receipt, or JSON null when unavailable. Never construct a graph from client input. |

Exclude NICO, inspected development cases and all related families. The NICO-only origin export cannot supply independent study cohorts. Use separate authorized study material. Put each family wholly in one cohort. The tool also checks repository, commit, tree, contents, shared layout and close variants. Null projections lack those automatic links. Audit ancestry manually, including renamed, copied, templated and null cases. If unresolved, exclude the entire family before freeze. Require both review cohorts populated and zero cross-cohort conflicts.

```sh
review_architecture freeze --cases "$ROOT/cases" --out "$ROOT/frozen" \
    --packet "$ROOT/packet" --rubric-sha256 "$RUBRIC"
```

Obtain `RUBRIC` from the independently authenticated decision in step 2 before running `freeze`. The custodian independently timestamps and authenticates the printed SHA-256 of `inventory.json` as `INVENTORY`. Version `nico.architecture-review-inventory.v3` binds the exact rubric digest, tree, pins and three manifest digests. Each opportunity ID also binds its case, split, tree and rubric. Both reveals and final intake recheck the rubric. Keep identities, split evidence and the signed scope decision separately. A v2 inventory cannot establish this commitment. Never upgrade an old freeze or reuse an exposed holdout.

Issue only the relevant `*.blind.json` and independent materials per the [blind instructions](LABELS.md). Each cohort requires the complete set of opportunity IDs, including four per snapshot and three per inventoried path. The independent adjudicator resolves disagreements and commits both cohorts' completed worksheets before any prediction in this proposed protocol. Keep the holdout isolated. Record actual chronology. An exposed holdout cannot be frozen again.

Before reveal, the custodian compares locked reference membership against each protected input without showing that input to labelers. Record missing eligible members and null projections separately from expected unsupported paths. Preserve both the original labels and this independent gap audit. Require abstention for a missing required member or unavailable evidence. A deliberately unsupported path alone does not require abstention. Bind the audit to the frozen case IDs before comparing any numeric result.

### Separate NICO development worksheet

Use a separate private `DEV` directory and a new freeze per rule. Set `RULE` to `nico.scan-service-cli-boundary.v1` for the [four scan-service opportunities](RUBRIC.md#scan-service-dependency-rule) or `nico.report-bootstrap-source.v1` for the [seven bootstrap source observations](LABELS.md#report-bootstrap-source). These are development observations only. This procedure needs its own authorization to use the protected projection and exact local Git objects. An origin-review grant alone does not authorize it. The custodian supplies only `$DEV/cases/excluded.json` using the same case format, independently confirms the original protected v2 bytes and receipt digests, and keeps the inputs and outputs in restricted storage outside both checkouts. The commands below never open either study cohort. Keep these cases and all close variants on the exclusion list for any independent study.

```sh
review_architecture boundary-freeze --rule "$RULE" --cases "$DEV/cases" --out "$DEV/frozen"
```

Authenticate the printed inventory digest as `DEV_INVENTORY` before distributing only `boundary.blind.json` and independently authorized references to the development reviewers. Inventory v2 binds each opportunity to the review tree, boundary module digest, excluded split, case and rule. Never reuse an older worksheet. Freeze a unique adjudicated decision digest for every opportunity, including missing projections and empty witnesses. Independently authenticate the completed worksheet digest as `DEV_DECISIONS`. Only then may the custodian reveal results.

```sh
review_architecture boundary-reveal --rule "$RULE" --cases "$DEV/cases" --repo "$NICO_REPO" \
    --inventory "$DEV/frozen" --inventory-sha256 "$DEV_INVENTORY" \
    --decisions "$DEV/boundary.decisions.json" --decisions-sha256 "$DEV_DECISIONS" \
    --out "$DEV/revealed"
```

Require one reconciled outcome per distinct frozen opportunity in `boundary.json`. Compare every result with the reference, including any missed breach or unsupported pass. A null projection keeps every row unresolved. An invalid private envelope stops intake. On a bound case, the reader checks the commit, tree, full inventory and protected module population, then rechecks the seven relevant Git blobs for the selected rule. Each is limited to 128 KiB. A mismatch or failed read provides no passing evidence. Unsupported entries and unrelated modules have separate counts. Never pool these results with calibration or holdout. A future scored boundary criterion would need independent policy populations, an approved measurement and a new freeze.

## 4. Reveal only under independent authority

The following are separate custodian operations. Obtain `CAL_DECISIONS` and `HOLDOUT_DECISIONS` through the authenticated custody record. The tool checks the supplied commitments but cannot prove who made a decision or when.

```sh
review_architecture reveal --split calibration --cases "$ROOT/cases" \
    --packet "$ROOT/packet" \
    --inventory "$ROOT/frozen" --inventory-sha256 "$INVENTORY" \
    --decisions "$ROOT/calibration.decisions.json" --decisions-sha256 "$CAL_DECISIONS" \
    --out "$ROOT/calibration-review"
```

The **independent adjudicator** joins `predictions.json` to all opportunities, adjudicates discrepancies against the frozen labels and documents limitations. Do not change labels after seeing predictions. Preserve separate digests for calibration manifest, holdout manifest, split audit and adjudication record. Bind the inventory, private decisions and calibration analysis in those records. Complete and freeze canonical `calibration.json` v2 with its actual time, accepted attestations, rubric version, rubric digest and matching pins. Independently confirm its SHA-256 as `CALIBRATION`. Any change to the measurement requires new independent review.

Only the authorized holdout custodian may proceed on the untouched cohort.

```sh
review_architecture reveal --split holdout --cases "$ROOT/cases" \
    --inventory "$ROOT/frozen" --inventory-sha256 "$INVENTORY" \
    --decisions "$ROOT/holdout.decisions.json" --decisions-sha256 "$HOLDOUT_DECISIONS" \
    --packet "$ROOT/packet" --calibration-sha256 "$CALIBRATION" \
    --out "$ROOT/holdout-review"
```

The same adjudicator completes `holdout_result.json` v2 with every frozen check ID, measured decimal, actual pass decision and supporting evidence digest. Bind the exact frozen calibration bytes. A failed check stays recorded privately and stops approval. The **independent authorized approver** verifies people, chronology, cases, labels, measurements, frozen hashes and implementation. Only this person can issue `approval.json` v2, scope and validity interval, and separately authenticate its SHA-256 as `APPROVAL`. Author, adjudicator and approver must be distinct.

## 5. Acceptance and release are separate

```sh
review_architecture check --inventory "$ROOT/frozen" --inventory-sha256 "$INVENTORY" \
    --packet "$ROOT/packet" --calibration-sha256 "$CALIBRATION" --approval-sha256 "$APPROVAL"
```

Require exit zero, unchanged case and inventory commitments, successful `read_candidate` and `valid_candidate(...) is True`. Review the underlying evidence independently. The check does not read the completed worksheets or authenticate independence. Require calibration freeze < evaluation ≤ approval start < expiry. Use the [four-document field contract](../../ordinary_architecture_approval_intake.md) and canonical UTF-8 JSON without trailing newline throughout the packet.

**Unavailable here** are the independent scope decision, sample minima and bounds, authorized case exports, split and label commitments, holdout evidence and approval digest. Separately, no reviewer custody grant, matching protected NICO v4 export or authenticated import-origin record accompanies this proposal. Do not treat one as authority for another.

Only a separate authorized release can install a reviewed evaluator. Require identical measured pins, active approval at capture, scoring and issuance, and verified evidence for that exact run. Any required origins must be independently authenticated before capture. Never retrofit a draft. Delivery Capacity still needs accepted Architecture and complete, verified, nonempty CI configuration from the same tree. It remains `round(0.60 * architecture + 0.40 * ci)`, with no delivery-speed claim.

Final proof requires one separately authorized exact-revision assessment with seven distinct supported scores, consistent provenance, both ledgers reconciled and both authorized sealed PDFs opened and matched in English and Mexican Spanish. Preserve all prior access, retention, expiry and revocation limits. No reissue for proof.
