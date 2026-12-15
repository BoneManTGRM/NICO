# Automated Architecture Conformance • First-party • Unscored

**Proposed policy `nico.first-party.direct-python-policy.v1-draft.1` · inactive**

## What a future metric could measure

Limit the first version to NICO's declared local-scan boundary under
`explicit-python-packages.v1`. Require explicit package markers, an exact source
inventory and a closed list of directed module pairs declared before analysis.
Each required or forbidden direct Python import has equal weight. A single
prohibited edge suffices for a violation. The metric says nothing about
runtime isolation, symbol correctness, reliability, performance or design quality.

The proposed measure is the fraction of applicable obligations that pass.
Show counts for pass, violation, unknown and not applicable. Only a documented
scope exclusion can leave the denominator. With any unknown, withhold the
measure and report how many applicable rules were verified. Three passes and
one unknown mean **3 of 4 verified, one unknown**. With zero applicable rules,
report unavailable. A complete scan with zero matching imports can establish
absence. A missing declaration, incomplete scan, uncertain match or unresolved
dynamic dependency cannot establish compliance.

## Conditions for a future decision

- Require an approved declaration, membership and exceptions bound to the exact
  repository, commit and tree. Bind the inventory and rule hashes, analyzer version,
  run and evidence ledger, source locations and results. Reject changed inputs.
- Validate against separately adjudicated real revisions, including one-way
  violations, absent requirements, uncertain imports and valid exclusions.
  Agree on error and abstention limits before reviewing those outcomes.
- Approve this policy separately. On an authorized deployment, reproduce the same
  evidence through resume and reconcile both approved private editions, including
  access expiry and revocation. Keep this metric separate from the independent
  Architecture grade, Ordinary's five supported scores and Delivery Capacity.

## Reproduce the unsigned offline record

From the trusted tool checkout, use an isolated Python process with the existing
NICO dependencies and no database configuration. Supply the private draft as its
original bytes without a trailing newline. Use an existing local Git object store
with the named revision. The output directory must be new.

```sh
python3 -IB scripts/ordinary_first_party_conformance_v1.py --offline-unsigned \
  --repo "$NICO_GIT_STORE" --draft "$UNSIGNED_DRAFT" --out "$OUTPUT" \
  --commit f988b9c4dd12bc8295a03d20add01aa7a96d8790 \
  --tree 6ff74c5d266298ae8aeeed67739639565be7164a \
  --inventory-sha256 bc56e24eb5d8e3cfa9be67e9afe21bee1dd64f975a184d7ffcf0a10bd951cd4f \
  --draft-sha256 425048068ae66ad27d1831c48a2215b83791bac573c4a2aa45190f1238910f0d
```

The inventory pin covers the sorted non-tree entries as compact JSON arrays of
path, mode and object ID. Verify it against the original tree independently.
The evidence digest covers the exact bytes of `evidence.json`, sorted compact
JSON without a trailing newline. `preview.html` renders both languages from the
same frozen record. The unsigned output has no run, ledger or scoring authority.
