<div align="center">

<img src="web/public/solnexus-mark.svg" alt="SolNexus logo" width="96" />

# SolNexus

**Every lead conversation from Gmail and Calendly in one place: a medallion data pipeline from a team inbox to an AI-assisted sales dashboard.**

[![CI](https://github.com/CMSC128-NexusWorks/SolNexus/actions/workflows/ci.yml/badge.svg)](https://github.com/CMSC128-NexusWorks/SolNexus/actions/workflows/ci.yml)
![React](https://img.shields.io/badge/React_19-20232A?logo=react&logoColor=61DAFB)
![TypeScript](https://img.shields.io/badge/TypeScript-3178C6?logo=typescript&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL_16-4169E1?logo=postgresql&logoColor=white)
![dbt](https://img.shields.io/badge/dbt-FF694B?logo=dbt&logoColor=white)
![Apache Airflow](https://img.shields.io/badge/Airflow_2.10-017CEE?logo=apacheairflow&logoColor=white)
![Docker](https://img.shields.io/badge/Docker_Compose-2496ED?logo=docker&logoColor=white)

[Screenshots](#screenshots) · [Architecture](#architecture) · [Engineering highlights](#engineering-highlights) · [Quick start](#quick-start) · [Docs](#documentation)

<img src="docs/assets/screenshots/analytics.png" alt="SolNexus analytics: KPI tiles, conversion funnel, speed-to-lead and weekly reply-time trend" width="100%" />

<sub>All screenshots use invented clinics and synthetic data.</sub>

</div>

---

## The problem

**SolTech EMR** sells clinic software in the Philippines. Its leads lived in a hand-maintained spreadsheet and two inboxes. Replies were slow, demo bookings from Calendly never reached the spreadsheet, and email inquiries went quiet without anyone noticing.

**SolNexus** fixes that. It reads SolTech's Gmail and Google Calendar automatically, links every message and booking to the right clinic, and gives the two SolTech staff members one dashboard:

- 📞 **Clinics to call today.** Due follow-ups, overdue leads, and suggested next steps based on who wrote last and what is booked.
- 🧠 **AI conversation summaries.** Concerns, pain points, urgency and a suggested next step for every thread, clearly labeled as unverified suggestions.
- 📈 **Sales analytics.** Conversion funnel, speed-to-lead vs. win rate, reply time against a business-hours target, loss reasons, and when customers write.
- 📥 **Spreadsheet migration.** The legacy workbook imports idempotently, and possible duplicates are held for staff review instead of being merged.

Built by **NexusWorks**, a five-person student team, for CMSC 128/129 (Software Engineering 1 & 2) with a real client.

## Screenshots

<table>
  <tr>
    <td width="50%"><img src="docs/assets/screenshots/dashboard.png" alt="Clinics to call today: due follow-ups and suggested next steps" /></td>
    <td width="50%"><img src="docs/assets/screenshots/lead-details.png" alt="Lead details dialog with AI summary and Calendly meetings" /></td>
  </tr>
  <tr>
    <td align="center"><b>Daily worklist.</b> What is due, what is overdue, and rule-based follow-up suggestions.</td>
    <td align="center"><b>Lead details.</b> AI summary with model provenance, plus every Calendly booking, reschedule and cancellation.</td>
  </tr>
  <tr>
    <td colspan="2"><img src="docs/assets/screenshots/analytics-insights.png" alt="Why we lose deals, AI-found objections and inbound-message heatmap" /></td>
  </tr>
  <tr>
    <td colspan="2" align="center"><b>Insights from gold models.</b> Recorded loss reasons next to the objections the AI found in conversations, and an inbound heatmap by weekday and hour.</td>
  </tr>
</table>

## Architecture

SolNexus follows a **bronze → silver → gold (medallion)** design. One service talks to Google, Airflow decides *when* things run, dbt decides *what* the data means, and the API serves only published, tested models.

```mermaid
flowchart LR
    subgraph SRC["☁️ Google Workspace"]
        GMAIL["📧 Gmail"]
        GCAL["📅 Google Calendar<br/>(Calendly bookings)"]
    end

    MASTER["🔐 Google Workspace master<br/>scan API · only holder of the OAuth token"]

    subgraph ORCH["🌀 Airflow (data-aware scheduling)"]
        INGEST["ingest_email · ingest_calendar<br/>hourly, retries with backoff"]
        SILVERDAG["transform_bronze_to_silver<br/>dbt build + tests → atomic swap"]
        ENRICH["enrich_conversations<br/>LLM summaries"]
        GOLDDAG["transform_silver_to_gold"]
    end

    subgraph PG["🐘 PostgreSQL"]
        BRONZE[("bronze<br/>append-only evidence")]
        APPDB[("app<br/>clinics · identities · audit")]
        SILVER[("silver<br/>leads · interactions · meetings")]
        GOLD[("gold<br/>funnel · reply times · risk")]
    end

    LLM["✨ Gemini"]
    API["⚡ FastAPI<br/>staff sign-in"]
    DASH["🖥️ React dashboard"]
    ALERT["🚨 Failure alert email"]

    GMAIL --> MASTER
    GCAL --> MASTER
    INGEST -- "start + poll scan" --> MASTER
    MASTER --> BRONZE
    MASTER --> APPDB
    BRONZE --> SILVERDAG
    APPDB --> SILVERDAG
    SILVERDAG --> SILVER
    SILVER --> ENRICH
    ENRICH <--> LLM
    SILVER --> GOLDDAG
    GOLDDAG --> GOLD
    SILVER --> API
    GOLD --> API
    API <--> APPDB
    API --> DASH
    ORCH -.->|after the last retry| ALERT

    classDef store fill:#eef4ff,stroke:#2b6cb0,color:#1a365d
    classDef svc fill:#fff4ec,stroke:#c05621,color:#7b341e
    class BRONZE,APPDB,SILVER,GOLD store
    class MASTER,API,DASH svc
```

<details>
<summary><b>The life of one email, step by step</b></summary>

```mermaid
sequenceDiagram
    autonumber
    participant AF as Airflow
    participant M as Google Workspace master
    participant G as Gmail API
    participant PG as PostgreSQL
    participant D as dbt
    participant UI as Dashboard

    AF->>M: POST scan (hourly, bearer token)
    M->>G: read changes since the stored checkpoint
    G-->>M: new messages
    M->>PG: bronze rows + identity resolution in ONE transaction
    AF->>M: poll until the scan finishes
    AF-->>AF: GMAIL_BRONZE dataset event
    AF->>D: dbt build into silver_build
    D->>PG: models + data tests
    AF->>PG: swap silver_build → silver (atomic)
    AF-->>AF: SILVER_PUBLISHED → enrichment and gold DAGs
    UI->>PG: (via FastAPI) read published silver and gold
```
</details>

| Layer | Schema | What lives there | Who writes it |
|---|---|---|---|
| Evidence | `bronze` | Raw Gmail messages and calendar events, append-only | Google Workspace master |
| Operational truth | `app` | Clinics, staff-confirmed identities, status history, sync checkpoints, run status | Master, API (staff edits) |
| Clean model | `silver` | One row per lead, interaction and meeting | dbt, published by atomic swap |
| AI layer | `enrichment` | Every LLM extraction attempt, append-only, with model and prompt version | `enrich_conversations` |
| Analytics | `gold` | Funnel, speed-to-lead, weekly reply times, leads at risk, objections, heatmap | dbt |

More detail, including rejected alternatives: [System Architecture](docs/architecture.md).

## Engineering highlights

- **Tested data or no data.** Silver builds into a staging schema, runs every dbt test, and only then swaps in atomically. A failed test leaves yesterday's good data on screen, and the dashboard says how fresh it is.
- **Idempotent, incremental ingestion.** Gmail and Calendar are read from stored checkpoints, and bronze is append-only. Reruns and retries never duplicate a message.
- **Least-privilege integration.** Only the Google Workspace master holds Google credentials, read-only. Airflow reaches it over HTTP with its own bearer token.
- **Event-driven orchestration.** Airflow Datasets chain ingest → silver → enrichment and gold, so nothing polls a clock to find new work. Ingests retry with exponential backoff, and exactly one alert email goes out after the final retry.
- **A mock Google, built before the pipeline.** A contract-faithful mock Gmail/Calendar server, with fault injection, powers contract tests in CI and the six-month demo, with no secrets needed.
- **Safe concurrent edits.** Staff edits use optimistic concurrency (a `409 version_conflict` instead of a lost update) and are audited in `app`.
- **Responsible AI.** LLM output is stored as a suggestion with model and prompt version, shown with an "AI suggestion · not staff-verified" label, and never overwrites staff data. The demo runs on synthetic data only.
- **Honest metrics.** Reply times are measured in business hours (Manila time), and money figures are labeled illustrative. A "What these numbers leave out" note sits on the analytics page.
- **Secure by default.** Argon2-hashed passwords, server-side sessions, every feature route behind sign-in, and no personal data in logs or fixtures.

### By the numbers

| 900+ | 31 | 36 | 5 | 5 |
|:---:|:---:|:---:|:---:|:---:|
| automated tests (pytest + Vitest) | dbt models (staging → silver → gold) | Alembic migrations | Airflow DAGs | parallel CI jobs on every PR |

## Tech stack

| Layer | Tools |
|---|---|
| **Frontend** | React 19, TypeScript, Vite, Tailwind CSS, shadcn/ui, TanStack Query, MSW mock API |
| **Backend** | FastAPI, SQLAlchemy 2, Alembic, Pydantic, Argon2 |
| **Data** | PostgreSQL 16, dbt (staging, silver, gold, unit tests) |
| **Orchestration** | Apache Airflow 2.10 with data-aware (Dataset) scheduling |
| **Integrations** | Gmail API, Google Calendar API (Calendly bookings), Gemini for enrichment |
| **Quality** | pytest, Vitest, ESLint, Prettier, ruff, GitHub Actions |
| **Runtime** | Docker Compose: one command for the whole stack |

## Quick start

### 30 seconds: the dashboard with a mock API

No backend needed. The frontend ships with a synthetic mock API.

```bash
cd web
echo "VITE_USE_MOCKS=true" > .env.local
npm install && npm run dev
```

Open <http://localhost:5173> and sign in with `staff@example.test` / `example-only`.

### 15 minutes: the full pipeline with six months of synthetic leads

```bash
cp .env.example .env
demo/bootstrap.sh
```

This starts the full stack against the mock Google server, ingests about 900 emails and 130 meetings for about 160 invented clinics, replays about 530 staff actions at their historical times, then builds silver, enrichment and gold. Add a `GEMINI_API_KEY` to `.env` to turn on AI summaries. The [demo runbook](docs/demo-runbook.md) has the presentation script, the live-lead moment and the failure-alert demo.

<details>
<summary><b>Running the stack for development</b></summary>

Prerequisites: [Docker](https://docs.docker.com/get-docker/) with Compose, and [Node.js](https://nodejs.org/) 22+ for frontend work outside Docker.

```bash
cp .env.example .env
docker compose up -d --build
docker compose run --rm --no-deps api alembic upgrade head      # rerun after pulling new migrations
docker compose run --rm api python -m app.staff_account staff.one@example.test   # there is no sign-up page
```

| Service | URL |
|---|---|
| React dashboard | http://localhost:5173 |
| FastAPI (`GET /health`) | http://localhost:8000/health |
| Airflow UI (`admin` / `admin` by default) | http://localhost:8080 |
| Google Workspace master (`GET /api/health/ready`) | http://127.0.0.1:18100/api/health/ready |
| PostgreSQL | `localhost:5433` |

The Google Workspace master stops at startup with a report until its Google token and `.env` settings are in place; see [its README](data-ingestion/google-workspace/google-workspace-master-service/README.md#run-it). Everything else runs without it.

```bash
docker compose down        # stop, keep data
docker compose down -v     # also delete the Postgres volume
```

After pulling changes to `web/package.json`, run `docker compose run --rm web npm install`. More: [database schema and ownership](docs/database.md), [staff sign-in and sessions](docs/authentication.md), [frontend README](web/README.md).
</details>

## Project structure

```
.
├── web/              React dashboard (Due today, lead details, analytics, workbook import)
├── api/              FastAPI backend; Alembic migrations own every bronze and app table
├── data-ingestion/
│   └── google-workspace/   master service, mock Google server, contract tests
├── data-platform/    Airflow DAGs and image
│   └── dbt/          staging, silver and gold models with data and unit tests
├── demo/             synthetic six-month dataset generator, bootstrap and live-demo scripts
├── docs/             requirements, architecture, data contracts, roadmap, wireframes
└── compose.yaml
```

## Roadmap

- [x] **Phase 1 (semester deliverable).** Gmail and Calendar ingestion, workbook import and export, manual clinics, status editing, bronze and silver, Airflow with retries, FastAPI, React dashboard, staff sign-in.
- [x] **Phase 2 (in parallel).** LLM conversation enrichment, gold analytics (funnel, response times, at-risk leads), pipeline failure alerts.
- [ ] **Next.** S3 raw-data archive, daily digest. Facebook and Viber are out of scope for this delivery (Product Owner, November 28, 2026), but the design leaves room for them.

Sprint targets and ticket mapping: [implementation roadmap](docs/implementation_roadmap.md).

## Contributing

Work is tracked in Jira project **SNX**. Branch from `main` as `<feat|fix|docs|chore>/snx-<number>-short-name`, keep commits atomic and write them as [Conventional Commits](https://www.conventionalcommits.org/) with the ticket as scope (`feat(snx-54): add app shell`). PRs into `main` need one approval from someone other than the last pusher, and the **Frontend**, **Backend** and **Airflow** checks must pass. Use synthetic data only in fixtures, mocks, tests and screenshots; real client data stays in the git-ignored `leads-data/` folder.

AI coding agents read [`AGENTS.md`](AGENTS.md) for the same rules plus project context.

<details>
<summary><b>Automated checks (CI)</b></summary>

[`.github/workflows/ci.yml`](.github/workflows/ci.yml) runs five parallel jobs on every pull request into `main` and on every push to `main`. **Frontend**, **Backend** and **Airflow** are required status checks; **Google Workspace** and **dbt** are meant to join them once branch protection is updated, so until then check them yourself. CI needs no secrets and uses the same runtime versions as the Dockerfiles (Node 22, Python 3.12, Airflow 2.10.5, PostgreSQL 16).

| CI job | What it runs | Run it locally |
|---|---|---|
| **Frontend** | `typecheck`, `lint`, `format:check`, `test` (Vitest) and `build` in `web/` | `cd web && npm ci && npm run typecheck && npm run lint && npm run format:check && npm run test && npm run build` |
| **Backend** | `pytest` in `api/` against a PostgreSQL service container | `docker compose run --rm api pytest` |
| **Airflow** | DAG import test, run status and silver publication, including Postgres-backed tests on a throwaway database | `docker compose --profile test run --rm airflow-tests` (database steps in [data-platform/README.md](data-platform/README.md#tests)) |
| **Google Workspace** | Master unit tests, mock-server ruff and unit tests, contract tests against the mock, and `demo/generate_soltech_demo.py --check` | `docker compose --profile test run --rm google-workspace-master-tests`, then `google-workspace-mock-tests`, then `google-workspace-contract-tests` |
| **dbt** | `dbt build --selector silver`, `--selector gold`, then `dbt test --select test_type:unit` on an empty migrated database | See [data-platform/README.md](data-platform/README.md#tests) |

- Fix formatting with `npm run format` in `web/`.
- Locally, the Postgres-backed Airflow and Google Workspace tests skip unless `SOLNEXUS_TEST_DATABASE_URL` is set.
- The **dbt** job proves the models compile, build and pass their tests on an empty database; data tests on real rows run in every silver and gold DAG run.
</details>

## Documentation

| Topic | Docs |
|---|---|
| Product | [Project proposal](docs/project_proposal.md) · [Software requirements](docs/software_requirements.md) · [Wireframes](docs/wireframes) · [Roadmap](docs/implementation_roadmap.md) |
| Architecture | [System architecture](docs/architecture.md) · [Database schema and ownership](docs/database.md) · [Staff sign-in and sessions](docs/authentication.md) |
| Data contracts | [Phase 1 data and API](docs/contracts/phase1-data-api-v1.md) · [Identity](docs/contracts/phase1-identity-v1.md) · [Gmail selection](docs/contracts/gmail-selection-v1.md) · [Google Calendar](docs/contracts/google-calendar-v1.md) · [Gold analytics](docs/contracts/gold-analytics-v1.md) · [Conversation enrichment](docs/contracts/conversation-enrichment-v1.md) · [Pipeline alerts](docs/contracts/pipeline-alerts-v1.md) |
| Operations | [Demo runbook](docs/demo-runbook.md) · [Legacy workbook import](docs/workbook-import.md) · [Gmail OAuth spike findings](docs/spikes/SNX-21-gmail-oauth-findings.md) |

## Team

<div align="center">

**NexusWorks** · CMSC 128/129

JM Briz (Product Owner) · JP Salomeo (Scrum Master) · Luis Borbolla · Seth Caballero · Dan Guevara

</div>
