# Release verification: SNX-43, SNX-44, SNX-46 and SNX-47

**Assessment date:** 2026-12-09  
**Candidate inspected:** `7af32f4` (`main`, 2026-12-09)  
**Outcome:** **NO-GO / verification incomplete.** Repository review was possible, but this environment cannot run the stack or its test suites and has no configured live deployment or Google credentials. No test, integration, recovery, performance, or deployment result is claimed below.

This report separates source inspection from execution evidence. A checked-in test or mock demonstrates an intended check; it does not establish that the check passed against this release candidate.

## SNX-43 — Phase 1 acceptance

The current release boundary in `docs/implementation_roadmap.md` supersedes the older Jira description's reference to FR-11: Facebook ingestion is out of scope by the Product Owner's November 28 decision. FR-22 (Google Calendar bookings) was added to Phase 1 on November 28. The acceptance run must therefore cover FR-01–FR-10 and FR-19–FR-22, plus applicable NFRs; report Facebook separately as out of scope.

| Acceptance area | Repository evidence | Candidate result |
|---|---|---|
| Gmail API ingestion with synthetic messages | SNX-21 evidence and Google Workspace master/connector tests are documented in `docs/spikes/SNX-21-gmail-oauth-findings.md` and `data-ingestion/google-workspace/README.md`. | **Not verified here.** No Google OAuth files or real synthetic mailbox run was available. A mock run cannot satisfy this criterion. |
| Calendar booking ingestion | Calendar connector and contract tests exist; see `docs/contracts/google-calendar-v1.md` and the Google Workspace test instructions. | **Not verified here.** No live Calendar account run was available. |
| Both workbook adapters, import/export, and manual clinic | Synthetic import workbook, API/frontend tests and the workbook contract are present. | **Not verified here.** Runtime suites and the upload/download workflow were not run. The private client workbook was not inspected or copied. |
| FR-21 inquiry confirmation and row editing | Contracts and API/UI regression tests describe unknown-name inquiries, email-to-ask, versioned edits and clinic confirmation evidence. | **Not verified here.** No integrated API/storage/UI run was possible. |
| Bronze provenance, dbt reconciliation, authorization, due list and history | Ownership and projection rules are documented in `docs/database.md`; API protection and dbt tests exist. | **Not verified here.** No PostgreSQL or Airflow service was running. |
| Phase 2 readiness | Roadmap records Google Phase 2 separately and Facebook/Viber as out of scope; S3 is excluded from SNX-67. | Readiness is **not established** by this assessment; it does not affect the Phase 1 NO-GO. |

## SNX-44 — frozen-release regression

The repository contains API, frontend, dbt, Airflow, Google Workspace master, mock-server and contract suites for regression scenarios. They include replay, partial failure, calendar versioning, inquiry history, import decisions and related cases. The CI workflow in `.github/workflows/ci.yml` defines the required frontend, backend, Airflow, dbt and Google Workspace checks.

**Execution result: blocked before test execution.** The Docker CLI is installed, but it cannot connect to the Docker Desktop Linux engine. `npm` and `python`/`pytest` are unavailable in this shell, and `web/node_modules` is absent. As a result, there are no pass/fail counts, observed defects, or verified fixes to report. No defects were invented.

After the engine and runtimes are available, run the exact CI checks from `.github/workflows/ci.yml`. The project README's `docker compose run --rm api pytest` and the connector test commands in `data-ingestion/google-workspace/README.md` are additional documented entry points. Record the tested SHA, command, exit status, and any observed failure before clearing this gate.

## SNX-46 — access, recovery and performance

| Check | Existing guard/evidence | Candidate result |
|---|---|---|
| Missing, expired, revoked or deactivated session; protected routes | `docs/authentication.md`, `api/tests/test_auth.py`, `api/tests/test_api_protection.py` | **Not run.** No DB-backed API test environment. |
| Upload validation and injection/XSS handling | Import validation and web/API test suites; authenticated routes are covered by the API operation guard. | **Not run.** No test runtime. |
| Source authentication and secret redaction | Google master bearer-token boundary and redacted pipeline error rules are documented in the connector and data-platform docs. | **Not verified against a running deployment.** No secrets were read. |
| Provider/DB/worker failure, checkpoint replay and restore | Mock fault injection and replay tests are present. `docs/database.md` explains schema ownership and migrations. | **Not run.** No database, worker, backup, or restore environment was available. |
| Performance | The Jira ticket says the workload and targets must be agreed before freeze; no approved workload/latency target was found in the reviewed release docs. | **Not measurable/gradable.** Do not claim performance acceptance until the team records a workload and target, then measures the frozen build. |

No unauthorized-access, recovery, or performance claim is made from static inspection alone.

## SNX-47 — deployment, runbook and demo

`docs/demo-runbook.md` documents the synthetic demo bootstrap, login, current demo flow, failure demonstration and recovery. It covers the richer SNX-67 demo, including Phase 2 material; present those sections only if those features are actually in the candidate and working. `docs/spikes/SNX-25-shared-test-hosting.md` records that the shared-host decision/deployment evidence was pending when written.

**Deployment result: not verified.** No `.env`, Docker engine, deployed URL, or reachable shared demo environment was available. Startup, health, migration state, HTTPS/session behavior, external port exposure, credentials, rollback, and another teammate's reproduction were not tested. The local Compose demo is a contingency, not evidence of a deployed environment.

For the next verification session, use synthetic data and a non-production environment:

1. Select and identify the demo host and owner; provision secrets directly on that host. Never put credentials or client rows in this repository or evidence report.
2. Follow `docs/demo-runbook.md` to bootstrap the synthetic demo; use `docs/database.md` for migration checks. Do not reset a database with `docker compose down -v` unless its volume is deliberately disposable.
3. From two team networks, verify HTTPS dashboard login and lead loading, `GET /health`, and a successful synthetic Gmail sync plus silver publication. Confirm Postgres and Airflow are not publicly reachable; access the Airflow UI only through the approved private path.
4. Rehearse login → Gmail ingestion → two-sheet import/export → Add clinic → follow-up/history. Label mocks, recordings, and simulated steps clearly. Capture redacted screenshots or logs and identify the exact build SHA.
5. Exercise the documented recovery path and record startup, health, migration, rollback and operator failure results. If hosting is unavailable, record a release NO-GO and demonstrate only the labeled local Compose contingency.

## Environment observed

- Checkout was clean at inspection start on `main`; assessment target was commit `7af32f4`.
- `.env` was absent; no OAuth/token files were used.
- `docker --version` and `docker compose version` returned versions, but `docker info` failed because the Docker Desktop Linux engine pipe was unavailable.
- `node --version` returned `v24.22.1`; `npm` was not found. `web/node_modules` was absent.
- Invoking `python` resolved to an inaccessible WindowsApps alias; `python -m pytest --version` could not run.
- No commands modified a database, started a deployment, contacted a provider, or exercised live user data.

## Exit decision

**Phase 1 acceptance: NO-GO pending execution evidence. Release regression: incomplete. Security/recovery/performance: incomplete. Deployment/demo: not verified.** This is an evidence-based gate decision for this assessment environment, not a claim that the application is defective. Re-run the documented checks on an equipped machine and amend this report with actual results before marking these Jira tasks complete.
