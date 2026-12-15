# Direct Python dependencies

**Unsigned scope decision** · Ordinary Architecture · Draft 2 · 2026-12-13

**Is this scope defensible for grading conformance to declared direct Python dependency rules at one repository revision?**

### Proposed profile · Explicit Python packages v1

Eligible repositories use the repository root as the sole verified import root for the reviewed first-party Python packages. Each package has a verified `__init__.py`. The policy authority must authenticate the revision, complete rule list, file map and exclusions. Require exact Git bytes and a complete protected inventory.

Each rule says whether a source file must or must never import a specific internal module. A confirmed import needs an exact absolute base, line and unique target. Absence requires a complete search. The claim covers static imports only.

### Three decision examples

- A confirmed import of a forbidden module violates the rule even without a cycle.
- A possible relative, indirect or dynamic match leaves absence unproved.
- A signed exclusion for a one-file tool makes the rule inapplicable.

**Withhold the grade** if scope or required evidence is unverified, any applicable rule remains undecided or no rules apply. Preserve confirmed findings.

### Your decision before seeing predictions

As independent author, **accept or reject this scope**. Authenticate your decision against this draft’s digest and state your authority, independence and date. If rejecting, identify the gap that prevents a defensible grade.

If accepting, supply these inputs before freezing the study.

- **Rubric** — eligible repositories, rules, exclusions and mandatory abstentions.
- **Evaluator** — evidence needed to confirm an import, prove absence or record uncertainty.
- **Cohort plan** — representative repository families, required cases and how to keep related revisions together.

Later, before sampling, independently justify the minimum evidence required for each comparison and the acceptable error bounds.

## Rule and evidence matrix

**Engineering appendix** · Proposed scope only · No eligible evaluator or scoring approval

### One unit per declared obligation

The proposed **Explicit Python packages v1** profile covers a bounded component set within a repository, even when other languages exist elsewhere. One obligation is an ordered pair of regular Python files and a direct rule. Include isolated sources and expected absences. Never enumerate obligations from discovered edges. Duplicate sites remain evidence for one obligation. Reject contradictory declarations and duplicate keys before prediction.

| Proposed rule | Policy and applicability | Evidence and disposition |
| --- | --- | --- |
| **Forbid base v1** | The repository policy authority explicitly forbids S importing T. Both belong to the signed component map. S → T only. No exceptions. | One corroborated absolute base targeting T violates the rule. No reverse path is required. Only a complete negative search establishes conformance. |
| **Require base v1** | The same policy authority requires S to import T. Both belong to the signed component map. S → T only. No exceptions. | One corroborated absolute base targeting T establishes conformance. Only a complete negative search establishes violation. |

**Declaration contract to review.** Freeze issuer and authority evidence, policy ID, version, canonical digest, effective repository, commit and tree, rule ID, authenticated reference and lines, component membership, S, T, absolute base, direction, polarity and applicability. Applicable rules require an empty `exceptions` list. Only explicitly excluded rows may name an exclusion reason. Changes to a frozen mapping, exclusion or rule require new review. The independent rubric author determines admissibility.

### Limits on a decision

- **Included.** Regular `.py` files under the repository root with verified `__init__.py` files through the package chain. The terminal name must resolve uniquely. Count aliases against the original base. In `from a import b`, the base is `a`. This alone cannot establish a dependency on `a.b`. Multiple sites and names add no weight.
- **Unknown.** Missing policy or endpoint, conflicting package, unresolved origin, incomplete evidence or a dynamic edge that can affect the answer. An indirect or relative spelling that could change the result blocks a negative conclusion. A proved direct import settles either rule despite an unrelated uncertainty. Apply the overall evidence gates separately.
- **Not applicable.** Require affirmative evidence that the signed rule excludes this component or profile. A missing named file does not prove exclusion. Keep the exclusion and reason outside the applicable denominator.
- **Withhold the grade.** Stop on any undecided applicable obligation, unverified population, failed input gate or empty applicable set. A custody failure denies the read. Never turn it into a finding.

