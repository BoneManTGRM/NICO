# Private review of the proposed Ordinary Architecture evaluator

Start with the [independent scope decision](proposal/README.md) and [unsigned four-document packet](proposal/packet/). The original blank forms in this directory are the review tool's inputs. The `prepare` command also writes a separate [evidence rubric](#private-evidence-inventory) for excluded development cases. Use a separate output directory and compare the generated values before adopting the proposed review design.

**Unapproved candidate.** The entry point is `nico.ordinary_architecture_evaluator_v1.evaluate(evidence)`. It returns an integer from 0 through 100 or `None`. The companion `review(evidence)` exposes the same calculation with a private trace. No evaluator is registered. The four JSON files here are incomplete forms. They contain no labels, measurements, independent attestations, approval or release pins.

## What the candidate measures

The proposed construct is exposure to cycles among **observed static Python import bases**. An independent rubric author must decide whether this construct and its population can support an Architecture grade. A higher value means a larger share of observed pairs outside multi-module cycles. There is no passing cutoff.

| Criterion | Evidence and interpretation |
| --- | --- |
| `module_markers` | List every observed module, digest, language and same-directory marker digest when present. Python uses `__init__.py` and JS/TS uses `package.json`. A marker can be the module itself. Absence is recorded without penalty. |
| `python_import_classification` | Independently enumerate bases, line numbers and multiplicities from each source. Check internal targets, external origin and shadow evidence, unresolved cases and missing detections. Preserve sources with no sites. This criterion carries no score. |
| `python_import_base_cycles` | Count each distinct directed inter-module Python pair once. Preserve line numbers and observation multiplicities. A pair in a multi-module strongly connected component has an observed return path. The component members and site table are the witnesses. |
| `declared_infrastructure` | Record the receipt's verified count and scope digest, with path and hash where the supplement provides them. Primary declarations are available only in aggregate. Zero means none observed within scope. No grade points depend on these counts. |

Only the pair criterion contributes to the provisional scalar. Divide the number of pairs with no observed return path by **all** observed non-self pairs. Multiply by 100 and round exactly to the nearest integer with ties to even. Keep repeated sites and self bases in the trace. Self bases cannot establish a multi-module cycle. A known cycle stays observed even if other imports are unresolved. Otherwise, if the target can reach an unresolved or self base, the return path is indeterminate. Trace the uncertain module and withhold the entire scalar. Also abstain for missing or inconsistent evidence, no Python or no supported pairs.

A `from` import supplies its base, never a conclusion about the imported symbol. Only verified external sites can be removed from the unknowns. Recognized dynamic loading sites remain separate sources of uncertainty and never add to the static totals. Computed dispatch can escape observation. JS/TS resolution and unsupported files are outside the graph. These observations establish no runtime topology, deployed behavior, ownership, effective permissions or delivery speed.

## Protected origin input for Atlas

No authenticated origin record is installed. The release owner must independently authenticate a canonical `nico.architecture-static-origins.v1` document and its SHA-256 before supplying the pair `(digest, bytes)` in `ordinary_architecture_approval._TRUSTED_ORIGINS` under the exact `(repository, commit_sha, tree_sha)` key. Retain records for replay. Use the [intake encoding](../ordinary_architecture_approval_intake.md) for every hash. Never source this authority from the assessed project. This input confers no grading approval.

| Exact fields | Required evidence |
| --- | --- |
| `version`, `repository`, `commit_sha`, `tree_sha` | Version above and exact protected snapshot identifiers |
| `members_sha256` | Digest of the verified module and package-manifest path-to-content-hash map |
| `inventory_sha256` | Digest of the complete Git list of `[path, mode, object_id]` sorted by path, excluding tree objects only. Include skipped paths, links and submodules. |
| `roots`, `roots_evidence_sha256` | Nonempty list of distinct declared project import roots relative to the tree, with `.` for its root. Independently attest to completeness and the exact static search scope. Keep uncertain layouts out. |
| `external_sites` | List of exact `[source_path, line, absolute_base, observations, origin_sha256, clearance_sha256]` rows. The two distinct evidence records must establish module origin in the pinned dependency or interpreter artifact and exclude local overrides, alternate roots, namespace collisions and import-hook uncertainty for that site. Omit any site without both proofs. |

The v4 receipt binds the full inventory, site digest, origin pin, local conflicts and dynamic locations to one run and snapshot. The projector checks the complete tree before crediting external sites. Without a verified declaration it preserves explicit tree-local package matches only. A package requirement, a host module list or a lone missing path cannot establish origin. A relative import must stay within an explicit package chain.

