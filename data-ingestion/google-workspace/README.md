# Google Workspace connector (SNX-67)

Reads SolTech's Gmail and Google Calendar, read-only, and writes them to the `bronze` and `app` schemas.
SolTech bookings go from the web booking app to Calendly to Google Calendar, so calendar events next to
email give staff the full picture of every lead.

The layout follows the Glynac Google Workspace connector this design is modeled on: a master that talks to
Google, a mock of Google for local runs and tests, and the contracts between them.

| Folder | What it is | Status |
|---|---|---|
| [`google-workspace-master-service/`](google-workspace-master-service/README.md) | Talks to Google: fetch, parse, store to bronze, keep each source's sync cursor. Serves the scan API Airflow calls | Gmail and Calendar scans over HTTP (SNX-70, SNX-72); Gmail selection (SNX-77) |
| [`google-workspace-mock-server/`](google-workspace-mock-server/README.md) | A fake Gmail and Calendar API that behaves like Google (paths, shapes, errors, OAuth), seeded with synthetic data, with runtime controls and fault injection | Built (SNX-69) |
| `contracts/` | Machine-readable contracts. [`master-api.openapi.json`](contracts/master-api.openapi.json): the scan API, generated from the code and checked by a test | Scan API (SNX-70) |
| `contract-tests/` | Integration tests against the running mock and a throwaway Postgres: the master's code in-process, and its image over HTTP | Gmail, Gmail selection and Calendar covered (SNX-69, SNX-70, SNX-72, SNX-77) |

## How it fits the rest of SolNexus

```
Google (or the mock) ──▶ master service ──▶ Postgres bronze.* / app.*  ──▶ dbt silver ──▶ API ──▶ dashboard
                              ▲
                  Airflow starts and watches scans
```

**Adopted from the Glynac design:** a separate master per provider, a mock server for credential-free tests,
contract tests, page-by-page fetch → parse → store with the cursor saved only after the last page, and one
shared Google API layer (auth, retries, error classes) under every Google product.

**Left out, on purpose:**

- *The core / coordinator service.* SolNexus has one client and no scan coordinator. Airflow plays that role.
- *Kafka and Flink.* At SolTech's volume the master writes bronze directly, in one transaction per page.
- *A separate database for the master.* SolNexus keeps one Postgres. Every table, including the master's,
  is created by the backend's Alembic migrations ([docs/database.md](../../docs/database.md)).
- *PII masking.* SolTech staff are the data owners and read the real conversations. Logs still never carry
  addresses or content.

## How Airflow and the master talk

Over HTTP only, through the [scan API](google-workspace-master-service/README.md#scan-api). Airflow's
`ingest_email` starts a scan, polls it, and acts on the result: retry later, or fail at once when a person must
act. Airflow holds only the master's address and API token; the Google token never leaves the master.

Until SNX-70 the DAG imported the master's `services` package through a read-only mount. That bridge let the
connector move out of Airflow first and gain its API later (the strangler pattern); it is gone now.

## Run the master

```bash
docker compose up -d google-workspace-master    # http://127.0.0.1:18100/api/health/ready
```

What it needs (token file, `.env` settings), its configuration and troubleshooting:
[the master's README](google-workspace-master-service/README.md).

## Run the mock Google server

```bash
docker compose --profile mock up -d google-workspace-mock    # fake Gmail + Calendar on http://127.0.0.1:18090
```

How to point a client at it, its controls and fault recipes: [the mock's README](google-workspace-mock-server/README.md).

## Tests

Three tiers, from fastest to most complete:

```bash
docker compose --profile test run --rm google-workspace-master-tests      # master unit tests (Google faked in memory)
docker compose --profile test run --rm google-workspace-mock-tests        # mock lint + unit tests (no network, no DB)
docker compose --profile test run --rm google-workspace-contract-tests    # the master (in-process and its image) against the mock
```

The Postgres-backed tests use the same throwaway `solnexus_ingest_test` database as the Airflow tests; see
[data-platform/README.md](../../data-platform/README.md#tests) for creating it, and set `SOLNEXUS_TEST_DATABASE_URL`.
CI runs all three in the **Google Workspace** job.