## What the protected input can prove

**Combined baseline** · BoneManTGRM/NICO · `055c8882a8f35ebca6feccac0627fafe12d3940a`

Tree `fc937b00394d06c8c4a822f452a9e99f03d92b96`. The private direct-policy work described below extends this baseline. Both proposed rules use the same evidence chain.

| Stage and code | Required join and failure behavior |
| --- | --- |
| **Custody** · `_authorized_read`, `_read_under_access`, `_protected_export` | Join the original reservation, authorized repository, run, customer, project, revision, integrity, ledger, snapshot, commit and tree. Bind the receipt, observation and export hashes. Ledger authority lives in the run binding outside the projection. |
| **Receipt v4** · `build_receipt` | Verify identity and digest, positive equal eligible and observed counts, zero missing entries and gaps. Reconcile complete path, mode and object inventory, member hashes, supplement, unsupported entries and exclusions. Match `facts.imports` inventory, sites, dynamic lines and origin commitments. |
| **Evaluator input v2** · `evaluation_input` | Verify `source_modules` and `import_classifications`. Match S, physical statement line, exact absolute base, alias count, `verified_internal` and T. Check Git bytes and AST against the same site. `python_import_base_matches` alone merges different bases on a line. |
| **Complete absence** · `_reproduce` and `_protected_targets` | Reconcile all applicable source files, syntax, import counts, zero-site files, dynamic locations and classifications. For external sites require authenticated roots, exact origin and shadow clearance. Keep `origin_status` as a separate gate. A missing edge in a partial list proves nothing. |

**For both rules.** Freeze the source and target hashes from `source_modules`. Match the inventory and `sites_sha256` to the full site population. A verified match violates a prohibition or satisfies a requirement. For the opposite decisions, retain the searched source hash, zero matching sites, checked lines, `facts.imports.dynamic`, unresolved sites and exclusion reasons. Never invent a line for an absence.

**Case gate.** The study withholds a prediction on absent input, inventory gaps or failed `origin_status`. An unverified absolute external origin can block the whole case. A dynamic site can survive that gate and still require the evaluator to abstain.

### Private evidence and independent study requirements

**Excluded NICO case only.** The private release can supply a `SignedPolicy` for `explicit-python-packages.v1`. `ordinary_direct_policy_v1.inventory` verifies the authority, Ed25519 signature, canonical document, validity window, repository, commit, tree, component map and declared population. Missing policy yields no direct rules. An invalid supplied policy denies access. Independent review must still establish completeness.

**Independent scoring study.** Its v2 input still lacks a protected direct-policy binding and raw source. Pin the policy schema, authority and lookup in the evaluator and rubric. Commit case mappings privately before prediction and shield holdout identities and rules from developers. Version and independently review any input extension. The study's `_predict` returns a case value or abstention, missing modules and reason. Rule-level comparisons still require a separately authorized trace linking each obligation to the evaluator, input, witnesses, state and reason.

## Trace through the private reviewer

**Excluded development evidence** · Static trace only · No claim of an observed run

**Private direct-policy extension.** The blind freeze binds the receipt, policy, rule population and reader digest. Each declaration has its own opportunity, separate from the eleven fixed checks. On authorized reveal, `_declared_rows` joins each opportunity to `ordinary_direct_imports_v1.observe`, available endpoint hashes, state, reason and site evidence. A signed exclusion requires `explicit_scope_exclusion` or `single_file_no_layer_rule`. The latter also requires a verified single-file inventory. These observations carry no score or study weight.

### A required dependency, end to end

