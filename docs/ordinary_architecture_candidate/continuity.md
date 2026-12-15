# Private review of a pinned specialist start

Use `scripts.ordinary_continuity_review_v1.review_continuity` inside the
authorized custodian process. The rule comes from `ARCHITECTURE.md` lines
80 and 127–134. This case covers a pinned NICO GitHub start through
`/start-job`, a fresh `/assessment` and the specialist Comprehensive intake.
It excludes requester grants, production proof sessions and unpinned starts.
NICO belongs to the excluded development family throughout.

The caller supplies the existing PostgreSQL `ComprehensiveRunStore` with the
report-grants table, a named reviewer, and two live server callbacks.
`current_operator` supplies the current Comprehensive operator credential
in memory. `current_review` returns the independently authorized
`nico.ordinary_continuity_review_v1.ContinuityAccess` for this purpose.
Neither a specialist browser session nor a requester export grants custody.
The enrolled case binds the opaque case ID, authenticated enrollment digest,
integrated checker tree, exact assessed `RunBinding`, retained draft revision,
integrity digest, original `sha256:` request commitment and both deadlines.
Use the clean integrated checkout. Never derive authority from the draft.

An independent observer can bind the browser transition to the POST using
the exact event in `_start` and the receipt module's canonical JSON digest.
Supply its authenticated `entry_sha256` before freeze or leave it absent.
The server observes admission, leased insertion and acceptance. It cannot
infer a redirect, individual actor or cause of interruption. Already
accepted reservations without these facts remain unwitnessed.

```python
from scripts.ordinary_continuity_review_v1 import review_continuity

access = dict(reviewer=reviewer, current_review=current_review, current_operator=current_operator)
freeze = review_continuity(store, **access)
```

Hold the returned bytes privately. Authenticate the SHA-256 of
`inventory.json` before review. Have the independent reviewer commit one
distinct decision digest per opportunity in `boundary.blind.json`, including
unknowns and inapplicable branches. Preserve every other field. The custodian
must authenticate that file's exact digest and bind both digests as
`inventory_sha256` and `decisions_sha256` on the same live authorization.

```python
result = review_continuity(store, **access, decisions=private_decisions_path, repo=local_git_path)
```

Pass paths as `Path` objects. Keep decisions outside both checkouts.
The result is private `boundary.json` bytes. Its source matches, witnessed
predicates and gaps are separate. A changed reviewed member needs fresh
source review. Even with a complete Git inventory, incomplete v4 module
evidence cannot qualify as evaluator input. Keep all output under the
original retention limit. No output grants approval, counts toward blind
calibration or holdout, establishes deployment identity or issues a PDF.
