# First-party direct dependency conformance • nico.declared-python.v1

Private, disabled. This development slice answers whether NICO's local scanner follows four authored module boundaries on a particular revision. No inference about overall design, debt, runtime isolation, speed or other repositories. No independent review or certification claim.

## Frozen population and observation plan

The NICO release owner controls the declaration. Use the existing explicit-python-packages.v1 declaration reader and ordered nico-local-scan-boundary@v1 map. Require exact membership, witness and direction, each once, before looking for edges. Root is the repository root. Only the local-scan component, nico/local_scan_service.py, is a source. The witness is tests/test_local_governance_service.py at blob ade157244e7833b9fa28ae5335e0aa550d338b34. These are module obligations, not assertions about particular imported symbols.

| Rule | Witness line | Direction from local-scan | Declared target component | Module |
| --- | --- | --- | --- | --- |
| scan-cli-forbidden | 166 | forbid | legacy-cli | nico.cli |
| scan-config-required | 169 | require | local-services | nico.local_runtime_config |
| scan-governance-required | 167 | require | local-services | nico.local_governance_service |
| scan-store-required | 168 | require | local-services | nico.local_store |

All four apply. No exception is authorized in this version. An explicit_scope_exclusion is exercised in the offline contract only. No omission, guessed folder boundary, unsupported profile or unreadable file earns an exclusion. New scope, exceptions, semantics, eligibility or formula require a new version.

Count exact direct import bases, including aliases, from-imports with that base, package-relative equivalents, conditional, nested and TYPE_CHECKING statements. Use the statement keyword line. Ignore local binding names, strings, comments, symbol usage and transitive edges. Parent/member or parent/star syntax, short names, case ambiguity, deeper relatives and descendants can prevent an absence claim. Require unambiguous regular Git targets and package markers. Only complete, bounded, UTF-8 Python is eligible. Treat possible __import__ and import_module calls, including common module aliases and simple assignment aliases, as unresolved. No runtime resolution or claim to detect arbitrary reflective loading. A confirmed forbidden edge remains visible beside uncertainty. Conflicting checker sites withhold that rule. No inferred absence unless both complete readers agree.

## Decision and validation

Freeze tests/declared_python/expectations.json before evaluation. Compare the two readers on statement locations, uncertain sites and dynamic calls per rule. The offline holdout is reserved for evaluation after development, never selection or tuning. The exclusion and disagreement cases change only the laboratory inputs. No offline case can issue a score. For real evidence, replay only previously authorized Git objects with saved commitments. Deduplicate by source and authored rule blob. Record verified rules over applicable rules, per-rule mismatches and missing cases. Require distinct authenticated real evidence for conformance, forbidden and missing-required violations, uncertainty, and an untouched evaluation population before separate first-party adoption. No evidence here is blind or independent.

Report pass, violation, unresolved and documented not applicable separately. Count each applicable obligation once. Withhold for zero applicable obligations, incomplete or stale bindings, unexplained omissions, unresolved obligations or disagreement. After qualification and explicit adoption only, the Architecture input is 100 × passes / (passes + violations). Zero is measured. Capacity is the existing rounded 60% Architecture + 40% verified immutable CI workflow proxy, only with complete same-tree evidence. Seven measured controls need not all pass.

## Design references

ISO/IEC/IEEE 42010 informs the entity, concerns and declared boundaries above. ISO/IEC/IEEE 15939 informs the population, base counts, measure and acceptance plan. ISO/IEC 17050 parts 1 and 2 and NIST conformity assessment guidance inform the first-party label and supporting records. SLSA provenance principles inform binding the producing implementation, declared materials and exact output. These references confer no standards certification.