1. **Declaration.** `tests/test_local_governance_service.py:167` requires the literal import of `decide_action` from `nico.local_governance_service`. The test SHA-256 is `c05d17684f9f420a78dae95047c232395348dbf5dd7a29406eb74fd8efabca4e`. The candidate site is `nico/local_scan_service.py:8`. The target is `nico/local_governance_service.py`.
2. **Evidence.** The private freeze commits the run and reviewed source, rule descriptors and excluded worksheet. On separately authorized reveal, `_project` rechecks the reservation, v4 receipt, v2 projection and Git inventory. `_boundary_snapshot` verifies the policy, source, initializer and target blobs. For Require base v1 the relevant site would be line 8, base `nico.local_governance_service`, one observation, exact internal target. The existing rule additionally needs `_imports` and `_judge` to confirm the literal member from Git.
3. **Display.** The private GitHub callback enters `preview_conformance → _authorized_read → _read_under_access → _project → _rows`. The finding ID hashes the preview version and rule descriptor. `_private_display_pair` shares one immutable evidence set across English and Mexican Spanish. `render` buffers both until the final recipient, expiry, revocation and grant checks. No report or score is written.

| Existing evidence | Disposition for the proposed study |
| --- | --- |
| `nico.scan-service-cli-boundary.v1` | Lines 165–166 forbid two CLI import spellings. Lines 167–169 require named members. All four are excluded development rules. Keep the stricter authored syntax and the existing unknown for dynamic sites on required imports. |
| `nico.declared-python-import-base.v1` | The separate positive-only reader needs a trusted declaration digest and original bytes. It can corroborate a prohibition. Absence remains unknown. Its primary-only receipt rebuild cannot establish supplemented captures. It does not supply the screen or a scorer. |
| `nico.report-bootstrap-source.v1` | Seven installer and child-marker checks concern text and call syntax. Four compatibility checks concern reviewed bytes. Neither establishes a dependency grade, execution or runtime isolation. |

**Defer** transitive reachability, member identity from v2 alone, namespace and ambiguous multi-root resolution, ownership and runtime claims. Cycles remain diagnostic. No JS/TS, C/C++ or cross-language grading. Keep the single-file exclusion at the evidence boundary. The current private NICO host requires its own exact multi-file tree.

## Independent study design

**NICO requirements** · `scripts/ordinary_architecture_study.py` and `nico/ordinary_architecture_custody_v1.py`

### Seven study principals and two operational principals

| Code-enforced roles | Responsibility and separation |
| --- | --- |
| `author` | Authenticate the complete rubric before predictions. The earlier scope ruling is a proposed planning step. |
| `calibration_first`, `calibration_second` | Independently label the calibration cohort only. |
| `holdout_first`, `holdout_second` | Independently label the holdout cohort only. No calibration labels or predictions. |
| `adjudicator` | Resolve both cohorts before prediction. Receive predictions only after claims. Sign calibration, results, support and check evidence. |
| `approver` | Independently review the exact study and accept or withhold the final decision. |
| Operational owner (custodian) and reviewer | Authenticate the plan and roster. Authorize each purpose, head, scope and deadline together. Neither fills a study role. |

Require nine distinct stable GitHub principals, separate verification keys and a distinct standing issuer key. The seven must be disjoint from declared producers. Independently verify people, conflicts, key custody and the complete producer list. Exclude implementers and automated outputs from independent judgments. Verify the author's expertise in static dependency analysis and conformance before sharing private evidence.

### Sampling and sequence

- **Eligible families.** Independently governed repositories with authorized immutable source, explicit packages, authenticated direct policies and independently reconstructible inventories. Include both polarities, sparse and absent edges, ambiguity and inapplicability. Preserve absent projections and unsupported cases with reasons.
- **Split before reveal.** The custodian commits calibration, holdout and excluded inventories plus the signed split audit. Keep ancestry, forks, renames, copies and near variants together. Exclude NICO, its variants, previously inspected development material and uncertain families. Both study cohorts must be populated and family-disjoint. Audit ancestry beyond the automated repository, revision and content comparisons.
- **Blind decisions.** Give each labeler only authorized independent source, policy and opaque cohort worksheets. Withhold projections, predictions and the other label. Commit distinct label hashes. Before either prediction, the adjudicator records both labels, disagreement, evidence, rationale and times. Resolve from the original sources or retain reasoned uncertainty. Verify the labels behind the hashes.
- **Untouched evaluation.** Consume a signed calibration claim and obtain a fresh grant on the new head. Seal calibration before the single holdout claim and evaluation. Keep holdout predictions and outcomes away from development and tuning. A completed failure ends the study. A revised policy needs fresh independent evaluation.

