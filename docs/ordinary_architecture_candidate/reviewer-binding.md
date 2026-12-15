# Private NICO enrollment and verification

**Disabled by default.** No real principals, memberships, signing authority,
approved callback, grant, migration execution or enrollment are supplied here.
The private host lives in `scripts/ordinary_reviewer_sessions_v1.py`. None of
its methods may be registered as a public route. Do not install trust, run a
migration or enable the feature without separate authorization.

## Release prerequisites

- The identity owner must independently verify two different people and their
  stable numeric GitHub User IDs. Only the private release may bind
  `_RELEASE` to `Release` with those two `Member` records. Each pins a
  canonical `github:<numeric-id>`, an existing Comprehensive permission
  and a distinct verification key. Neither a requester nor a role token
  establishes this binding. The study roster uses the same ID format.
- The release owner must supply the approved issuer ID, a separate Ed25519
  verification key and the existing custody signer's restricted signing
  operation. Only the existing private standing format is signed. Keys stay
  outside NICO. The host needs the protected `/run/nico/ordinary-review`
  mount and the existing signed-pair custody procedure.
- Use the existing GitHub App exchange, existing verified Comprehensive
  PostgreSQL store and migrated OAuth state table. Require an approved,
  private HTTPS callback at `/internal/ordinary-review/github-callback` on
  the pinned host. Never reuse requester cookies or a requester callback.
  Leave the App and all routing unchanged pending independent approval.

## Private admission and rollback

1. The ingress owner supplies the approved complete HTTPS URL in
   `Release.redirect` and a provider assurance plus effective configuration
   for **every** managed hop, exporter and error path. Review originals in
   provider custody. Pin their SHA-256 values as the ordered `Hop` records
   in `scripts.ordinary_reviewer_ingress_v1._HOPS`. Cover ingress, proxy,
   runtime, application, telemetry and outbound OAuth. Require exclusion
   before collection of raw URLs, headers, bodies and exception details for
   successful, malformed, rejected and failed requests. This includes proxy
   drains, Uvicorn protocol errors, HTTP client traces and cookies. Response
   headers, local redaction and a signed-out 404 cannot establish this.
2. Independently authenticate the exact GitHub client, Railway deployment,
   replica, revision and private participant isolation for the whole ceremony.
   Use one worker and one replica. Bind direct authenticated TLS or the
   actual authenticated proxy peer list, including stripping and rebuilding
   forwarded headers and preventing direct access. ASGI must report HTTPS.
   No trust is inferred from a forwarded header. If any hop lacks evidence,
   leave the feature off until a separately approved private path qualifies.
3. Use the exact canonical manifest in `_verify_body`, including deployment,
   bindings, transport, per-hop controls, observation and expiration times.
   The two authorized people separately sign `_PREFIX + role.encode("ascii")
   + b"\0" + body`. The protected regular file
   `/run/nico/ordinary-review/ingress.v1` contains the two raw signatures
   (owner first) followed by the body. No secret material belongs there.
   Withdraw before a routing, trust, replica or configuration change. Supply
   new authenticated evidence for the changed deployment.
4. Only under separate authorization, use the initialized nonpilot application
   with the existing protected requester handoff and verified PostgreSQL.
   Set `NICO_PRIVATE_ORDINARY_REVIEW_ENABLED=1` for the approved release.
   Run `scripts.ordinary_reviewer_operator_v1.operator_preflight(app)` privately.
   Check the existing `nico_self_serve_oauth_pending` schema with
   `runtime_mount._QUERY_STATE`. If absent, the storage owner must separately
   authorize and apply `nico.self_serve_candidate.oauth_state_store.POSTGRES_SCHEMA`
   once. Never replace or truncate a shared table. Explicitly call
   `scripts.ordinary_reviewer_sessions_v1.prepare_storage(app)` for roles,
   sessions, grants, worksheets, heads, decisions and outputs. For a study
   call `nico.ordinary_architecture_custody_v1.prepare_storage(app)` afterward
   for the roster. Startup performs no review DDL.
5. In private release custody use `host = open_private_review(app)`, then
   `host.enroll()` once for the two approved role records. A withdrawn role
   cannot be reinstated this way. Require only
   `private_review_live_sign_in_required` on preflight. Start the approved
   process with those same pins. The specialist bootstrap installs the exact
   callback boundary after requester mounting. Inspect
   `app.state.ordinary_review_status` privately. No application endpoint can
   configure the host or arm a login. Do not run a second operator process
   to retrieve handles from the first.
