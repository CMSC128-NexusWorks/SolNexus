# SolNexus

A unified lead and client communication pipeline for SolTech EMR. SolNexus brings lead conversations from email, Facebook Messenger and Viber into one searchable system, so the team can track follow-ups and client history without a manually maintained spreadsheet.

Built by the NexusWorks team for CMSC 128/129.

## Goals

- Centralize lead and interaction data from multiple communication channels.
- Show which leads need follow-up today.
- Provide a searchable history of all leads and conversations.
- Automate ingestion, transformation and pipeline monitoring.
- Support future analytics and AI-assisted lead classification.

## Roadmap

### Phase 1: minimum finished product for this semester

- Automated Gmail ingestion with real synthetic API evidence.
- Upload of both sheets of the existing SolTech lead spreadsheet through separate format adapters, and download of the current lead list. Spreadsheet rows are clinic/lead records, not conversation exports.
- Manual clinic creation before any message arrives, plus basic in-app status and next-action-date correction.
- PostgreSQL bronze storage and dbt silver models for leads and interactions.
- Airflow orchestration with retries.
- FastAPI backend and React dashboard.
- Authentication for SolTech staff.

### Phase 2: expansion only after Phase 1 acceptance, as capacity allows

- Automated Facebook Page ingestion after an access and review-path decision, and Viber bot ingestion subject to access and conversation coverage.
- LLM-based extraction of lead status, next actions and urgency.
- Amazon S3 raw data lake and dbt gold analytics models.
- Conversion funnel and response-time reporting.
- Pipeline failure alerts, and optional finance tracking and daily digest features.

Sprint targets and ticket mapping are in the [implementation roadmap](docs/implementation_roadmap.md).

## Architecture

The pipeline follows a bronze/silver/gold (medallion) architecture. The diagram shows the full target system, including Phase 2 and stretch components.

```mermaid
flowchart LR
    subgraph EXTRACT["Extraction"]
        E1["Gmail API"]
        E2["Facebook Graph API"]
        E3["Viber Bot/REST API"]
        E4["AWS Cost Explorer API\n(stretch)"]
    end

    subgraph ORCH["Orchestration (Airflow)"]
        DAG1["ingest_* DAGs\n(per source, scheduled)"]
        DAG2["extract_and_classify DAG"]
        DAG3["transform_silver_to_gold DAG"]
        ALERT["on_failure_callback\n→ team notification"]
    end

    subgraph BRONZE_L["Bronze / Raw Layer"]
        S3["Amazon S3\n(raw conversation objects)"]
        RAWPG["PostgreSQL\nraw_messages"]
    end

    subgraph LLM_L["Intelligence Layer"]
        LLM["LLM Extraction & Classification\n(status, next action, urgency)"]
    end

    subgraph SILVER_L["Silver Layer (dbt)"]
        LEADS["leads"]
        INTER["interactions"]
    end

    subgraph GOLD_L["Gold Layer (dbt)"]
        FUNNEL["conversion_funnel\n(contacted → proposal →\ndemo → closed)"]
        RESPTIME["response_time_metrics"]
    end

    subgraph FIN_L["Finance (stretch)"]
        FINVIEW["billing_summary"]
    end

    E1 --> DAG1
    E2 --> DAG1
    E3 --> DAG1
    E4 --> DAG1
    DAG1 --> S3
    DAG1 --> RAWPG
    DAG1 -- "failure" --> ALERT

    S3 --> DAG2
    RAWPG --> DAG2
    DAG2 --> LLM
    LLM --> LEADS
    LLM --> INTER

    LEADS --> DAG3
    INTER --> DAG3
    DAG3 --> FUNNEL
    DAG3 --> RESPTIME
    DAG3 -- "failure" --> ALERT

    E4 --> FINVIEW
```

The dashboard has two core views on one screen: **Due today** (leads to follow up today) above **All leads**.

See [System Architecture](docs/architecture.md) for details.

## Tech stack

| Layer | Tools |
|---|---|
| Frontend | React 19, TypeScript, Vite, Tailwind CSS, shadcn/ui |
| Backend | FastAPI (Python) |
| Data | PostgreSQL, dbt, Amazon S3 (Phase 2) |
| Pipeline | Apache Airflow |
| Integrations | Gmail API, Facebook Graph API, Viber API, AWS Cost Explorer |

## Getting started

### Prerequisites

