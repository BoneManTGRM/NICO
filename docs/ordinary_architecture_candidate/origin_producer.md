# Private NICO origin evidence

Use a trusted copy of `scripts/ordinary_architecture_origins.py` with Python 3.11 or newer, a local Git object store and a new private output directory outside the repository. Run it from the producer checkout. It uses only the standard library and Git plumbing. It never imports the assessed application, checks out the target, invokes the evaluator, reads a holdout or installs trust.

## 1. Bind the existing evidence

The custodian supplies an already protected `nico.ordinary-architecture-receipt.v4` or its private `nico.architecture-evaluator-input.v2` export, and confirms its **exact file SHA-256** through an independent authenticated channel. Prefer the export because it includes witnessed internal targets. A bare receipt commits to sites but cannot establish those targets by itself. Use the full commit and tree IDs of the assessed NICO snapshot. The evaluator release revision is a separate identity.

### Custodian export for an unissued Ordinary draft

Use the internal Python entry point below from the authorized custody process with the configured non-pilot PostgreSQL `RequesterReports` instance and the existing accepted-session reader. The report schema must be available to exclude any existing grant, including a withdrawn one. The protected run must be a terminal `review_required` NICO draft with the original verified v4 receipt and source observation. No score or PDF grant is needed.

```python
from nico.ordinary_architecture_review_export import export_origin_review

proof = export_origin_review(token=token, credential=credential)
```

After separate authorization, `open_private_review(app)` binds `ordinary_architecture_review_export._HOST` to the existing non-pilot handoff when available. Inside `host.reviewing(reviewer_handle)`, use `host.requester_origin(request, run_id=..., tree=..., receipt_sha256=..., expires_at=..., retain_until=...)` with the existing accepted requester session and independently authenticated pins. Its context supplies the exact purpose and scope for both grant signatures. Call the export inside that context only after authorization. The lookup returns `OriginReviewAccess(run, reviewer, expires_at, retain_until, tree, receipt_sha256, snapshot_id, evidence_ledger_id)` only while the named reviewer may receive this exact run, and `None` on withdrawal. Use the accepted `BoundRun` including revision and integrity, the authenticated reviewer and both original timezone-aware deadlines. Never derive this authorization from request fields, a PDF grant or the proposed export.

Require the signed standing pair and a live owner and reviewer grant for `nico.ordinary-requester-origin-export.v1`. Its scope is the SHA-256 of the sorted compact JSON of the access record with both UTC deadlines in ISO format. The exporter verifies requester standing with the existing provider client, checks the committed draft and rejoins the observation. It repeats provider authorization under the final draft and custody locks. Failure releases no proof.

For an **enrolled specialist** case use the [private enrollment sequence](reviewer-binding.md). After the blind worksheet is complete, choose `frozen.prepare_origin` in place of `prepare_preview`, obtain both fresh signatures for the export purpose and call `scripts.ordinary_architecture_conformance_v1.export_specialist_origin(challenge, token=token, credential=credential, repo=repo, decisions=decisions)`. A preview grant cannot export. This development case remains excluded from calibration and holdout.

Transfer only `proof.content` unchanged as `$PRIVATE/evidence.json` to the authorized reviewer's retention-managed private location outside the checkout. Use an exclusive owner-only file. Apply the same withdrawal and expiry limits to the transfer and review outputs. The server creates no staging copy. Never log the object, retain the session or publish the file as a report attachment.

Bind the private custody record to `proof.customer_id`, `proof.project_id`, `proof.evidence_ledger_id`, `proof.run_id`, `proof.repository`, `proof.commit`, `proof.tree`, `proof.snapshot_id`, `proof.receipt_sha256` and `proof.observation_sha256`. The original v4 identity and both digests remain inside the v2 input. The custodian must independently verify the received bytes against the protected export and authenticate the file digest with that identity separately. The computed `proof.sha256` alone cannot supply that authority.

### Offline replay

Set `COMMIT` and `TREE` from that confirmed snapshot and `EVIDENCE_PIN` from the authenticated channel. The producer needs no service connection or requester session.

