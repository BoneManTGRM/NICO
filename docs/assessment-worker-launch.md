# Dedicated assessment worker launch

The protected-main workflow `.github/workflows/assessment-worker.yml` consumes one
already-authorized durable job. Its sole dispatch input is `job_id`. Public intake
cannot choose commands, an image, a backend, a contract or worker credentials.
Production profile selection requires separate release approval.

## Full-project C/C++ release evidence

The lean analyzer’s boundary controls and package-token pull establish evidence
only for that image. The requester CTest profile requires a full-project image
and three distinct successful workflow runs on the same NICO main commit and
Git tree. Each run must be on its first attempt.

1. `cpp-full-project-release.yml` checks the approved NICO commit and Git tree.
   Its default `owned-controls` scope produces control evidence only. Only the
   separately authorized `full-benchmark` scope on main can retain a release
   handoff. The handoff contains the exact Docker archive, same-image controls,
   frozen collection and target findings. Qualification has no registry write access.
2. `cpp-full-project-publication.yml` requires separate approval on that same main
   commit and tree. It checks the successful qualification run, immutable Actions
   artifact ID, digest of the downloaded ZIP and digest of `handoff.json`.
   It reserves the publication before promoting the verified archive. An uncertain
   push requires reconciliation before any further registry action.
3. `cpp-full-project-retrieval.yml` independently verifies the original qualification
   run and handoff while the seven-day artifact is still available. It also checks
   the successful publication run, its separate artifact ID, the publication ZIP
   digest and the digest of `publication.json`. It pulls the manifest by digest
   on a clean daemon and verifies the Docker config ID. The release owner checks the retrieval run
   and retained `verification.json`. A package-token pull proves access in that
   mode only. The receipt keeps `production_qualified=false` pending deployment
   decisions.

## Job execution

The workflow obtains GitHub OIDC directly for the existing per-job worker audience.
The backend requires the dedicated workflow path, GitHub-hosted execution, main,
and both signed release SHAs to match the serving backend. No operator session or
production-proof credential is used. If main advances beyond the serving release,
the claim fails; changing the workflow ref does not repair release alignment.

After claiming, the launcher pulls a repository-owned GHCR image by immutable
manifest reference and checks its Docker config ID against the frozen job contract.
For requester CTest jobs, the launcher first compares the NICO checkout commit,
Git tree and configured manifest with the frozen release. The assessed repository
has its own commit and tree, checked separately during source acquisition.
The dedicated job explicitly supplies its short-lived package-read token for private
image retrieval. The launcher removes it from the process environment before claiming,
uses it only for image provisioning, removes the temporary Docker configuration, and
clears its reference before source acquisition. No registry token is sent to the backend
or injected into assessed-code containers.
It then fetches the exact anonymous GitHub commit/tree and selected original bytes.
Redirects, ambient credentials, truncated trees, unsupported file types, oversized
inputs, LFS pointers and content substitutions fail before assessed-code execution.
This adapter establishes HTTPS membership and frozen SHA256 correspondence; it
does not claim local Git-object verification or whole-project coverage. Other source
providers require their own adapters. Existing isolated execution limits remain in
effect. Scheduling and provisioning consume the original enqueue deadline.

The typed `provisioning` member is included in the immutable native receipt. The
backend validates its job revision, population, sizes and image binding, retains the
original receipt in PostgreSQL, and projects the attestation under worker provenance.
Existing receipts without this member retain their prior bytes and semantics.

The backend dispatcher uses configured GitHub App authentication when present,
requesting an installation token restricted to the NICO repository and Actions write.
When no App configuration exists, it can use the existing `NICO_GITHUB_TOKEN` after
verifying the destination repository's numeric ID and name. The server-token mode
does not downscope that token or prove Actions permission; GitHub must accept the
fixed workflow/main/job-ID request. The chosen mode is retained before submission.
No operator credential or ambient `GITHUB_TOKEN` is used. An App failure never falls
back to another credential. A durable reservation precedes HTTP.
`accepted` means GitHub accepted submission, not that execution completed. `unknown`
and abandoned `pending` reservations require provider reconciliation; repeated intake
never resubmits them automatically. A rejection is terminal for an unclaimed job.
Late dispatch responses cannot replace an active lease or a completed receipt.

## Protected settings

Activation requires a qualified, available image and profile mapping, actual
protected-main OIDC evidence on the serving release, and existing dispatch permission
on this repository. Do not grant new permissions merely because a credential is
present.

| Location | Configuration |
| --- | --- |
| GitHub repository variables | `NICO_PRODUCTION_BACKEND_URL`, `NICO_ASSESSMENT_WORKER_IMAGE` as `ghcr.io/<owner>/<repo>/assessment-cppcheck@sha256:<manifest>` |
| Backend | Existing App configuration or `NICO_GITHUB_TOKEN`; `NICO_ASSESSMENT_WORKER_REPOSITORY_ID`; optional repository name override |
| Backend activation | `NICO_ASSESSMENT_WORKER_DISPATCH_ENABLED=1` only after qualification and release alignment |

For the requester CTest profile, the GitHub image variable must equal
`image_manifest` from the verified full-project receipt. The backend also
requires the following protected values from the approved release.

| Backend setting | Required value |
| --- | --- |
| `NICO_CPP_CONFIGURE_FIRST_ENABLED` | `requester-ctest-v1` after activation approval |
| `NICO_CPP_CONFIGURE_FIRST_QUALIFIED_RELEASE` | NICO commit matching both `source_sha` and the running service release |
| `NICO_CPP_CONFIGURE_FIRST_QUALIFIED_TREE_SHA` | NICO Git tree `source_tree_sha` |
| `NICO_CPP_CONFIGURE_FIRST_QUALIFICATION_RUN_ID` | Decimal ID of the successful qualification run |
| `NICO_CPP_CONFIGURE_FIRST_QUALIFICATION_ARTIFACT_SHA256` | 64 lowercase hex digits for the qualification handoff ZIP |
| `NICO_CPP_CONFIGURE_FIRST_IMAGE_CONFIG_ID` | Docker `image_config_id` including its `sha256:` prefix |
| `NICO_CPP_CONFIGURE_FIRST_RETRIEVAL_JSON` | Canonical contents of the retained `verification.json` |
| `NICO_CPP_CONFIGURE_FIRST_RETRIEVAL_SHA256` | Independently verified SHA-256 of that file including its final LF, in lowercase hex |

The frozen job includes the receipt digest, binding it to all three workflow
runs and both artifact IDs and digests. Changing the protected values
cannot transfer an existing request to another release. Readiness checks cover
configuration only. Live assessment, report activation and requester access each
retain their own approval and evidence requirements.
