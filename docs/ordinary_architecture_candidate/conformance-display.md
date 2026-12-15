# Automated internal review • Unscored

The Mexican Spanish heading is **Revisión interna automatizada • Sin puntuación**.

**Private, disabled by default.** The screen is the existing **Private NICO
review** browser return at `/internal/ordinary-review/github-callback`.
Only the initialized custodian can arm a one-use Conformance return. The
operator-facing `ComprehensiveFinalReviewWorkspace` at
`/operations/final-review` lacks the two named session handles, exact grant
and signed challenge. It receives no preview data or new endpoint.

## Call path

1. Specialist startup in `nico/api/specialist_ship_ready_bootstrap.py` calls
   `install_private_review` only when the private flag is enabled. After
   admission it installs `CallbackBoundary` and retains `PrivateBrowser` on
   the application. Follow [reviewer binding](reviewer-binding.md) for both
   logins, the freeze and the separately signed reveal. An origin export
   or a study delivery cannot open this screen.
2. Under `host.reviewing`, `browser.arm_conformance` binds the approved
   challenge, signature-file identity, exact worksheet location and reviewer
   handle. Only the existing private callback can complete the fresh,
   browser-bound GitHub exchange. `PrivateBrowser._finish` selects
   `_conformance` from the pending operation. No query chooses an operation,
   run, recipient, source, language or grant.
3. `preview_conformance` calls `_authorized_read`. It checks the operation,
   recipient, reviewer and owner, expiry, active signatures, exact grant and
   running source. `ordinary_continuity_review_v1._read_under_access` joins
   the original reservation, review history and exact unissued record.
   `_project` reproduces the frozen inventory and worksheet commitments,
   original v4 receipt and v2 projection, exact Git members, import sites,
   classifications, draft and scoring ledgers. Custody failure denies the
   entire read. Missing rule evidence within a verified case stays visible.
4. `ordinary_conformance_display_v1._private_display_pair` checks the fixed
   population, reasons, states, locations and prerequisite hashes. Both
   locale entries reference one immutable projection. `ordinary_conformance_screen_v1.render`
   checks object identity and uses the same ordered findings and evidence
   for both sections. It selects no new findings. Up to three actions are
   chosen once, violations before unknowns in frozen order. Open either
   language and expand **ID and evidence** or **ID y evidencia** to compare.
5. HTML remains buffered until the exact reservation and draft locks,
   browser deadline, original signature stamp, named pair, fresh recipient
   and exact grant pass final checks. The worksheet digest commits once
   under the PostgreSQL revocation lock. The callback returns a no-store
   HTML document with no scripts, external resources or reusable retrieval
   link. The sole style block is hash-bound. Nothing is queued. A committed
   worksheet cannot establish that a human saw the page. Revocation cannot
   recall an already disclosed document.

## Blind worksheet and automated decisions

`freeze_case` checks the retained v4 receipt against the snapshot and rejects
incomplete coverage before asking for decisions. The existing `inventory.json`
commits to the excluded case, both rule populations, evaluator bytes,
v4 input identity, v2 projection version and reviewed tree. The original
`boundary.blind.json` contains the continuity prompts, eleven fixed checks
and a row for every declared obligation, including exclusions, with an opaque
case ID and blank decision slots. Never reuse a
sheet from an earlier tree. Custody requires a unique commitment for every row.

After the separate reveal authorization, each prediction retains its stable
finding ID and the exact frozen `opportunity_id`. Both language sections
read the same immutable `nico.ordinary-architecture-conformance.decisions.v2`
record. Its digest covers the canonical JSON before adding the digest field
(sorted keys, compact separators, ASCII escapes, UTF-8). It binds the frozen
inventory, evaluated v2 input, policy and Git witnesses, state, reason, lines
and priority selection. The separate case commitment covers the completed
worksheet. Changing a blind answer cannot change the prediction digest.

Only the authorized page displays the result. The record stays in memory.
The existing database write commits the worksheet digest alone. The independent
study rejects internal predictions as references and requires authenticated
participants outside the producer roster. A commitment alone cannot prove
the independence or accuracy of a label.

## Direct Python policy

The private profile is `explicit-python-packages.v1`. Its sole static import
root is the repository root. An authenticated origin scope, when present,
must agree. The policy asserts the root for interpreting internal imports.
It cannot clear an external origin or establish runtime loading.

The release owner must independently confirm the project's policy authority,
key custody, conflicts and authorized document digest. The release supplies
an optional immutable `Release.direct_policy` of type `SignedPolicy` from
`nico/ordinary_direct_policy_v1.py`. Keep it outside the measured tree.
It contains the pinned GitHub principal, 32-byte public key, expected
SHA-256, original document bytes and a detached 64-byte Ed25519 signature.
Sign the ASCII version, one NUL byte and the exact document bytes in that order.
The signer and key must differ from both operators and the standing issuer.
That check alone cannot establish human independence. There is no file,
environment, browser or case override.

