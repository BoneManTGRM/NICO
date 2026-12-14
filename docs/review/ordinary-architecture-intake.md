# Independent Architecture review intake

Ordinary currently withholds Architecture and Delivery Capacity. The existing
[function policy](architecture-policy-conformance-v1.md) measures a narrower
question. Complexity, source coverage (including 99%), a clean scanner result
and workflow activity cannot establish a calibrated Architecture grade.

## Evidence still needed

1. The independent rubric owner supplies a versioned rubric, supported scope,
   rule definitions, eligible opportunity inventory, treatment of missing data
   and exclusions, proposed mapping to a grade, and acceptance criteria fixed
   before examining holdout results.
2. The independent reference reviewer enumerates cases and opportunities
   without using candidate predictions to select them. Record the exact
   repository, commit and tree for every case, including compliant examples and
   breaches. A separate adjudicator resolves disagreements, documents unknowns
   and justifies each exclusion. Retain the independent records and reasons.
3. The evaluation owner supplies the calibration results and the prespecified
   holdout protocol. Freeze the candidate, mapping and thresholds before opening
   the holdout. Supply results on the untouched cases, including all omissions.
   An independent reviewer must check for related or copied cases across splits,
   representativeness and adequate denominators for each rule and supported
   population. Different Git identifiers alone cannot establish independence.
4. An independent approval authority verifies the identities, custody, artifact
   hashes, partitions, counts and criteria and records its decision against the
   exact packet digest. A decision document can record rejection. Only an
   authenticated, accepted decision from the authorized owner could support a
   future scoring integration. No such approval or integration is supplied here.

## Preparing a private review packet

Use a private working directory outside the repository for the JSON. Run the
following from the project root with an unused destination.

```sh
python scripts/ordinary_architecture_intake.py --template > /private/path/packet.json
python scripts/ordinary_architecture_intake.py --check /private/path/packet.json
```

Enter lowercase SHA-256 digests for external evidence documents and full Git
commit and tree IDs. Keep the originals available to reviewers. Each case
belongs to one partition. Use a stable opportunity ID within its case and the
corresponding rubric rule. For every opportunity record the initial independent
`reference`, final `adjudicated` outcome and candidate `observed` result. Labels
are `violation`, `conforming` or `unknown`. Only the reference and adjudication
can use `excluded`. Record a reason for changed labels, exclusions and unknowns.
An omitted prediction must be recorded as `unknown`, never silently dropped.

Check the packet before seeking approval. The tool prints the digest of the
evidence excluding the entire `approval` object. It uses Python JSON with
sorted keys, compact separators and ASCII escaping, preserving array order.
The decision document must cite that digest. Record the authority, the cited
digest and the document digest in `approval`, then check again. Exit 1 indicates
input issues, exit 2 indicates a command or input file error. Exit 0 only means
the structural checks found no issues. The command never authenticates a
signer, approves evidence, creates a score or enables publication.

Counts are separate for calibration and holdout. A reference breach called
conforming is both a false pass and a missed violation. Abstaining on a breach
also misses it. An unknown reference called conforming is an unsupported pass.
Abstentions include unknown observations on unknown references. Exclusions
are counted separately. These totals overlap and must not be summed as a
denominator. The independent reference inventory must be checked for omitted
opportunities outside the submitted rows.

## Delivery and publication

Delivery requires an accepted Architecture decision for the same run and exact
Git tree as complete, verified workflow configuration. The existing weights
remain 60% Architecture and 40% immutable workflow automation. The GitHub
snapshot collector binds the captured workflow inventory and controls to the
original file identities. A missing binding, partial inventory or unknown
control leaves that input unverified. This check leaves the separate CI
assessment intact. Other provider records without equivalent proof and older
unbound observations cannot establish Delivery eligibility.

Only a separately authorized run with seven supported scores and matching
sealed English and Mexican Spanish final PDFs establishes 7/7.
