# Ordinary v2 · private natural-source attestation

**Off by default.** The release owner must approve one scoped binding for
`natural_source_only`. Cody Jenkins is the proposed custodian. The release must
verify his immutable principal and existing signing authority independently.
GitHub access alone cannot do that. No credentials, trust, route, schema or
operator grants are installed by this patch.

## Exact input

| Field | Pinned value |
| --- | --- |
| Historical repository | BoneManTGRM/NICO |
| Commit | `f1731f9ca5629b5a068144d7508b38f77c141d8b` |
| Tree | `9b853a2423758a08b86a001f85f54a3da112d645` |
| Capture SHA-256 | `d865284a92700df449d518b9d4fd07e746d33ba92a73ee228d56dbed73a906a1` |
| nico/local_scan_service.py | `b0d4624f92503263c97d596d4b200770da316929e0bd854dd69b5367e2a887e2` |
| tests/test_local_governance_service.py | `c05d17684f9f420a78dae95047c232395348dbf5dd7a29406eb74fd8efabca4e` |
| Plan SHA-256 | `385038b6567a4be0fe8953e3a2cb1b315a6cc48c7e84a53a20dbf1acac582670` |
| Expected verified_import predecessor | `34f2c16a3623517218d5581a8f440b8c06ae7f8137cf6099e5b8d3c23ebc9424` |
| Unsigned custodian scope SHA-256 | `fd6e44b489db5103133420bd519d7bc4efa1d7ce3120415145c6371df30863e1` |

The last two values are calculated commitments. Require the real committed
import in the private review store. No operator recording scope exists until the
signature is authenticated.

## Release wiring

The optional `private-custody` dependencies support WebAuthn ES256. The normal
image omits them. Only a separately approved build with the packaging argument
`NICO_PACKAGE_PRIVATE_CUSTODY=1` includes them. Verify the resolved dependency
set, pinned interpreter and release image separately. The build argument
grants no authority. The existing private host calls
`scripts.ordinary_natural_passkey_v2.install_if_bound`. Its detached
`_PROFILE` defaults to `None`. Enrollment and signing are mutually exclusive.
Never source these pins from the browser, the candidate repository or a PR.

For separate private access, the detached profile must include
`private_only=True` with public prefill disabled and no requester handoff.
The two signatures also bind `withdrawal_role_oid` and any prior grant for
fingerprint recovery. The existing private bootstrap still checks the private
callback, both roles and storage. It uses the review expiry sweep with no
requester intake, report issuer or study. In this mode the only permissible
operator grants are the exact verified import during enrollment, then the
authenticated natural event during signing. Each needs its own two signatures.
The import must exist before the first enrollment challenge. A recovery-only
profile cannot issue grants. Missing or expired maintenance readiness denies
private access.

1. Verify Cody's immutable GitHub ID against the already approved private
   owner slot. Require the existing distinct reviewer. This implementation
   grants neither role. Bind the verified historical package, deployment,
   verifier version, private route and exact UTC validity in the signed
   profile. The existing callback approval covers only the callback.
2. The private store owner must review the separate migrations
   `scripts/ordinary_natural_archive_v2.sql` and
   `scripts/ordinary_natural_passkey_v2.sql` in that order. Neither runs at
   startup. Use the existing private review store and withdrawal lock. Verify
   that only the private host and authorized custodians can access the
   tables and backups. Exclude request data, SQL parameters, cookies and
   exception locals from logs, traces and exports, including failures.
3. The non-owner host role needs select on all six tables, insert on all
   except withdrawals, delete on unspent enrollment and signing intents,
   and update only on the intent's consumed_at column. No public privileges,
   truncate or changes to originals, candidates, reads or withdrawals.
   Use direct grants to the private runtime role, without grant options,
   row filters, broad column grants or table ownership. Pin the separate
   withdrawal writer's PostgreSQL role OID and verify its membership outside
   NICO. Only that writer may hold a non-owner insert grant on withdrawals.
   Review the trigger definitions against both migrations. Each
   subject is the grant digest, candidate fingerprint or SHA-256 of the
   stable WebAuthn user handle. An absent authority read must deny access.
4. The approved private owner and reviewer each sign the exact role-separated
   bytes specified by `_signed_grant` over `_terms`. These are separate authorizations
   for `enroll_candidate_only` with no candidate, then `natural_source_only`
   with one specific candidate fingerprint. A new deployment, URL, purpose,
   identity or validity interval needs a new authorization. The release must
   separately pin `declared_python_qualification_v2._CUSTODY` to
   `ordinary_natural_custody_v2.VERIFIER` for signing only. The archived
   Ed25519 mechanism remains separate and cannot accept a passkey response.

## Administrator readback only