**Acceptance condition for Atlas.** On the exact target tree, independently reconcile every site against the protected import population. Require zero external classifications missing either matching proof or having a local shadow, and `verified_internal + verified_external + unresolved == interactions.import` by observation count. At the replay base, `nico/snapshot_execution_inputs.py` line 9 imports `hashlib`. That site must remain unresolved until both proofs qualify. This single-site check does not establish a grade.

## Prepare the exact identity

Use a clean local checkout and a fresh process with NICO's dependencies. Atlas supplies the independently verified **final integrated Git tree** as `TREE`. Do not derive it from the isolated patch branch. Keep `ROOT` in a private directory outside the checkout. Each output directory must be new. Commands below describe the authorized independent procedure. They do not start an assessment or retrieve a repository.

```sh
review_architecture() {
    python -m scripts.ordinary_architecture_review --integrated-tree "$TREE" "$@"
}
review_architecture prepare --out "$ROOT/packet"
```

The helper checks HEAD, tracked changes and the relevant Git blobs. It rejects the known fallback product tree including the evaluator-only change. Atlas must still authenticate the integrated revision. It calls `candidate_pins(evaluate)` for the native name, evaluator module hash and observer/projector scope. It fills the proposed `rubric.json` field `criteria.static_measurement` and the matching pins in all four forms. If the measurement or scope changes, stop and obtain a new independent review for that revision.

## Private evidence inventory