- [Docker](https://docs.docker.com/get-docker/) with Docker Compose, to run the full stack
- [Node.js](https://nodejs.org/) 22 or later, only if you work on the frontend outside Docker

### Run the full stack

The Phase 1 scaffold runs as Docker Compose services: PostgreSQL, FastAPI, the React frontend, Apache Airflow (webserver and scheduler) and the Google Workspace master, which reads Gmail for Airflow. The master stops at startup with a report until its Google token and `.env` settings are in place; see [its README](data-ingestion/google-workspace/google-workspace-master-service/README.md#run-it). Everything else runs without it.

```bash
cp .env.example .env
docker compose up -d --build
docker compose run --rm --no-deps api alembic upgrade head
```

The last command creates or upgrades the database schema. Rerun it after pulling new migrations; see [Database schema and ownership](docs/database.md).

There is no sign-up page. Create a development staff account, using a synthetic email:

```bash
docker compose run --rm api python -m app.staff_account staff.one@example.test
```

See [Staff sign-in and sessions](docs/authentication.md) for session rules and cookie settings.

| Service | URL |
|---|---|
| React dashboard | http://localhost:5173 |
| FastAPI (`GET /health`) | http://localhost:8000/health |
| Airflow UI | http://localhost:8080 |
| Google Workspace master (`GET /api/health/ready`) | http://127.0.0.1:18100/api/health/ready |
| PostgreSQL | `localhost:5433` |

The default Airflow login is `admin` / `admin`; override it in `.env`.

To stop everything:

```bash
docker compose down        # keep data
docker compose down -v     # also delete the Postgres volume
```

After pulling changes to `web/package.json`, refresh the frontend's packages with `docker compose run --rm web npm install`.

### Frontend only (no Docker)

The frontend ships with a mock API, so you can build screens before the backend endpoints exist. Create `web/.env.local` containing `VITE_USE_MOCKS=true` (git-ignored), then:

```bash
cd web
npm install
npm run dev
```

See the [frontend README](web/README.md) for scripts and conventions.

## Project structure

```
.
├── web/              React dashboard for SolTech staff (see web/README.md)
├── api/              FastAPI backend the dashboard calls; Alembic migrations own every bronze/app table
├── data-ingestion/   Source connectors that write bronze (see data-ingestion/README.md)
│   └── google-workspace/   Gmail + Google Calendar: master service, mock server, contracts
├── data-platform/    Airflow DAGs and image (see data-platform/README.md)
│   └── dbt/          dbt project: silver models built from bronze and app
├── docker/           container init scripts (Postgres)
├── docs/             proposal, requirements, architecture, contracts, roadmap, wireframes
└── compose.yaml
```

## Contributing

- Work is tracked in Jira project **SNX**. Pick up a ticket, then branch from `main` as `<type>/snx-<number>-short-name` (`feat`, `fix`, `docs` or `chore`).
- Keep commits atomic: one logical change per commit, so each can be reviewed and reverted on its own.
- Write commits as [Conventional Commits](https://www.conventionalcommits.org/) with the ticket as scope, e.g. `feat(snx-54): add app shell`.
- Run the checks for the area you changed before opening a PR; see [Automated checks](#automated-checks) for the commands. CI runs the same ones.
- Open a PR into `main`. It needs one approval from someone other than the last pusher, and the **Frontend**, **Backend** and **Airflow** CI checks must pass. **Google Workspace** runs on every PR too and is meant to become required once branch protection is updated; until then a red Google Workspace job does not block the merge, so check it yourself.
- Use synthetic data only in fixtures, mocks, tests and screenshots. Real client data stays in the git-ignored `leads-data/` folder.

AI coding agents read [`AGENTS.md`](AGENTS.md) for the same rules plus project context.

### Automated checks

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs four parallel jobs on every pull request into `main` (and on every push to `main`). **Frontend**, **Backend** and **Airflow** are required status checks, so a failing one blocks the merge; **Google Workspace** is meant to join them once branch protection is updated. CI needs no secrets and uses the same runtime versions as the Dockerfiles (Node 22, Python 3.12, Airflow 2.10.5, PostgreSQL 16).

| CI job | What it runs | Run the same checks locally |
|---|---|---|
| **Frontend** | `npm ci`, then `typecheck`, `lint`, `format:check`, `test` (vitest) and `build` (production Vite bundle) in `web/` | `cd web && npm ci && npm run typecheck && npm run lint && npm run format:check && npm run test && npm run build` |
| **Backend** | `pytest` in `api/`, against a PostgreSQL service container (it creates its own `solnexus_test` database) | `docker compose run --rm api pytest` |
| **Airflow** | `pytest` in `data-platform/`, inside the project's Airflow image: DAG import test, run status and silver publication, including Postgres-backed tests against a throwaway `solnexus_ingest_test` database migrated to head | `docker compose --profile test run --rm airflow-tests` (add the database steps in [data-platform/README.md](data-platform/README.md#tests) to include the Postgres-backed tests) |
| **Google Workspace** | Three tiers, against the same kind of throwaway database: the master's unit tests (Google faked in memory); the mock Google server's ruff and unit tests; contract tests against the mock (started from its image): the master's Gmail sync in-process, and the master's own image over HTTP | `docker compose --profile test run --rm google-workspace-master-tests`, then `google-workspace-mock-tests`, then `google-workspace-contract-tests` (set `SOLNEXUS_TEST_DATABASE_URL` as for the Airflow tests) |

- `npm run format:check` fails on unformatted files; fix them with `npm run format` in `web/`.
- Locally, the Airflow and Google Workspace tests that need Postgres skip unless `SOLNEXUS_TEST_DATABASE_URL` is set. CI sets it; to run them yourself, follow [data-platform/README.md](data-platform/README.md#tests).
- dbt models and tests are not run in CI yet.

## Documentation

- [SNX-21 Gmail OAuth findings and real synthetic API evidence](docs/spikes/SNX-21-gmail-oauth-findings.md) · [Docker probe runbook](api/spikes/README.md)
- [Project Proposal](docs/project_proposal.md)
- [Software Requirements](docs/software_requirements.md)
- [System Architecture](docs/architecture.md)
- [Implementation Roadmap](docs/implementation_roadmap.md)
- [Phase 1 Data and API Contract](docs/contracts/phase1-data-api-v1.md)
- [Database Schema and Ownership](docs/database.md)
- [Staff Sign-in and Sessions](docs/authentication.md)
- [Legacy Workbook Import](docs/workbook-import.md)
- [Wireframes](docs/wireframes)

## Team

JM Briz (Product Owner) · JP Salomeo (Scrum Master) · Luis Borbolla · Seth Caballero · Dan Guevara