```sh
produce_origins() {
    python -I -S scripts/ordinary_architecture_origins.py \
        --repo "$NICO_REPO" --commit "$COMMIT" --tree "$TREE" \
        --evidence "$PRIVATE/evidence.json" --evidence-sha256 "$EVIDENCE_PIN" "$@"
}
produce_origins --out "$PRIVATE/intake"
```

Keep both inputs outside the repository. File pins are supplied independently of file contents. Comparing pinned bytes establishes consistency. The custodian must authenticate their source. A digest copied from an untrusted document cannot establish origin.

The first invocation produces `review.json` and an incomplete `reference-request.json`. It rebuilds Git tree IDs, the full non-tree inventory, member and scope commitments, and static sites with multiplicities. Any mismatch blocks output. A missing search declaration leaves the origin and clearance digests null and withholds the candidate. The private report retains the site list, modules with no sites, unresolved dynamic locations and the exact `nico/snapshot_execution_inputs.py` line 9 `hashlib` row in `focus` if present.

## 2. Supply the authenticated reference

The reference authority independently verifies the request scope against its immutable search plan and interpreter or distribution artifact manifests. The `nico.architecture-origin-reference.v1` input has exactly four fields. The authority supplies the bytes and separately confirms the SHA-256 of the complete file. This producer does not authenticate a person, inspect a host installation or independently certify the authority's artifact contents.

| Field | Authority-supplied content |
| --- | --- |
| `version` | `nico.architecture-origin-reference.v1` |
| `scope` | Exact request object with repository, commit, tree, inventory, members, sites and protected receipt commitments |
| `search` | Preserve `scope_sha256`. Supply the complete ordered `roots` list of Git directories with `.` denoting the repository root, the immutable `search_plan_sha256`, and only if supported, boolean true for `complete` and `no_unmodeled_overrides`. Account for alternative paths, import hooks and path mutations. |
| `modules` | Array of exact module records defined below, at most one per normalized base. Omit unproven origins. Never provide a proposed file, line, count or decision here. |

Each module record contains only `scope_sha256`, `base`, `provider` (`standard_library` or `third_party`), `artifact_sha256`, `member` and `member_sha256`. The member is the exact import-root-relative path within the immutable artifact. For `hashlib`, the authority must identify `hashlib.py` and its bytes in that pinned artifact. A Python version string, dependency name, tag or missing repository file cannot supply this proof. Dotted bases need an explicit parent package record for every prefix in the same artifact. Built-ins, native extensions, frozen modules and implicit namespace origins are outside this producer's supported proof.

```sh
produce_origins --reference "$PRIVATE/reference.json" \
    --reference-sha256 "$REFERENCE_PIN" --out "$PRIVATE/reconciled"
```

## 3. Review the proposal

`candidate.json` uses the existing [static origins contract](README.md#protected-origin-input-for-atlas). `review.json` is separate. It includes the exact scope, search declaration, reference records, per-site local candidates and each proposed clearance. Hash structured records as UTF-8 bytes of `json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)` without a newline. Verify `roots_evidence_sha256` over the search record, each origin digest over its module record and each clearance digest over the site's clearance record. Null means unavailable. An empty local-candidate list means the declared roots were checked.

The producer checks every declared root against all tree entries, including skipped paths, links, directories and submodules. A name collision, overlapping source roots, unverified relative base or potential dynamic loading in the source prevents external credit. Each static observation contributes once by multiplicity. JS/TS stays unresolved. Dynamic call locations are separate from that denominator. Internal credit requires a protected target consistent with the proposed roots. New possible internal matches stay unresolved until protected projection verifies them.

**Acceptance condition.** Independently reproduce all proposed external rows as exact source, line, absolute base and count matches with both evidence records and zero local candidates. Require the sum of internal, external and unresolved counts to equal the receipt's import count. Keep the report with the reference and the custody evidence. A proposal supplies no release authority, grading decision or runtime guarantee. Never retrofit a prior receipt. Use only the final integrated review pins and the separate [four-document intake](../ordinary_architecture_approval_intake.md).
