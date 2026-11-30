# NICO Operations Readiness

NICO distinguishes **liveness** from **operational readiness**.

- `/health` confirms the API process is reachable and can return a basic response.
- `/operations/readiness` evaluates whether the hosted system has the minimum semantic controls required for trusted operation.

A reachable service may still be operationally blocked.

## Readiness states

- `ready`: every required operational check passed.
- `degraded`: required controls passed, but one or more advisory checks need attention.
- `blocked`: one or more required controls failed or could not be verified.

## Required checks

The readiness contract evaluates:

1. Deployed commit identity is available.
2. Deployed commit matches the expected build marker when a hard-pinned marker exists.
3. Report truth guard is active.
4. Hosted storage is durable.
5. Scanner execution is enabled.
6. Runtime configuration loaded successfully.
7. Required workflow routes are registered.

Advisory checks include operator admin-write configuration and GitHub metadata confidence. Advisory failures do not create a false ready state; they produce a degraded state and remain visible.

## Terminal check

After every production deployment or environment change, run:

```bash
python scripts/check_operations_readiness.py https://YOUR-NICO-API-HOST
```

The command exits:

- `0` when the readiness endpoint reports `ready`;
- `1` when it reports `degraded` or `blocked`;
- `2` when the base URL is missing or invalid.

Use `--allow-degraded` only for an explicitly approved diagnostic window:

```bash
python scripts/check_operations_readiness.py https://YOUR-NICO-API-HOST --allow-degraded
```

This does not authorize client delivery and does not override evidence or human-review gates.

## Deployment gate

Do not treat a deployment as operationally complete until all of the following are true:

- NICO CI passes.
- Node.js CI passes.
- CodeQL passes.
- Audit Evidence passes.
- Security Audit Evidence passes.
- Vercel deployment succeeds.
- Railway deployment succeeds.
- `/operations/readiness` reports `ready`.
- A post-deployment smoke check passes.

## Failure handling

When readiness is blocked:

1. Read `blockers` and the failed check records.
2. Fix the underlying environment, deployment, storage, truth-guard, scanner, or route defect.
3. Redeploy if the deployed commit or runtime code is stale.
4. Re-run the readiness checker.
5. Do not generate or deliver a client-facing report from a blocked deployment.

Readiness success proves operational prerequisites only. It does not prove a repository is clean, a scanner finding is resolved, or a report is approved for delivery.

## Ordinary requester PDF issuance

NICO’s backend discovers eligible terminal requester runs and issues private English and Mexican Spanish PDFs under a separate operator delegation. The backend checks the accepted run, three explicit review-work counts, both retained editions and their exact digests and certificate fields. The requester page can read only an active edition.

After rollout approval, provision the report tables through the existing migration connection using the SQL emitted by `python -m scripts.requester_report_schema`. Commission the NICO backend with `NICO_REQUESTER_AUTOMATED_ISSUANCE_ENABLED=1` and set `NICO_REQUESTER_ISSUER_POLICY_FILE` to an absolute path in private operator-controlled configuration. The issuer runs inside NICO’s backend lifecycle and receives its authority from the private delegation and an in-process capability. It uses no service password or external worker.

Both policy versions require numeric `recipient_actor_id`, `app_id`, `installation_id`, and `repository_id`. For a single commit, use `policy: ordinary-zero-review-en-es-MX-v1` and supply its exact 40-character `commit_sha`. To delegate the same actor and installation for future accepted commits in that repository, use `policy: ordinary-zero-review-en-es-MX-v2` and `commit_source: accepted_request`. NICO obtains the exact commit for each run from its accepted reservation and verifies it against the run and both retained certificates.

For a one-commit ordinary rollout, also set `NICO_REQUESTER_REQUIRE_PINNED_ADMISSION=1` on the backend. The requester routes require the exact v1 delegation at startup and recheck it on admission and private recovery. Removing or replacing the policy withdraws access under that process's original scope. A newly commissioned scope takes effect after a restart.

The issuer checks its delegation again inside the activation transaction. A missing, changed or invalid delegation prevents publication under that scope. A restart can resume a prepared pair even when the requester has closed the page. Revoked grants stay closed. The separate human-reviewed Comprehensive process keeps its existing approval path.

### Private sign-in and iPhone download test

Use the dedicated `scripts.requester_pilot:create_app` factory for a real GitHub sign-in test with inert jobs. Its only output is a one-page test receipt in each language. The usual NICO issuer must authorize and verify both PDFs before either appears on the requester's page.

1. Use an isolated backend and database. The factory reads only `NICO_REQUESTER_PILOT_DATABASE_URL`. The database, schema and restricted login are named `nico_requester_pilot`. Provision the ordinary run, reservation, prefill, OAuth state and report tables with a separate migration role. The runtime needs access to those tables and cannot own them, create objects or access another application schema. Verify retention on the isolated target before setting the existing retention flag.
2. Bind the requester App client secret directly in the backend's approved secret store. Configure the existing requester origin, exact callback, client ID, App ID, terms revision, prefill, handoff and automated issuance settings. Mount the private issuer policy file. For the single-repository rehearsal, use the v1 policy and the full verified default-branch commit. Its scope must match the authorized actor, GitHub App, selected installation and immutable repository ID.
3. Override the private service start command with `uvicorn scripts.requester_pilot:create_app --factory --host 0.0.0.0 --port "${PORT:-8000}" --no-access-log` with `NICO_REQUESTER_PILOT_ONLY=1`. Use the same flag when building and serving the separate requester frontend, enable its requester entry and handoff, and point its backend origin at the isolated service. Disable recording of callback query strings and authorization headers across the ingress and application. Test the configuration privately before attaching the registered callback.
4. Route just the two requester pages (`/requester/assessment`, `/es/requester/assessment`), the seven steps under `/requester/self-serve/` (`sign-in`, `callback`, `prefill`, `accept`, `recover`, `progress`, `download`), and `/requester/pilot-assets/_next/static/` on the registered origin to the private frontend. Use the existing private ingress's participant restriction on this entire route set, including the returning callback. Verify unauthenticated access is denied and that the participant can return from GitHub with the same browser session. Route the asset prefix as a subtree. The frontend calls the private backend under `/internal/requester-pilot/self-serve/`. The background issuer is in-process. Keep broader assessment routing on its existing deployment.
5. On a physical iPhone, sign in, accept the single test request, background Safari, reopen the page and verify the same run and both one-page receipts. Revoke the test account's access and confirm further reads are denied. Removing the private routes and delegation closes the test. Review or remove its isolated data under the existing retention policy before any ordinary rollout.