With separate authority for the exact protected export and local Git objects, follow the [excluded NICO worksheet](proposal/REVIEW.md#separate-nico-development-worksheet). Use `--rule nico.ordinary-architecture-evidence.v1` and supply `--repo "$NICO_REPO" --packet "$ROOT/packet" --rubric-sha256 "$EVIDENCE_RUBRIC"` on **both** boundary commands. The custodian independently confirms the digest of canonical `evidence-rubric.json` from the approved review tree. This rule uses only `excluded.json`. Keep every input and result under private custody outside both checkouts within the original access and retention window. Use regular files without links, with owner-only access on each input file or its enclosing directory.

Freeze six whole-case questions before revealing observations. After verifying the frozen inventory and every blind commitment, the reader rejoins the v2 projection and v4 receipt to the local commit, tree, full inventory, eligible member bytes, import sites and static Python targets. In `boundary.json`, match each opportunity ID to the decided worksheet. Match the input, receipt and observation digests and run identity to the protected export separately. Offline checks cannot authenticate the original ledger, owner or reviewers.

| Evidence | Interpretation within the verified population |
| --- | --- |
| Module inventory | Python, JS/TS or mixed eligible modules. Unsupported entries remain counted separately. |
| Python bases and static targets | Zero observed sites is a measured count. Unresolved or dynamic sites leave target resolution missing. |
| JS/TS sites and resolution | Count lexical import and export locations only. Dynamic loading, `require` calls and target resolution remain outside this observation. |
| Deployment declarations | Count recognized declarations. Their presence cannot establish deployment behavior. |

An empty verified subject population is inapplicable. Git-confirmed exclusions from the declared module list are counted separately. A null export or an unexplained gap against that list leaves all six answers missing. Inconsistent projections or Git replay stop the reveal. None of these states awards points. The two authored NICO boundary rules require their own worksheets.

**Architecture remains blank.** The independent rubric author must return a canonical scoring `rubric.json` scoped to NICO with a separate native evaluator, sampling minima and predeclared bounds. The adjudicator must provide disjoint blind calibration and untouched holdout records (`calibration.json` and `holdout_result.json`). A distinct authorized approver must supply `approval.json` and its independently authenticated digest. Atlas must verify the frozen manifests, custody, timing and support for every check and require successful `read_candidate` and `valid_candidate` for that evaluator. The cycle study below is development work and cannot satisfy that release gate.

## Freeze before prediction

First obtain the independent author's canonical, approved `rubric.json` in `$ROOT/packet` and its separately authenticated SHA-256 as `RUBRIC`. This fixes the scope, eligibility, criteria and bounds before either cohort is evaluated. Blank forms cannot start a freeze. A rejected scope ends the study.

The independent custodian prepares three private UTF-8 JSON arrays in `$ROOT/cases` named `calibration.json`, `holdout.json` and `excluded.json`. Use one object per whole snapshot with exactly these fields.

| Field | Required input |
| --- | --- |
| `case_id` | Unique opaque identifier, independent of the prediction |
| `family_id` | Custodian-assigned shared ID for all forks, close variants, revisions, copied cases and derivatives |
| `module_paths` | Independent inventory of all source paths in the declared review population, including isolated modules, negatives, unsupported cases and potential omissions. Include every projected module. Use an empty array if no module is available. |
| `evidence` | Already authorized private export of `ordinary_architecture_receipt.evaluation_input(receipt, repo, context)` from the witnessed snapshot. Use JSON null when no projection is available. Never substitute raw files or a constructed graph. |

The export uses `nico.architecture-evaluator-input.v2` and `nico.ordinary-architecture-receipt.v4`. Verify origin and identity independently before accepting any export. The observer and protected rejoin establish primary sites. Offline consistency checks cannot authenticate the source. Keep the case files, receipts, paths, worksheets and traces under private custody, separate from report payloads and assessed repositories.

Include development and previously inspected cases in the excluded cohort. The tool rejects split conflicts by family, repository, commit, tree, identical source across renames, matching layout with shared content, and single-body variants sharing at least two distinct nonempty bodies. NICO is excluded. These checks can conservatively group unrelated cases and miss other derivatives. With a null projection only the family declaration remains. Resolve uncertainty by keeping related cases together or excluding the family before freezing. Both review cohorts must contain cases.

```sh
review_architecture freeze --cases "$ROOT/cases" --out "$ROOT/frozen" \
    --packet "$ROOT/packet" --rubric-sha256 "$RUBRIC"
```

Record the printed SHA-256 of `inventory.json` as `INVENTORY` in independent time-stamped custody before any reveal. Inventory v3 binds the integrated tree, candidate pins, rubric digest and all three manifests. Each opportunity ID commits to the tree, rubric, split, complete case and review item. Keep the projection and manifest files away from blind labelers. Give each labeler only the applicable `*.blind.json` worksheet and independently sourced review material. The holdout custodian controls access separately.

Each case has four whole-snapshot rows with a null path. Each declared module has three additional rows for its marker, import classifications and **all** outgoing relationships. Independently enumerate expected targets, sites and omissions, including empty sets and unknowns. Review the aggregate declarations against the independent inventory. Even a case without a usable projection retains all its opportunities. Preserve disagreements and abstentions in the review population.

## Reveal one cohort at a time

Before opening that cohort's predictions, independently adjudicate every worksheet row. On a copy, fill only `decision_sha256` with the digest of the private record binding that opportunity ID to its decision and evidence. Record the exact completed worksheet's SHA-256 separately. Empty, duplicate or altered rows block reveal. Digests bind bytes. Independent custody must establish who labeled them, when and with what evidence.

```sh
review_architecture reveal --split calibration --cases "$ROOT/cases" \
    --packet "$ROOT/packet" \
    --inventory "$ROOT/frozen" --inventory-sha256 "$INVENTORY" \
    --decisions "$ROOT/calibration.decisions.json" --decisions-sha256 "$CAL_DECISIONS" \
    --out "$ROOT/calibration-review"
```

Join `predictions.json` by case ID, criterion and path. For outgoing relationships group the pair table by source. Check missing targets even when there is no pair for a source. An `inventory_gap` preserves the raw prediction for error analysis and flags the case for abstention. Count the discrepancy. Never drop a row or award credit for an unobserved path.

Follow the [four-document contract](../ordinary_architecture_approval_intake.md) for all fields, canonical bytes and timestamps. In A the author must preserve `criteria.static_measurement`, define the population, uncertainty and measurement procedure, and predeclare all holdout checks and bounds. For B the independent adjudicator uses the exact calibration and holdout manifest digests from `inventory.json`, plus separate private split-audit and adjudication digests. Bind the inventory commitment and calibration review in those records. Preserve the frozen canonical B bytes and independently confirm their SHA-256 as `CALIBRATION` before any holdout reveal. If the holdout was exposed early, it cannot be frozen retroactively.

```sh
review_architecture reveal --split holdout --cases "$ROOT/cases" \
    --inventory "$ROOT/frozen" --inventory-sha256 "$INVENTORY" \
    --decisions "$ROOT/holdout.decisions.json" --decisions-sha256 "$HOLDOUT_DECISIONS" \
    --packet "$ROOT/packet" --calibration-sha256 "$CALIBRATION" \
    --out "$ROOT/holdout-review"
```

The adjudicator measures every frozen check in C, including the retained misses and abstentions according to A. A distinct authorized approver must verify the evidence and issue D. Obtain `APPROVAL`, the exact SHA-256 of D, via a separate authenticated channel. Never calculate an approval pin from an untrusted packet.

```sh
review_architecture check --inventory "$ROOT/frozen" --inventory-sha256 "$INVENTORY" \
    --packet "$ROOT/packet" --calibration-sha256 "$CALIBRATION" --approval-sha256 "$APPROVAL"
```

This calls `read_candidate` and `valid_candidate`. Passing establishes consistency only. No command authenticates independence, installs a policy, changes access or issues a report. Only an authorized release can supply a trusted evaluator to fresh protected scoring. The existing witness must accept that result before the separate verified CI calculation can contribute to Delivery Capacity. Seven supported scores still require separate same-run, exact-revision proof in both English and Mexican Spanish final PDFs.
