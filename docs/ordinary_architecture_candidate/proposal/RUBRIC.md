# Proposed measure of static Python import cycles

**Unsigned · For a scope decision before calibration**

[Decision sheet](README.md) · [Machine-readable rubric](packet/rubric.json) · [Review protocol and pins](REVIEW.md)

## Decision and interpretation

The proposed number answers one question. Of the distinct directed dependencies NICO can match between Python modules, what percentage have no observed return path and no reason to leave that return path indeterminate?

Mutual reachability can make a change harder to isolate. The proportion weights each observed dependency once, regardless of how often it appears. A higher number means a smaller share of these relationships participate in observed cycles. It gives no estimate of the cost of change, severity of a cycle or quality of the design. A small cycle in a critical subsystem can be diluted by many unrelated edges.

**Recommendation.** Consider this only for a control explicitly limited to static Python import-base cycles. Withhold approval if readers would interpret Architecture as an overall assessment of the system. Even perfect agreement with blind labels on this graph would leave that interpretation unsupported. The rubric author must decide whether the intended population, claim and disclosure justify the existing control. A narrower label in this proposal does not change either report.

## Three different populations

| Population | Inclusion and reconciliation |
| --- | --- |
| Receipt inputs | Begin with the immutable full Git inventory. Count all eligible regular source components, package declarations and infrastructure declarations. Require `observed = eligible`, zero missing, a verified v4 receipt and at least one module. Keep unsupported counts and every gap reason. |
| Static import observations | Preserve the source path, statement line, base and observation count. Sum internal, external and unresolved counts by multiplicity to the receipt's import total. Recognized dynamic calls are separate. Keep modules with no sites. |
| Scored relationships | Nodes are all verified Python modules. Edges are verified internal Python import-base matches. The denominator contains each distinct **ordered** source and target with different endpoints once. Keep opposite directions separately. Self matches carry no weight. |

The receipt uses `_group` and `_collect` in `nico/ordinary_architecture_receipt.py` and `_eligible` in `nico/full_source_archive_profile_v1.py`. The scope includes regular `.py`, `.js`, `.jsx`, `.ts` and `.tsx` files, including tests and support files when eligible. It skips minified JS/JSX and paths with a case-insensitive component in `.git`, `.venv`, `venv`, `node_modules`, `.next`, `dist`, `build`, `vendor`, `coverage`, `coverage_html` or `__pycache__`. It includes `package.json`, `Dockerfile`, `Procfile`, `railway.toml`, `fly.toml`, `render.yaml`, `vercel.json` and `railway.json` at eligible depths.

Symlinks, submodules, enumerated unsupported source suffixes and verified excluded Qt XML are accounted for separately. Unrelated files do not enter the receipt denominator. Missing eligible files, failed reads, unverified bytes, parse failures and size limits cannot shrink it. A complete source-coverage percentage cannot replace this check.

## Evidence the reviewer must be able to reproduce

1. Match the protected run, customer, project, repository, assessed commit, tree and snapshot. Match the evidence ledger and application for production scoring. Independently confirm custody of any private export. Reconcile inventory, scope, members, site and observation commitments, including supplementary members and their line locations. A recomputed hash alone establishes no custody.
2. Require the v2 static projection, its original v4 receipt and v1 observation. Verify module language, path and content digest, same-directory marker, package manifests, classifications, dynamic sites and the matched edge table. Both runtime and ownership verification flags must be false.
3. Count each alias in a Python import statement. For `from p import x, y` the recorded base is `p` twice at the statement line. Preserve leading relative dots. A symbol imported from a package does not establish a dependency on a particular submodule.
4. Without declared roots the projector accepts explicit local package matches under the repository root and checks file/package ambiguity. A bare top-level file needs a trusted root declaration. A relative base must resolve within one root through an explicit package chain. The wider inventory collision check applies to absolute names when a trusted scope is present. Unproven relative bases and ambiguous targets stay unresolved.
5. External credit requires a release-owned, separately authenticated origin record for the exact repository, commit, tree, members and full inventory. Match source, line, absolute base and count, origin and clearance commitments. Require complete static search roots and no local shadow, namespace conflict or unmodeled override. Preserve unresolved sites for sources under overlapping roots. A detected dynamic load blocks external credit in its source file. Keep unambiguous internal matches in that file. A dependency name, host module list or absence of a file is insufficient. A stale required origin binding invalidates replay.

JS/TS lexical import observations use an empty base and remain unresolved outside the Python graph. Their presence alone cannot veto a Python pair. The marker, classification and infrastructure criteria provide evidence and limitations only. A marker can be the module itself. The infrastructure criterion exposes a verified count and scope digest with individual path hashes only for supplemental declarations.

## Exact decision rule

For a distinct pair `s → t`, a return path is a directed path of verified internal matches from `t` back to `s`. Remove self edges from the traversal. Mark any Python module with an unresolved import, a recorded dynamic load or a self match as uncertain. Propagate uncertainty backwards to every module from which one of those modules can be reached.

