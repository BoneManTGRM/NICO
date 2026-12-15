# Ordinary Architecture decision sheet

**Unsigned proposal · Independent review required**

Cycle evaluator reference commit `8c71217c94e1587cb0f891bf1492bf20c10f4edb`

Cycle evaluator reference tree `0cfeadcc07f3365da1f1cec36bbe0edb12fe4c3c`

## One decision for the independent rubric author

**Can the Architecture control be represented, for the declared population, by the share of distinct directed Python import-base pairs with no observed return path?**

Use the [scope and limitations](RUBRIC.md) to decide. My recommendation is to evaluate this as a narrowly disclosed indicator. Reject an unrestricted claim about overall architecture. The measure cannot distinguish a well-designed boundary from an unintended one-way dependency.

- [ ] **Accept the bounded scope.** Return [`rubric.json`](packet/rubric.json) first. Preserve the exact scope and static measurement. Set the author, final version other than 0.1.0, approved rubric status, population, sample minima, checks and decimal bounds before predictions. This authorizes no release.
- [ ] **Reject the scope.** Return a written reason and the missing evidence or criterion. Leave the packet unsigned and stop before reveal.

## Separate development check

[The scan service rule](RUBRIC.md#scan-service-dependency-rule) asks whether one NICO module follows four explicit import restrictions. It can reveal a one-way violation even without a cycle. The custodian freezes these four opportunities in `boundary.blind.json` for excluded NICO cases only. This check has no score, calibration or holdout weight. It supplies no independent evidence for accepting the proposed cycle measure or grading overall architecture.

## If accepted

- [ ] **Before commissioning labels**, confirm the study can exercise every proposed check. The present origin registry is empty. The external-claim check needs a positive denominator on an authenticated review tree with qualifying records.
- [ ] **Custodian** freezes the [independent inventory](REVIEW.md), keeps families together and excludes NICO. Two blind labelers cover omissions and empty sets using the [label guide](LABELS.md).
- [ ] **Independent adjudicator** resolves disagreements, freezes calibration before holdout, then returns measured evidence for every check under separate authorization.
- [ ] **Distinct approver** authenticates the chain and issues the decision and separate digest. Require a matching inventory, successful `check` and `valid_candidate(...) is True`. Verify independence and time validity separately.
- [ ] **Release owner** verifies the installed pins, authorized custody, matching protected v4 evidence and independent origin records. Withhold on abstention. Require seven supported controls in both opened, sealed English and Mexican Spanish PDFs from one separately authorized run.

**No labels, frozen split, measurements, thresholds, approval or authenticated approval digest are supplied.**