Use at most 64 KiB of canonical UTF-8 JSON Lines. Each object has sorted
keys, ASCII escapes, compact separators and unique keys. Use LF between
records with no final newline. The policy digest and physical line identify
each authored rule. All fields below are mandatory.

| Record | Fields and constraints |
| --- | --- |
| Header, line 1 | `version` = `nico.ordinary-architecture-conformance.direct-policy.v1`, `profile` as above, `authority`, `policy_id`, `policy_version`, exact `repository`, `commit_sha`, `tree_sha`, time-zone-aware ISO `valid_from` and `valid_until`, `complete` true, `rule_count` from 0 to 48, and `components`. Validity must cover the whole review window. |
| Component map | Each component ID maps to a sorted nonempty list of distinct repository-relative ASCII Python paths of at most 192 characters. Each path belongs to exactly one component. No case-fold duplicates. All module segments must be Python identifiers. |
| One rule per subsequent line | `rule` in strictly ascending ID order, `source_component`, `source`, `target_component`, `target`, exact absolute `base`, `direction` = `source_to_target`, `obligation` = `require` or `forbid`, `applicability`, `exceptions`. Each ordered pair of different files occurs once. The base must identify the declared target under this profile. |
| Applicability | `applies` requires an empty exceptions list. `excluded` requires exactly one code. `explicit_scope_exclusion` requires a verified source. `single_file_no_layer_rule` additionally requires a verified lone source with no unsupported entries, unresolved imports or dynamic calls. |

Use IDs matching `[A-Za-z0-9][A-Za-z0-9._-]{0,63}` for the policy, version,
components and rules. The authority uses its canonical `github:<numeric ID>`.
An omitted declaration binds `missing_declaration` and leaves the eleven
existing checks available behind their usual gates. A signed empty population
or a fully excluded population supplies no conformance credit. Invalid,
expired or substituted policy bytes deny access. No policy is installed here.

### Reproduce a direct observation inside authorized custody

1. Verify the detached declaration independently. Compare its exact bytes,
   membership, policy line and ordered rule count with the blind sheet.
   `_proposal` commits the signed identity and population before any case
   read. `_study` freezes every `direct_rule` with the case, receipt,
   evaluator, deployment and inventory. Its opportunity ID is SHA-256 of
   canonical `[scope, item]` before adding the ID and blank decision field.
   No import search or prediction determines inclusion.
2. Independently inspect each declared source at that commit. Keep both
   positive and negative evidence. After a separately authorized reveal,
   verify the same reservation, repository, run, snapshot, ledger, tree,
   receipt and case hash. Reproduce the Git object inventory, endpoint
   hashes, explicit initializer chain, competing names, source bytes and
   all v4 sites against the v2 classifications. Reconcile the sum of alias
   counts per source, statement line and exact base. A shared line or a
   match in `python_import_base_matches` alone cannot resolve an import.
3. Compare the exact statement kind, one-based line and UTF-8 byte column,
   original absolute base, classified destination and alias count. For a
   from-import, `members_sha256` binds the ordered original member names.
   A confirmed internal match violates a prohibition or satisfies a
   requirement. Without a match, only a complete search can establish
   the opposite. Preserve all unresolved locations. A relevant relative
   spelling, possible submodule selection or dynamic load prevents an
   absence claim. Dynamic lines include conservative simple loader aliases
   from syntax in addition to the receipt. Arbitrary dispatch, re-exports,
   runtime lookup and transitive behavior are outside the claim.
4. Sources above 128 KiB, more than 256 import observations or dynamic
   locations, bases of 256 or more characters and unsupported syntax or
   encodings cannot prove absence. Missing endpoint evidence or ambiguous
   packages also leave the opportunity unknown. A failed custody or whole
   receipt replay denies the complete read.
5. Compare the per-rule digest over canonical
   `[direct_policy, run_binding_sha256, input_sha256, finding]` as constructed
   in `_direct_findings` before display-only fields and priority selection.
   The run binding hashes the frozen case, including the ledger, snapshot
   and receipt. The input digest covers the protected v2 projection. The
   independent record of references must remain separate from predictions.

For a future approved comparison, join each independently adjudicated
reference to exactly one prediction by frozen opportunity ID and case.
Check both directions for missing, duplicate and unexpected rows. A
**missed violation** is a reference breach without a predicted violation.
A **false pass** is a conformance call on that breach. A missed breach
reported as unknown is a miss without a false pass. Record unsupported
conformance on unknowns and exclusions separately, along with mistaken
exclusions and avoidable abstentions. Investigate differences against the
original sites. Never relabel a case from NICO's own output.

This worksheet belongs to the excluded NICO case. Each direct prediction
carries `independent=false`, `split=excluded` and a version rejected by
`ordinary_architecture_study._reject_predictions`. The official study's
snapshot/module worksheets and scalar prediction contract do not transport
these rows. A later authorized study needs separate bindings and a reviewed
post-claim trace. No labels, holdout results or official scorer are created.

### Reading the dispositions

