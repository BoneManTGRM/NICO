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

1. Supply a detached `scripts.ordinary_natural_custody_v2.Binding` to that module's
   `_BINDING` and its singleton `VERIFIER` to `declared_python_qualification_v2._CUSTODY`
   only through reviewed release code. Bind the actual private host release,
   verified package and release root. Never replace another active verifier.
   Do not read a verifier, principal, grant or public key from the request.
2. Require a compatible, recognized archive. Its local session reader validates
   the dedicated private cookie and current signing session. Its authority reader
   authenticates the nonce, purpose, unsigned scope, principal, key, grant,
   UTC validity, withdrawal and revocation under the review withdrawal lock.
   Its deterministic native signing input must commit to the entire consent
   projection. Its signer must enforce the session, deadline, live authority and
   at most one original per operation, even across crashes. Its verifier must
   authenticate the unchanged envelope, consent digest, trusted signing time,
   validity and identity. The adapter independently checks the detached Ed25519
   signature against the pinned custodian key. If the recognized system cannot
   supply those guarantees, leave the binding absent. Use no operator, policy
   or session key for custody.
3. Review the private GET and POST ingress, signer egress and archive separately.
   Pin the exact deployment, URL, methods, collection exclusions, expiry and
   verifier via `_action_origin` only after confirming them. Exclude bodies,
   cookies, SQL parameters, exception locals and signing material from all
   telemetry and exports. Require protected storage and private backups. The
   GitHub callback receipt alone does not cover this page.
4. The private store owner reviews and applies `scripts/ordinary_natural_archive_v2.sql`
   separately on the existing review PostgreSQL store. Restrict access to the
   protected host. Use a non-owner runtime role with select and insert, plus
   delete and update of consumed_at on intents only. Deny truncate, DDL and
   modification of originals or read history. Verify effective privileges and
   retention before mounting. Use `install_private_consent(app)` after existing
   private review initialization and before startup. No requester route changes.

## One action and private recording

In the approved private session on iPhone, open
`/internal/ordinary-review/natural-source` on the verified private host. Check
the principal, purpose, historical commit, capture, source and witness above.
Tap **Sign natural source only** once before expiry (at most two minutes).
Do not copy any credentials or event into chat. The confirmation means the
signed original is privately archived. Recording still requires both operators.

Under the existing `host.reviewing(reviewer_handle)` boundary, use
`recording_scope()` for the original digest and exact purpose/scope. Use
`host.grant_messages` and `host.authorize` with the separate owner and reviewer
signatures. `record()` rechecks live standing and the grant through the existing
release transition. A retry returns the same receipt. Only `read_original()`
returns bytes, after recorded-chain and current authorization checks and a
committed read audit. Keep all three operations in process.

If the connection breaks after consent, use `recover_original()` under both
live operator sessions. It can only retrieve the same original. If the signer
cannot establish the outcome, keep the operation locked. Even a crash before
dispatch requires authoritative confirmation of non-signing and a separately
reviewed recovery decision before any new consent. Never clear a claim to retry.

## Rollback and boundaries

Withdraw the private action and binding through the release owner, preserve all
records and revert this additive commit. Do not delete a consumed intent or
restore a revoked grant. No freeze, reserved release, qualification, scoring,
requester authorization or assessment is implemented by this adapter. Protected
review and callback privacy still have their own gates.