6. To roll back, stop admitting browser requests upstream. Call
   `scripts.ordinary_reviewer_operator_v1.withdraw_private_review(app)` on
   the owning host. This stops pending operations, withdraws both roles,
   cancels their sessions and grants, erases inaccessible queued bytes and
   removes only private callback state. Withdraw a study separately via
   `intake.withdraw_participants(app, root=...)`. Verify zero active grants
   or releasable outputs, remove current assertions and ingress approval,
   disable the private flag and return to the prior approved release.
   Keep withdrawal records, spent token hashes through expiry, study heads,
   historical reports and shared OAuth data. Do not reset a consumed claim.

## One private session pair

1. Use `browser = app.state.ordinary_review_browser` and `host = browser.host`
   in the approved process. Arm one person at a time with
   `pending = browser.arm_login(slot=slot, token=token, credential=credential)`.
   Use that person's existing specialist token and matching Comprehensive
   credential only in memory. Open the exact bare callback URL from the
   authorized browser, then follow the direct GitHub link. No NICO redirect
   carries OAuth parameters. The provider return must match the one-use SQL
   state, private browser cookie, operation, PKCE exchange and pinned account.
   A successful return clears the binding with HTTP 204. Failure also clears
   the browser cookie. Use `pending.take()` once in the operator process.
   Keep the opaque owner and reviewer handles separate. A spent operator
   token cannot back another login until expiry. Use `browser.cancel()` to
   cancel a pending exchange, and private logout for an already committed one.
2. Inside a synchronous `with host.reviewing(reviewer_handle)` block, derive
   the proposed purpose and scope from `freeze_scope` with the same case
   fields as `begin_enrollment`. Obtain `host.grant_messages(purpose=...,
   scope=..., expires_at=...)`. The owner and reviewer independently confirm
   the purpose, case, scope and deadline, and sign their separate messages.
   Pass those same coordinates and both detached signatures to
   `host.authorize`. Retain the grant ID for withdrawal. The grant commits
   to both current logins. Repeat with `frozen.reveal_scope(decisions_sha256)`
   and the specific preview or origin purpose before preparing a reveal.
   These signatures are separate from the enrollment signatures below.
3. The signed reader and PostgreSQL must agree. Every lookup checks both
   current provider identities, session records, role bindings, operator
   permissions and the exact grant. The publisher signs a fresh whole-second
   assertion and atomically replaces the private file, with at most 15 seconds
   of freshness. A fresh file alone never permits access. The underlying
   session expires at the earlier provider or operator deadline.
4. Use `host.logout(handle)` for private logout, `host.revoke(grant_id=...)`
   for a grant, or `host.revoke_session(slot, withdraw_role=True)` for role
   withdrawal. Replacing a login withdraws its prior grants. Invoke the
   private logout operation before clearing local state. Requester and
   specialist browser cookie deletion cannot revoke a separate private login.
   On failure deny access and retry the server-side withdrawal. On cancellation
   also revoke the in-memory challenge and remove the active signature pair.
5. The existing requester retention sweep calls `host.prune()` when mounted.
   Otherwise the private custodian must include that call in its existing
   retention cycle. Reads enforce expiry even between sweeps. The host holds
   live provider and specialist tokens in memory only. A restart requires
   fresh sign-ins and new grants. Never restore old handles or signatures.

The protected final transaction locks the same PostgreSQL authority as
logout and role withdrawal. A blind worksheet commit records only its digest
against the exact grant. Admission requires one live proof in which access
succeeds and a separate authorized check where loss of either session or
permission after the first read leaves zero new decisions or disclosures.
Require the same denial on an unavailable authority. No approval follows
from these checks.

## Preflight before opening a case