## What must be frozen

**Independent author decisions** · No numerical values or acceptance artifacts supplied

### Implementation contract after scope acceptance

Pin a separate reviewed synchronous top-level function in a versioned `nico.*` module. It accepts one required dictionary, returns an integer from 0 to 100 or abstains with `None`, and has no defaults, closures or variadic parameters. Match its source to the loaded function. Require module `VERSION` and `CRITERIA` matching the frozen `criteria.static_measurement`, including `measurement = VERSION`, `control = architecture_debt` and nonempty `blind_criteria` using `snapshot` or `module` units.

The worksheet generates a snapshot row per criterion and a path row per module criterion. Plan a complete policy inventory at snapshot level and an outgoing obligation list per source, including zero sites. Preserve rule IDs within the reference evidence. Do not assume a native worksheet row per dependency.

### Proposed comparisons for author review

Before sampling, freeze event definitions, denominators, family and stratum units, comparison direction, error limits, precision, rounding, weighting, aggregation, disqualifiers and handling of missing evidence. Preserve every numerator and denominator. For each error rate, propose an upper confidence bound compared with a maximum using `<=`. The author must fix the confidence level, family-aware method and sparse-stratum handling in advance.

| Proposed check | Numerator and reference population |
| --- | --- |
| Missed or false violations | Missed confirmed breaches over reference breaches. False breach calls over confirmed compliant obligations. Report calls on unknown or excluded rows separately. |
| Unsupported conformance | Conformance calls lacking affirmative support over all conformance calls. |
| Mistaken exclusion | Inapplicable calls on applicable rules over applicable rules. Also check the reverse on verified exclusions. |
| Missed edges | Missing exact source, line, base, target or multiplicity matches over reference import observations. |
| Abstention behavior | Grades on mandatory-abstention cases over those cases. Separately count avoidable abstentions over eligible cases. |
| Reviewer disagreement | Initially differing labels over opportunities independently labeled twice. Preserve unresolved and missing labels. |

**Code constraint.** In `criteria.review_protocol`, require positive integer `minimum_independent_families_per_split` (one count or separate counts), positive integer counts in `required_strata_and_minima` and `minimum_support_by_check` covering precisely the check IDs. Both cohorts must meet stratum and check minima. The independent author must justify each bound. Zero denominators or inadequate support cannot pass. Verify family-level uncertainty. Imports from one repository are correlated.

## Signed acceptance and release

**Later only** · Exact file contracts in `nico/ordinary_architecture_approval.py` · No installation

Use canonical UTF-8 JSON with sorted keys, compact separators, ASCII escapes, finite values and no trailing newline. Hash exact bytes with SHA-256. Use timezone-aware timestamps. The existing forms are placeholders. The provisional cycle evaluator is ineligible.

**Shared bindings.** All four use the same `candidate_pins` scope for `BoneManTGRM/NICO`, static evidence, control, observation v1, receipt v4, input v2 and observer, projector and complete source dependency hashes. NICO is the release target and stays outside study cohorts. B–D each include `rubric_version`, `rubric_sha256`, `evaluator`, `evaluator_sha256` and `scope`.