`scripts.ordinary_natural_owner_status_v2.owner_status` runs in the existing
private administrator process. No HTTP or CLI entry point exists. The
administrator credential stays in memory. The default
`Release.owner_status_reader=None` disables the lookup. The administrator
and the store reader are separate identities.

### Release and store approval

1. Obtain the authenticated inventory linking this protected release to
   exactly one existing primary service ID, database, private authenticated
   libpq service and non-owner reader name and OID. Verify the public schema
   owner and the existing protected non-login archive owner by OID. Stop on
   drift, ambiguity, default PUBLIC privileges that violate the boundary,
   or a missing eligible reader. Never use the archive writer for a lookup.
2. Review `scripts/ordinary_natural_owner_status_v2.sql` as an **unapplied**
   fresh installation. Use the protected archive owner and owner-only
   defaults. Block installation if the old view or private schema exists.
   The installation transaction aborts on unexpected source ownership or
   named default grants, including privileges left after PUBLIC revocation.
   An empty pin cannot match. The helper uses only fixed names and a
   hardened search path. Its private implementation keeps intermediate
   rows out of the caller's plan. No comparison values are embedded in
   view text, function definitions, session settings or reader arguments.
3. Before granting any access, require independent approval and private
   readback of a single installation pin. The protected store owner must
   verify it against the same detached release as the application. Neither
   this migration nor the administrator lookup provisions a pin. Never
   derive expectations from stored role rows. Require both signatures
   verified by `_signed_grant` on the private signing profile for
   `github:235159333`, `natural_source_only` and the historical capture
   above. Enrollment and operator recording grants do not qualify.
4. The pin commitment is SHA-256 of `declared_python_comparison_v2.encode`
   of the ordered array in `_check_release_pin`. Its fields are the numeric
   reader OID, principal, purpose, exact capture, release root, custody
   scope, release-derived owner and reviewer bindings, candidate fingerprint,
   detached signing grant ID, digest of the signer handle and both UTC
   endpoints with six fractional digits and a final Z. Set the singleton
   marker true. Use private provisioning with log and trace capture
   excluded. Verify the approved commitment against the actual row in
   protected custody. Seal it by removing INSERT, UPDATE, DELETE and
   TRUNCATE even from the owner, including column write privileges. No
   other role may read or modify the pin. Changing the profile requires
   a new independently verified installation, never an in-place repin.
   The always-enabled statement trigger `keep_pin` rejects UPDATE, DELETE
   and TRUNCATE, including replacement attempts after a privilege change.
   Deny reader access to the trigger function. The initial pin remains
   subject to independent approval before reader access.
5. Bind that receipt's pin commitment and table OID together with the
   database, service, reader, owner OIDs and independently approved server
   definitions in `OwnerStatusReader`. Hash the UTF-8 output of
   `pg_get_viewdef(view_oid, false)` and `pg_get_functiondef(function_oid)`
   for both `read_status()` and `keep_pin()` with `search_path=pg_catalog`.
   Pin the latter as `pin_guard_sha256`. The migration checksum cannot
   substitute for these values. The installation readback is essential. The SQL
   self-check detects inconsistent fields but cannot authenticate its own
   issuer. Never learn any pin on first use.

### Smallest reader permission set

- Database CONNECT, public schema USAGE and SELECT on
  `public.nico_review_owner_status_v2` without grant option.
- PostgreSQL checks function execution as the view caller. The only
  application routine needed is EXECUTE on
  `nico_owner_status_private_v2.read_status()` with no grant option.
  No USAGE on the private schema. If this specific right is outside the
  reviewed scope, leave the lookup off.
- Check effective rights including PUBLIC and inherited or switchable
  memberships. No PUBLIC view or helper access, CREATE, TEMP, ownership,
  role switching, elevation, archive or pin access, writes, row locks or
  other privileged routines. Never relax database-wide defaults here.
  Keep the original archive ACLs and independent withdrawal writer intact.

The database emits one verdict and one fixed reason. The operator rejects
extra rows and unknown pairs. `ABSENT` requires verified absence of the
owner or candidate. `CONFLICT` requires reconciliation. Missing authority,
ambiguous evidence, read failures and failed cleanup yield `UNVERIFIED`.
`MATCH` is advisory. The bounded read-only snapshot always rolls back.
The live signing and recording paths still recheck authority under lock.

For rollback first unset the reader binding and stop reads. Under separate
change control withdraw only the new view and helper permissions. Retire
only the reviewed new objects after preserving the approval and audit
record. Do not restore access to the former tag projection. Leave all
roles, signed originals, withdrawals and recording grants unchanged.

## Private automation