| Evidence condition | Expected result in both sections |
| --- | --- |
| The scan service directly imports `nico.cli` in breach of the two declarations at `tests/test_local_governance_service.py:165–166`. Policy text, syntax, source line and protected target agree. | `verified_violation` with `confirmed_import`, even without a return edge |
| A dynamic import in the scan service leaves that prohibition unresolved and there is no verified prohibited witness. | `unknown` with `dynamic_import_uncertainty` and the recorded dynamic sites |
| The entire verified inventory consists of one unrelated Python tool with no applicable layer rule, unknown loading, unsupported entries or other files. | `not_applicable` with `single_file_no_layer_rule` at the evidence boundary. The current NICO host still requires its exact multi-file tree and compatibility witnesses. |

These are conditional readings. They make no claim about a live run.

## Minimal case and fixed conditions

Read the pinned declaration in `tests/test_local_governance_service.py:167`.
It requires the direct import of `decide_action` from
`nico.local_governance_service`. In the starting tree the text occurs at
`nico/local_scan_service.py:8`. This is a static locator only. On a later
authorized case retain all eleven rows. For this one, require the matching
policy digest, Git member hashes and the v4 import site classified by the
protected projection as internal to `nico/local_governance_service.py`.
Check the same statement, member, lines and rule against the Git bytes.
The stable row ID hashes the preview version and full declared descriptor.
The case digest binds the run, ledger, revision, receipt and blind commitments
without displaying raw identifiers. Both languages must show identical IDs,
machine states, source and policy locations, hashes and unresolved sites.

The stable ID for this existing member rule is
`e7d9b6c4d6e72e2e77aaea3d3b5e44becf4ab3143911b4057e28b151abcc047a`.
If its exact-run evidence agrees without uncertainty, both sections show
`verified_conformance` and `confirmed_import`, labeled **Verified conformance**
and **Cumplimiento verificado**. This fixed rule requires the member as well
as the base. It cannot stand in for the missing independent declaration.

Keep the same owner, reviewer, exact run, evidence, score policy and release
gates throughout. No aggregate, independent validation, score changes,
report approval, sealed PDF write or historical download change follows
from this read. See [live acceptance](live-acceptance.md) for separate proof.

### Prepare the policy signature in the private operator context

`scripts.ordinary_direct_policy_signer_v1` is an explicit operator operation,
not an ingress, report, assessment or scoring action. It is not called by
startup, a reviewer request or a case. No keys are generated, read from disk
or environment, returned, or installed. Keep the original document unchanged
once its digest has been reviewed.

1. The approved release operator authenticates the named policy authority,
   their separate Ed25519 public key, the exact repository/commit/tree, the
   canonical document SHA-256, the signing deadline and the intended review
   deadline. Construct `ExactPolicyApproval` only from that detached decision
   in the trusted operator context. It is not an authentication token; never
   construct it from a case, uploaded approval claim or environment variable.
   Use the exact target release, not an earlier enrollment or study release.
2. `preflight(document, approval=..., release=...)` validates the exact bytes
   without asking a signer to act. It returns the number of declared rules;
   zero is an empty declaration, not a pass. Confirm the expected count and
   SHA-256 against the approved scope before requesting the signature.
3. Only after explicit authorization to sign, use
   `issue(document, approval=..., release=..., sign=...)` with the existing
   restricted callback for the distinct policy key. The signing backend must
   enforce the approved key and purpose. Do not pass the standing signer or a
   general signing service. The callback receives the version-prefixed
   canonical document, never a credential. Issuance verifies the detached
   result against the pinned key using the normal policy consumer.
4. Return the detached envelope to the release operator for independent
   review. Installing it as `Release.direct_policy` is a separate release
   action. Recompute exact display source pins on the final candidate, and
   preserve the existing mounted-source, callback privacy, enrollment and
   current-standing checks. The envelope is unscored and cannot satisfy the
   independent Architecture study or authorize a report.

### NICO-owned local-scan policy release preparation

Use `scripts.ordinary_direct_policy_release_v1.prepare_local_scan_document`
in the exact clean candidate context to produce the four NICO local-scan rules.
It reads tracked Git objects, requires the exact authored boundary witness and
checks the regular Python members. Without authority and validity fields the
result cannot be signed. Supplying them produces canonical bytes for the
separate approval decision; it grants no authority.

After an authorized signature and independent display approval, the existing
private operator module's `prepare_local_scan_policy_release` verifies the
detached signature, checks the four exact scoped obligations, and matches the
approved display hashes against the running verifier's verified read-only
source. It returns a separate release object without replacing active
configuration. Use it only in the approved release procedure; existing issuer,
ingress, live reviewer standing and evidence checks remain mandatory.

When a signed direct policy is configured on the private reviewer, the
operator preflight revalidates the declaration, key separation, remaining
lifetime, read-only mounted source, and detached display source approval
before enabling the private callback. A mismatch produces
`private_review_direct_policy_or_source_unverified` and leaves the callback
unmounted. An installation without a direct policy keeps its prior behavior;
the existing case-specific grant and revocation checks still run separately.