| Canonical document | Required contents and signing authority |
| --- | --- |
| **A · rubric.json** | Author signs final `version` (major.minor.patch, optional v prefix, excluding 0.1.0), `status` approved, `author`, `scope`, `criteria` and `holdout_criteria`. Each check has exactly `metric`, `operator` (`<=`, `>=`, `==`) and decimal-string `threshold`. |
| **B · calibration.json** | Adjudicator signs version `nico.architecture-calibration.v2`, accepted status, `adjudicator`, `frozen_at`, true `independently_adjudicated`, `holdout_frozen` and `holdout_disjoint`. Four distinct hashes bind `calibration_set_sha256`, `holdout_sha256`, `split_evidence_sha256` and `adjudication_sha256`. |
| **C · holdout_result.json** | Same adjudicator signs `nico.architecture-holdout-result.v2`, accepted status, `adjudicator`, `independent_calibration_sha256` equal to the SHA-256 of B, `evaluated_at` and all and only frozen `checks`. Each needs true `passed`, qualifying decimal-string `measured` and signed evidence matching `evidence_sha256`. |
| **D · approval.json** | Independent approver signs `nico.architecture-approval.v2`, approved status, `approved_by`, `valid_from`, `valid_until`, `independent_calibration_sha256` equal to the SHA-256 of B and `holdout_result_sha256` equal to the SHA-256 of C. Require freeze before evaluation, evaluation no later than start and current time within the half-open validity window. |

**Detached custody.** Ed25519 signatures bind logical name (filename without extension), digest, principal, role, UTC time, roster, study root, prior head, purpose, scope and grant. Each check has signed evidence named `check_` plus the SHA-256 of the canonical JSON check ID. The adjudicator signs `nico.architecture-support.v1` with A, B and C hashes, four ordered reviewers and each cohort's actual families, strata and per-check support. Reconcile the counts independently.

## Implementation and authority boundaries

**Status** · Private excluded-case implementation · No live proof, installed policy or scoring registration

### Available now

The private reader checks Git inventory for competing package, initializer and module candidates. It reconciles statement lines, absolute bases and alias counts against the protected projection. Ambiguity or incomplete capture can leave a rule unknown. The release owner must independently approve the changed sources and supply any trusted policy.

### After an authenticated scope ruling

A rejection ends this proposal. After acceptance, the release and evidence owners must provide the independent study with a reviewed policy binding, a reproducible per-rule trace and a qualifying native evaluator. The author must freeze the rubric and support requirements. The operational pair must sign the plan for the exact integrated commit, tree, evaluator, rubric, cohort digests, roster and deadline before study work.

### After an accepted study and separate authorization

Verify independent confirmation of the approval digest, `IntakeAuthentication` linking the four document hashes, authenticated principals, support bytes and hash, and preapproval study head. Require the pinned final event, roster and original approval signature in `AcceptanceProof`. Reconcile `reviewed_packet`, `read_candidate` and current `valid_candidate` against the exact evaluator. A failed check or shortfall ends acceptance. Missing proof blocks advancement.

Only a separately authorized release can install trust. Require exact running source and read-only Git stores, protected callback and named live pair, current standing, approval validity and a fresh exact-run grant through the final write. Delivery Capacity additionally needs complete verified same-tree workflow evidence. Historical PDF bytes and downloads remain untouched. Ordinary stays at 5/7 with Architecture and Delivery Capacity unscored.

### Source guide

- **Study and identity.** `scripts/ordinary_architecture_study.py` lines 29–34, 141–151 and 262–456. `scripts/ordinary_architecture_split.py` lines 44–130. `nico/ordinary_architecture_custody_v1.py` lines 99–167, 185–204 and 408–490.
- **Evidence and packet.** `nico/ordinary_architecture_receipt.py` lines 218–275, 355–454 and 678–757. `nico/ordinary_architecture_decision.py` lines 120–147. `nico/ordinary_architecture_approval.py` lines 93–248, 339–450 and 514–608.
- **Private review.** In `scripts/`, see `ordinary_architecture_conformance_v1.py`, `ordinary_architecture_origins.py`, `ordinary_architecture_review.py` and the Conformance display and screen modules.
- **Research guidance.** Software Reflexion Models motivates an explicit model-to-source map. ArchUnit and dependency-cruiser separate directional constraints from cycles. NIST guidance depends on sampling assumptions. None prescribes NICO's roles, evidence format or thresholds.
