# First-party Architecture Conformance • nico.first-party.local-scan.v1

Proposed, inactive. This is a disclosure about four direct Python import obligations in BoneManTGRM/NICO. It measures neither runtime behavior nor overall Architecture. No numerical score, grade, calibration claim or issuance permission follows from it.

## Fixed scope before measurement

Each rule applies once to nico/local_scan_service.py in the exact assessed Git tree. Use explicit-python-packages.v1 and the declared-rule evaluator. Match the direct module base, without treating symbol access or transitive reachability as a direct import.

| Rule | Module base | Obligation |
| --- | --- | --- |
| scan-cli-forbidden | nico.cli | forbid |
| scan-config-required | nico.local_runtime_config | require |
| scan-governance-required | nico.local_governance_service | require |
| scan-store-required | nico.local_store | require |

There are four applicable rules and zero permitted exclusions. A changed population, exception, direction, component mapping or scope needs a new policy. Keep the witness, package markers, source and target Git blobs, the declared rules and the matcher pinned. A confirmed forbidden edge is a violation. An unambiguous required edge passes. Infer absence only for a complete, unambiguous scan. A dynamic site or an unresolved spelling that could match the target prevents a pass. Count lines with unresolved origins separately, including unrelated imports. Missing source evidence cannot support a pass. Show each outcome and counts for passes, violations, unknowns and exclusions. Verified means passes plus violations. Withhold a result when provenance cannot be authenticated. Never infer a clean measurement from unavailable evidence.

## Adoption and rollback

The release owner may opt in for one exact run and ledger with an authenticated declaration, trusted evidence pins and a bounded validity period. The only selection point is the release-owned _ADOPTED value in nico/ordinary_first_party_policy_v1.py. It defaults to None. No request, environment flag or prior review can activate it.

Use a separately authenticated, signed nico-local-scan-boundary@v1 declaration and the existing detached policy approval verifier. Bind the release to one RunBinding, the trusted Git store, the protected architecture receipt digest, inventory digest and matcher digest. An unsigned draft cannot satisfy this contract. The application must have access to the existing private verification modules and exact Git objects before adoption. Verify the declaration before observation and bind the same evidence to both editions. An offline unsigned observation is for review only. Preserve all existing approval and issuance requirements.

The proposed decision authorizes bilingual disclosure only. Delivery Capacity continues to use the independently approved Architecture input and same-tree workflow evidence at the existing 60/40 weights. This conformance finding supplies no numeric input to either term. A future scoring proposal would need its own named rubric, adequate scope, validation and explicit adoption before changing that dependency. Missing support still requires abstention.

To withdraw, remove the exact opt-in for subsequent issuance. Preserve prior sealed reports and their evidence. Revert the isolated implementation commit to remove support.