Use `scripts.ordinary_natural_workflow_v2.precheck(app)` inside the trusted
operator process. It returns a single prerequisite code. No HTTP route
exposes it. The store administrator must confirm one current, unwithdrawn
owner binding to `github:235159333` in the same protected release. On a
missing or conflicting binding, stop for the administrator. Never write
roles from the proposal.

For each ceremony both detached approvals must cover the exact owner,
`permanent_https_origin` and `passkey_rp_id`. Enrollment and fingerprint
recovery use `natural-enroll-candidate.v1`. The latter must also name
the original enrollment grant. Signing uses `natural-record-on-exact-grant.v1`.
Older enrollment profiles without those pins cannot mount. Leave both pins
unset until the private ingress owner
confirms a permanent origin. Use its exact DNS host for the RP, with
the registered private callback and consent paths on that origin.
The offline proposal cannot supply trust. Earlier approvals cannot turn
on automatic recording. First enrollment stays a separate ceremony.

Before mounting and again before a signing challenge, NICO checks the
protected roles, archive permissions, import, enrollment, signing grant
and withdrawals in a read-only transaction. The existing consent action
checks the session and authority again under lock. If a response was
already retained, a fresh authorized view verifies the original and
shows a confirmation without offering another signature.

## Private browser path

The protected operator arms the existing private browser's owner login
with `natural=True`. Its distinct `/internal/ordinary-review/github-callback`
must already be privately registered, protected and verified. The requester
callback and ordinary specialist cookie cannot enter this path. Require
the exact private browser headers on the target Safari version. Keep access
closed if unsupported. A successful callback binds a five-minute maximum
HttpOnly cookie to that worker's current private owner session. Login alone
cannot produce an attestation.

- Enrollment uses `/internal/ordinary-review/natural-source/enroll`. The
  platform response stages one public credential. None attestation supplies
  no device provenance. Only `candidate_digest()` under the two live private
  roles exposes the fingerprint for a separate reviewed signing grant.
  If that profile expires first, a fresh countersigned enrollment profile
  with `recover_enrollment` set to the original grant digest can recover
  that one fingerprint. No enrollment or signing page is mounted in that
  mode. The recorded grant and candidate must both remain unwithdrawn.
- Signing uses `/internal/ordinary-review/natural-source`. The private screen
  shows the evidence above, both Git blobs, signer, purpose, verifier,
  expiry, import receipt and signing digest. **Sign natural source only**
  requests a user-verified passkey assertion. The WebAuthn challenge is the
  digest of the exact consent projection with domain separation, session and
  single-use challenge commitments. The exact origin and relying party must
  match the private host.
- PostgreSQL timestamps receipt and consumes the two-minute intent in the
  same transaction that verifies and retains the original response bytes.
  The recorded time is the protected receipt time. WebAuthn supplies no
  trusted device signing time. A lost response can retry the same bytes from
  page memory during the original window. It cannot create a second event.
  After interruption use protected recovery first. Never assume a missing
  acknowledgement means the signature needs repeating.

## Operator recording and recovery

In the standalone workflow call `scripts.ordinary_natural_workflow_v2.advance(app)`
inside `host.reviewing(reviewer_handle)`. Read `next_required` privately.
If an exact recording grant is missing, only the authenticated pair can
obtain `recording_scope` for `nico.declared-python.v2.natural_source_only`.
Use the existing detached two-person decision below. The private host
attempts recording after that grant commits. Its grant ID alone establishes
no recording result. Call `advance(app)` to recover or read back the result
with current standing. It reuses the same receipt and issues no new grant.
An expired or revoked grant still occupies its session pair's unique slot.
On `fresh_operator_sessions_required`, stop using that pair. Any new
operator sessions require a separate exact grant. Reuse the retained
original without another signature.

Only `freeze_ready=True` means the exact natural event was verified and
recorded and the next required artifact is a separately signed freeze.
This result grants no authority. Keep operator handles and grant messages
off the browser. Keep signing material out of logs.

Under `host.reviewing(reviewer_handle)`, use `recording_scope()` to obtain
the authenticated original digest and the exact purpose and scope derived
from the signed bytes and predecessor. Use the existing `host.grant_messages`
and `host.authorize` with separate signatures for this decision. The signer
grant cannot satisfy this step. `record()` rechecks standing, expiry,
withdrawal, custody and the chain inside the protected transaction. Repeating
it returns the same receipt. `read_original()` releases the original only
in process with current authority, a matching decision and a committed read
audit. Keep signed bytes out of chat and public downloads.

For passkeys `recover_original()` checks the committed archive without a new
signature. For the original native archive it can only retrieve the identical
operation. Keep unresolved operations locked pending authoritative recovery.
Rollback removes the private binding and reverts the additive changes while
preserving the private records and withdrawals. No action authorizes a freeze,
reserved case, qualification, assessment, score change or release.
