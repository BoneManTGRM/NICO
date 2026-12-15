# Private qualification of four declared Python import rules

`nico.declared-python.v2` uses `controlled-verification.v1`. The claim concerns direct imports from `nico/local_scan_service.py` against the authored witness at lines 166–169. The population and import semantics are those in [the declared rule contract](declared-python-v1.md). The v2 qualification population is one natural NICO case and four NICO-controlled cases, including one sealed evaluation case. It establishes no estimate of field accuracy or independent review. Never check out, deploy or run controlled source. Treat it only as Git data.

## Before disclosure

Use a trusted, clean tool checkout, its pinned Python environment, and a separate bare Git store with the exact retained base and open bundle. Recover the three original input documents as bytes from the private handoff. Never repeat the natural capture. The capture, index and site expectations have independent SHA-256 pins in `nico/declared_python_qualification_v2.py`. A new freeze is for changed input or reader versions only. To reproduce the existing plan, verify the attached original bytes with their separate pin.

```sh
python -IB scripts/check_declared_python_v2.py verify-freeze "$STORE" "$CAPTURE" "$INDEX" "$SITES" --plan "$PLAN" --sha256 "$PLAN_SHA256"
```

The `freeze` phase with the same four positional inputs emits canonical bytes without running a reader. The technical plan pins both readers, their dependencies, Python implementation, patch version, Unicode version, evaluator, four disclosed identities, complete inventories, exact prospective sites and both original sealed commitments. The optional `check-open` phase takes the same arguments as `verify-freeze` and compares the four disclosed cases only. Its output is inadmissible as qualification.

## Custody boundary

The release must recognize the existing evidence owner and the original signing format. The `Custody` protocol specifies facts a trusted verifier must extract from the original records. It neither defines a new wire format nor accepts a key or verifier from a request. Missing authentication stops before the opening. No custodian or acceptance is provisioned here.

1. Authenticate the existing natural-source-only record against the original authorization, provenance, commit, tree, source and witness. Preserve the signed bytes. No signature covers a future result.
2. Authenticate the custody freeze binding the exact technical plan SHA-256 and natural attestation SHA-256. Then verify a strictly later first-release event for that freeze and both commitments. A local clock never authorizes disclosure.
3. Only in the custodian-controlled offline process, call `qualify` with the pinned inputs, original technical plan, independent plan pin and authenticated evidence. The custodian supplies the original preimages once and makes the matching static Git objects available to the isolated store. Keep the original opening format. A mismatch stops evaluation. Never tune on a disclosed case or reuse its commitment as untouched evidence.
4. Require both readers to reproduce all 20 dispositions and every direct, uncertain and dynamic site list, including empty lists. A complete examination may yield unresolved rules. Retain the canonical result and its digest. Authenticate acceptance only after matching the decoded reserved projection to both openings. Retain the technical plan, three pinned documents, custody receipts and accepted results privately. Keep controlled source out of the running system.

## Single admission and rollback

Qualification and policy adoption are distinct. The trusted operator may reserve only after source, deployment, authorization, callback privacy, CI and qualification checks. Use the existing verified requester handoff with its active session reader, original terms and server-bound run ID. In the trusted private process, bind that requester to `ControlledIntake(service, verify_hold, requester)` and call `reserve_intent(intake, pins=pins)` with the consented form. Keep the session credential in memory. Preserve the returned hold including run ID and ledger immediately. Do not post normal intake as a second action. Verify the adopted v2 declaration, exact source, qualification, request digest, run, ledger, deployment commit and tree, expiry, intake store and report store against the authenticated release decision. The existing one-use grant must cover that exact start.

Bind the current authorized pair and signed `start_scope` grant to this same reservation before calling `start(hold)` once. The successful transaction creates the canonical ready record and commits the matching acceptance. After interruption read the committed state. An accepted run uses existing same-run recovery. If the browser missed its receipt, an exact retry under the active adoption verifies the original form, private pins, approval, start receipt, requester, run and ledger without acquiring a lease or dispatching a worker. Subsequent authorized progress resumes the accepted run. A hold has no lease, public polling or recovery right. A missing or inconsistent record requires reconciliation before any further action. No approval bypasses the two exact-edition issuance checks. Only a complete same-tree workflow replay can supply the 40% proxy alongside 60% declared conformance.

Keep the adapters unprovisioned to leave the feature off. Revert the private series to its integration parent before release if needed. Never roll back to a runtime that could process pending holds without first reconciling them under the issuing owner. Preserve accepted IDs, history and sealed editions. Do not create a replacement assessment.