| Order | Evidence | Recorded result | Effect |
| --- | --- | --- | --- |
| 1 | Source equals target | `self_base_ambiguous` | Exclude from denominator. Seed uncertainty. |
| 2 | Different endpoints in the same strongly connected component | `observed_cycle` | Denominator only, even if uncertainty also exists. |
| 3 | Different components and target is uncertain, directly or transitively | `indeterminate_return_path` | Keep in denominator and withhold the entire scalar. |
| 4 | Different components and no such uncertainty from target | `no_observed_return_path` | Count in numerator and denominator. |

An edge between two different cyclic components can qualify under rule 4. Uncertainty confined to the source or a disconnected module does not by itself disqualify that pair. Never count an unknown import as an acyclic edge.

**Abstain** on invalid, incomplete, inconsistent or unsupported input, no Python modules, no supported non-self pairs, or even one indeterminate pair. Keep the witnesses and the reason. Missing authorization, witness or active approval also blocks production scoring independently of the graph. Unsupported files alone do not invalidate otherwise complete eligible evidence.

When defined, compute `round(Fraction(100 * no_observed_return_path, non_self_pairs))` once, nearest integer with ties to even. A defined zero is different from an abstention. There is no passing score cutoff.

## Where reviewers should challenge the result

| Risk | Independent check |
| --- | --- |
| A syntactic cycle is mistaken for runtime coupling | Record type-only, conditional, optional and function-local imports. They remain static observations even when never executed. |
| A missing target hides a return path | Enumerate all source sites independently, including package re-exports and relative bases. Distinguish an omission under the contract from a symbol outside it. |
| A false external removes uncertainty | Check the exact artifact member, root precedence and every competing local candidate. Preserve ambiguous sites. |
| An indirect loader is missed or a shadowed loader is flagged | Compare source locations and aliases. The observer recognizes certain loader names and aliases, and cannot prove the absence of computed loading. |
| The score overstates architectural breadth | Record unsupported languages, tests, isolated nodes, abstentions and unobserved code separately. The graph cannot establish runtime architecture, ownership, complete data flow, service boundaries, permissions or delivery performance. |

**Development example, excluded from calibration and holdout.** On Atlas tree `00836e697a3a1064f566b37b523f30c6c7adcfa0`, `tests/test_final_report_worker_bootstrap_and_diagnostics_v2.py:8` imports the worker module. At `nico/comprehensive_final_report_process_worker_v1.py:112` the worker calls `importlib.import_module(module_name)`. If the protected graph matches this edge and has no observed return, the dynamic site makes the edge indeterminate. Static origin records cannot resolve this call. This example supplies no label or assessment result.

## Scan service dependency rule

**Development only, excluded from calibration and holdout.** A one-way dependency can violate an explicit restriction without forming a cycle. Measure `nico.ordinary-architecture-boundary.v1` checks just the scan service imports specified by rule `nico.scan-service-cli-boundary.v1`. The authority is the existing test in `tests/test_local_governance_service.py:161–172`, file SHA-256 `c05d17684f9f420a78dae95047c232395348dbf5dd7a29406eb74fd8efabca4e`. The rule concerns only `nico/local_scan_service.py`. It excludes the constructor count and both assertions about the governance source at lines 170–172. There are no exceptions.

| Test lines | Direction from the scan service | Required syntax or restriction |
| --- | --- | --- |
| 165–166 | → `nico/cli.py` | Forbid the exact absolute base `nico.cli` in either an `Import` or an `ImportFrom`. The two strings test one prohibition. |
| 167 | → `nico/local_governance_service.py` | Require `from nico.local_governance_service import decide_action`. |
| 168 | → `nico/local_store.py` | Require `from nico.local_store import LocalStore`. |
| 169 | → `nico/local_runtime_config.py` | Require `from nico.local_runtime_config import DB_PATH`. |

Freeze all four opportunities before prediction, even when a site appears absent. Recheck the protected v2 projection and v4 receipt against the exact Git snapshot, including identity, source, targets and pinned rule bytes. A projection alone cannot authenticate this rule. Compare two independent readings for each row. Parse the original source statically for the exact absolute base and, for a required `ImportFrom`, the named symbol. Separately apply the test’s literal substring checks. Do not execute the source or test.

Record **pass** only when both readings establish the restriction and **violation** only when both establish its breach. Verified absence satisfies the prohibition and breaches a requirement. Missing evidence cannot establish absence. Record **unresolved** for missing proof, relevant ambiguous alternatives, dynamic uncertainty or disagreement, including comments or prefix matches that change the literal result. Other source modules and languages are outside scope.

Keep every row, its witnesses and any uncertainty reason in the private development review. No score, weight or threshold applies. The four rows cannot establish runtime behavior, compliance elsewhere or overall design quality. They change neither the cycle calculation nor its abstentions. If the independent author rejects the cycle scope, stop the approval process. This rule supplies no substitute grade.