`private_review_preflight(app)` checks local configuration without a case
or credentials. `case_and_live_standing_required` still requires both live
sessions and a separately authorized case. Stop on
`conformance_display_source_unreviewed` until the release owner independently
reconciles the display source pins. In the private release only, supply
`Release.conformance_sources` as an independently approved tuple of
`(relative_path, sha256)` pairs covering exactly
`ordinary_conformance_display_v1._REQUIRED_SOURCES`. The inherited two-file
pin set in `ordinary_reviewer_sessions_v1._SOURCE_PINS` is stale and cannot
admit this build. Never populate trust from a request or the measured files.
The approved tuple, installed bytes and frozen Git pins must agree. Supply the
tuple outside the checkout because the required set covers the session module
itself. The [optional signed declaration](conformance-display.md#direct-python-policy)
also belongs in the detached release. Its absence is bound before enrollment.
Adding or replacing it requires a new freeze and new grants. Bounded
conformance cannot satisfy an Architecture calibration or scoring gate.

## One case after separate approval

1. Confirm the deployed backend, worker, frontend and renderer build identities
   against the approved release. Use an immutable, clean Git-backed reviewer
   checkout with bytecode writes disabled before import and a separate complete
   local Git object store. Use the read-only source mount described below.
   Set `repo` to the absolute Path `/run/nico/ordinary-review/source/snapshot.git`.
   Keep logs and the absolute, nonsymlink private decision path outside both. The NICO
   assessed commit and tree must equal the approved reviewer revision. With
   independently confirmed pins, the standalone check is
   `python -I -S -B scripts/ordinary_offline_source_preflight.py REVIEWER SNAPSHOT COMMIT TREE`.
   Require both object checks and four reviewed byte matches. This is source
   identity only. A positive default shortfall stops a primary-only run.
   For the optional specialist continuation follow the [exact source
   budget](ATLAS_PREFLIGHT.md#exact-source-budget). A zero shortfall cannot
   establish capture. Do not raise limits or borrow the requester lease.
2. Only after separate exact live authorization, select one fresh pinned
   specialist NICO run with a witnessed accepted reservation. Resume only that
   run if interrupted. Require a terminal, unissued, anonymous GitHub
   `review_required` draft without review history or any grant. Never reuse
   the issued report. In trusted custody call `begin_enrollment` with the
   initialized app, token, credential, opaque case ID, canonical `RunBinding`
   (repository, run, commit, tree, ledger, customer and project), revision,
   protected record integrity, original request commitment, exact
   `review_artifact_identity` report digest as `draft_sha256`, UTC expiry and
   retention deadline. Use independent custody records. No report or request
   supplies authority. The server derives the enrollment commitment. No browser
   redirect observation is inferred.
3. Have both authorized people review and sign their respective exact
   `challenge.signing_messages()` bytes privately. The effective window starts
   when the challenge opens, even if signing takes time. Both phases must
   finish within 30 minutes, session expiry and retention. The owner controls
   atomic publication of the two raw 64-byte signatures in owner then reviewer
   order at `/run/nico/ordinary-review/active.sig`, a private regular file
   readable by the custodian only or root. Signatures use separate role
   prefixes. No key or principal can be supplied in the file.
4. In `scripts/ordinary_architecture_conformance_v1.py`, `freeze_case` checks
   the authenticated session and signatures, exact start, snapshot, revision,
   artifact digest and unissued state. Retain the returned frozen handle and
   two private byte strings. Preserve the inventory and commit one distinct
   blind decision digest per opportunity including unknowns. Keep the freeze
   signatures active until `frozen.prepare_preview(decisions=private_path, token=token, credential=credential)`
   returns the preview challenge. Sign its new messages covering the same
   session, case and deadlines plus both file digests and the preview purpose.
   Replace the signature pair atomically. No observation is released by
   freeze alone.
5. Inside `host.reviewing(reviewer_handle)`, use
   `browser.arm_conformance(preview_challenge, decisions=private_path)`
   once. Only the named reviewer opens the bare private callback and
   follows the GitHub link. The browser reauthenticates that account and
   the host obtains the current operator permission in memory. A successful
   return shows the [private bilingual review](conformance-display.md).
   Do not invoke a second reveal for the other language.
   Require the canonical run and reservation readback, v4 status verified,
   observed equal to eligible and positive, no missing inputs or gaps,
   separate unsupported count, v2 projection, Git member and import replay,
   matching provider and publication ledgers, and pending draft boundary.
   Verify ordered IDs, normalized statuses, reason codes and counts on all
   four scan and seven bootstrap rows in en-US and es-MX. Check four byte
   prerequisites separately. The reader rechecks the locked reservation and
   live authorization before releasing the HTML. No raw run is
   returned. Keep all evidence private within retention. Unknowns remain
   unknown. Neither the rows nor file matches are scoring inputs.

An enrolled specialist study is excluded from calibration and does not
authorize requester issuance. Keep the two paths separate. A later approved
scoring release needs its own exact authorization and fresh evidence. Follow
[the final acceptance checks](ATLAS_PREFLIGHT.md) only for that release.

## Read-only Git source for the private study

The host and its browser sessions stay in one process. A separate command
started in a clone cannot inherit them. The Docker context omits Git metadata.
The study therefore reads objects and forms from a **private read-only
mount**, and compares them with the code installed in the active process.
No module is imported from the mount. The public build still excludes Git metadata.

For offline replay use the original commit and tree independently confirmed
by Atlas. Verify the release bundle and checksum before checking out its
commit. In a clean dedicated checkout, with the full Git directory and no
linked worktree, set `COMMIT` and `TREE` to those exact IDs and `OUT` to a
new absolute directory outside the checkout. Use the reviewed release's
script and the same Git version as the handoff for byte-identical packing.

```sh
test "$(git rev-parse HEAD)" = "$COMMIT"
test "$(git rev-parse 'HEAD^{tree}')" = "$TREE"
bash scripts/ordinary_study_source.sh "$COMMIT" "$TREE" "$OUT"
(cd "$OUT" && sha256sum -c SHA256SUMS)
python3 -I -S -B scripts/ordinary_offline_source_preflight.py \
    "$OUT/source/reviewer" "$OUT/source/snapshot.git" "$COMMIT" "$TREE" --installed "$PWD"
```

Compare the pack and source proof hashes against the private checkpoint.
Require `source_match`, the exact commit and tree in **both** results, all four
source pins, empty differences and the same reviewed inventory SHA-256.
The two stores contain the original commit with a shallow boundary and all
objects of its one tree. They have separate pack files, no alternates, no
Git configuration and no remotes. The source check compares all tracked
files in the private checkout and every installed member of `nico/` and
`scripts/` plus the four reviewed files. It rejects extra package members.
The inventory count and digest describe code provenance only.

Only after separate release authorization, make **only** `OUT/source`
available read-only at `/run/nico/ordinary-review/source` to the private
operator. Keep it private to the NICO host. Do not include it in the Docker
build. Run `operator_preflight(app, include_study_source=True)` privately.
The source status must be `architecture_study_source_matches_plan`.
Resolve missing reviewer or snapshot directories, a writable mount, changed
object inventory, mismatched deployed commit or installed bytes before
proceeding. The deployment SHA alone cannot pass. Offline replay cannot
certify mount permissions or authenticate a plan. The host checks both
signatures when opening the study, then verifies source again on each
advance, final decision and recipient lookup. Remove the mount on withdrawal.

## Independent study under separate authority

The private host calls `scripts.ordinary_architecture_study.advance_study`
with the same operator session and credential for each step. It returns a
private status code. The CLI remains an offline development tool and cannot
promote files. The signed specialist enrollment above covers one excluded
NICO case only.

The following bindings are intentionally absent. The identity owner supplies
the live enrollment authority described above. The release owner selects an
immutable `StudyPlan` outside the reviewed Git tree, including independently
confirmed commit, tree, native function, input hashes and participant IDs.
No packet selects an import. The function's module must declare `VERSION`
and `CRITERIA` matching the author's exact `criteria.static_measurement`,
including `control` equal to `architecture_debt` and `blind_criteria` mapping
each criterion to `snapshot` or `module`. Module criteria also receive a
whole-case inventory row. The existing provisional function is ineligible.

Use `nico.ordinary_architecture_custody_v1` as `intake` and
`scripts.ordinary_architecture_study` as `study`. Supply a private release
`intake._ROSTER` with seven independent role bindings, distinct verification
keys, the complete producer population and a UTC deadline. Exclude every
declared evidence producer from all seven roles, including rubric authorship.
Use the read-only source procedure above for the exact approved release.

Obtain both signatures over `intake.plan_message(host, plan, slot)` using
the immutable checkout. Supply `intake._STUDY` as `SignedPlan` outside that
tree. Require `intake.open_study(host)` to return
`architecture_participant_grant_required`. Inside `host.reviewing`, obtain
a grant for `intake.participant_scope()` and call `intake.enroll_participants()`
once. Each `study.input_coordinates()` supplies the next root, roster digest,
head, purpose and scope. Obtain both grant signatures and call
`host.authorize` on that scope. Each independent signer authenticates
`intake.document_message(**coordinates, grant_id=grant_id, role=role,
principal=principal, name=name, digest=digest, recorded_at=recorded_at)`.
Submit exactly that step's tuple of `intake.SignedInput` records as
`documents` to `study.advance_study(token=token, credential=credential,
documents=documents)`. The digest is over the exact original bytes.
Reattest identical case bytes for each authorized read. After a prediction
claim, obtain a fresh grant and signatures on the resulting head before
evaluation. Keep the same sessions. A restart cannot replay the claim.

NICO checks the roster and both live sessions around
`nico.ordinary_review_outbox_v1.stage`. This compares the previous head and
grant and stages the decision and private outbox in one transaction.
`last_receipt()` returns the committed event digest. For each authorized
recipient, use `browser.arm_delivery(receipt)` inside `host.reviewing` and
open the same bare callback in that recipient’s authorized browser. `host.receive` consumes only the matching recipient's
OAuth state and output under the original grant. Return bytes only to that
authenticated recipient after commit. Delivery clears the payload. Expiry
and revocation deny access and retention removes inaccessible payloads.
A staged receipt alone does not establish human review.

Use separate immutable IDs for the owner, reviewer, author, adjudicator,
approver and two independent labelers per cohort. The plan lists `author`,
`adjudicator`, `approver`, `calibration_first`, `calibration_second`,
`holdout_first` and `holdout_second`. Neither Codex nor Atlas can supply
independent judgments on its own work.

| Step | Required authenticated input and pass condition |
| --- | --- |
| Freeze | Author's canonical rubric, custodian's three existing case arrays and split audit. Its `origins` map binds every case ID to `case_sha256`, `split`, `repository`, `commit_sha` and `tree_sha`, even on abstention. Disjoint families, supported populations and exact producer pins are mandatory. |
| Labels | Each labeler receives only the blank worksheet with opaque case IDs for one cohort and separately authorized source material. Return the exact worksheet with a distinct private decision commitment per row. |
| Adjudicate | Return the existing decision-record fields for each opportunity, with both label hashes, evidence references, rationale and time. Use `reference.disposition` of `observed` with `findings`, or `unknown` or `outside_scope` with a reason. |
| Calibration and seal | Custody consumes the prediction claim before the evaluator runs. Only the adjudicator receives predictions. Freeze the exact v2 calibration against both manifests, split audit and committed adjudication digest. |
| Holdout and measurements | Consume the independent holdout once. Require authenticated v2 results and each check's exact evidence bytes, indexed by `check_` plus the SHA-256 of the canonical check name. Require the support record below. |
| Approval | The independent approver authenticates the exact v2 decision and prior study head. Require current validity, matching digests, all thresholds and observed support. The custodian receives an acceptance commitment. No release is installed. |

Every supplied export, including an excluded development case, needs
`status` of `verified` and matching `run_id`, `customer_id`, `project_id`,
`evidence_ledger_id`, `snapshot_id`, `receipt_sha256`, `observation_sha256`
and `export_sha256` in its authenticated origin. For an absent projection
record `missing`, `failed` or `not_applicable` with a reason and no claimed
export, receipt or observation digest. Keep unresolved dynamic imports
uncertain. Static exports cannot attest runtime behavior or ownership.

The canonical private `nico.architecture-support.v1` record contains
`version`, `rubric_sha256`, `independent_calibration_sha256`,
`holdout_result_sha256`, `reviewers` in the four labeler positions above,
and `cohorts`. Each of `calibration` and `holdout` supplies the actual
`families` count, `strata` and per-check `support` matching the declared
minimum structure. Verify the counts and measurements independently.
A complete signed measurement that fails a frozen check or falls short of
support commits a terminal event digest with no approver delivery. Expect
`study_holdout_failed_recorded`. Never replace the result, reset the head or
reuse the holdout. Missing or malformed evidence cannot advance the study.

## Accepted study to fresh scoring

1. Obtain `study.approval_coordinates()` after the last committed step.
   The release owner independently authenticates the final event, roster
   and original approver signature. Bind `intake._SCORING` to that
   `AcceptanceProof`. Use `intake.reviewed_packet` on canonical
   `rubric.json`, `calibration.json`, `holdout_result.json` and `approval.json`
   with the reviewed native evaluator, independent approval pin and
   `IntakeAuthentication` including the signed support bytes. Only the
   separately approved release may install the resulting `PolicyRelease`
   as `ordinary_architecture_approval._RELEASE`. Keep corresponding historical
   proof pins in `intake._ARCHIVED` for projection-only releases.
2. Require `app.state.ordinary_architecture_scoring` to report
   `architecture_live_run_grant_required`. For an independently known fresh
   receipt use `ordinary_architecture_decision.run_scope`. To sign before
   automatic dispatch, use the protected unissued v4 origin inside
   `host.requester_origin` with its own exact grant and
   `ordinary_architecture_review_export.prospective_run_scope`. This needs
   a separate authenticated pending requester intent for the same actor,
   installation, repository and commit with no existing reservation or run.
   It returns only signing coordinates. Never use a replayed origin as
   evidence of a new run. An independently authenticated import origin and
   shadow clearance must match the exact revision wherever applicable.
3. In `host.reviewing`, obtain both signatures for the exact run scope and
   call `host.authorize`, then `intake.bind_run(host, run=scope)` in the
   same process as capture and scoring. Fresh capture must reproduce the
   authorized receipt, snapshot, scope and ledger exactly. The scorer checks
   the committed acceptance and current standing again before and after
   evaluation. A mismatch or withdrawal must leave Architecture and dependent
   Delivery Capacity unscored. Projection checks the authenticated application
   and original decision without granting permission to score again. Never
   retrofit a draft or change the conformance source pin to admit a grade.
