# System Architecture

## Unified Lead & Client Communication Intelligence Pipeline
**SolTech EMR | CMSC 128 / CMSC 129 (SWE 1 & SWE 2)**

This document describes the architecture in three parts:

1. **Overall system architecture**: the end-to-end view, from SolTech's Google Workspace to the dashboard SolTech staff use, plus how the pieces run.
2. **Data pipeline architecture**: the ingestion → storage → transformation flow behind the dashboard, including the bronze/silver/gold layers and orchestration.
3. **Architectural decisions**: what was decided, why, and what was rejected, re-evaluated on November 29, 2026.

Architecture is shown for **Phase 1**, this semester's minimum finished product, and **Phase 2**. The requirements list defines the phase boundary.

> **Scope (Product Owner, November 28, 2026):** this delivery's data sources are Google Workspace only: Gmail and Google Calendar bookings (FR-22, [calendar contract](contracts/google-calendar-v1.md)). Facebook and Viber (FR-11, FR-12) are out of scope. They stay in the requirements for a later team, and the design keeps room for them (section 3, decision 1), but they are not drawn as planned components. Google Phase 2 work (LLM enrichment, S3 retention, gold analytics, alerts) may run in parallel with Phase 1 acceptance.

Labels such as *(SNX-72)* mark components that are designed but not built yet.

---

## 1. Overall System Architecture

### 1.1 Description

The system has six parts, each in its own top-level folder:

- **Source systems.** SolTech's Google Workspace account: Gmail for lead conversations, and Google Calendar for bookings (SolTech web booking app → Calendly → Google Calendar). Staff also upload the existing lead spreadsheet. Its rows are clinic and lead records, not conversations.
- **Ingestion** (`data-ingestion/`). The **Google Workspace master** is the only component that talks to Google. It holds the OAuth token, reads Gmail and Calendar read-only and incrementally, and writes what it reads to `bronze`. In the same transaction, it records each record's initial identity resolution in `app`. It serves a **scan API** and never decides *when* to run.
- **Orchestration** (`data-platform/`). **Apache Airflow** decides when: it starts and polls scans over HTTP, retries what can be retried, records run status, and builds silver with **dbt**.
- **Storage and transformation.** One **PostgreSQL** database with separate schemas. `bronze` holds append-only evidence. `app` holds operational truth: clinics, staff-confirmed identities, resolutions, inquiries, sync cursors and run status. `silver` holds the dbt models the dashboard reads. Phase 2 adds `gold` analytics.
- **Serving** (`api/`). A **FastAPI** backend behind staff sign-in. It reads silver, writes staff edits to `app` with version checks and audit, and runs spreadsheet import and export.
- **Application** (`web/`). The **React dashboard** for SolTech's two staff members: Due today, Needs clinic name, and All leads, with editable rows.

Authentication (FR-10, NFR-03) gates the dashboard and every feature route of the API. Service-to-service calls (Airflow → master) use a separate bearer token, and only the master holds Google credentials.

### 1.2 Diagram: Phase 1

```mermaid
flowchart LR
    subgraph SRC["Sources"]
        GMAIL["Gmail"]
        GCAL["Google Calendar<br/>(Calendly bookings)"]
    end

    subgraph ING["Ingestion"]
        MASTER["Google Workspace master<br/>scan API<br/>holds the Google token"]
    end

    subgraph ORCH["Orchestration"]
        AF["Airflow<br/>ingest_email<br/>ingest_calendar (SNX-72)<br/>transform_bronze_to_silver"]
    end

    subgraph DB["PostgreSQL"]
        BRONZE[("bronze<br/>append-only evidence")]
        APPDB[("app<br/>operational truth")]
        SILVER[("silver<br/>leads · interactions<br/>meetings (SNX-73)")]
    end

    subgraph SERVE["Serving"]
        API["FastAPI<br/>signed-in staff only"]
    end

    subgraph UI["Application"]
        DASH["React dashboard"]
        SHEET["Lead spreadsheet<br/>(staff upload)"]
    end

    GMAIL --> MASTER
    GCAL --> MASTER
    AF -- "scan API" --> MASTER
    MASTER --> BRONZE
    MASTER --> APPDB
    AF -- "dbt build + atomic swap" --> SILVER
    BRONZE --> SILVER
    APPDB --> SILVER
    SILVER --> API
    API <--> APPDB
    API <--> DASH
    SHEET --> DASH
```

The master writes each page's bronze rows, their initial resolution and inquiries, and the sync cursor in one transaction. The API writes staff decisions (edits, confirmations, imports) to `app`, and dbt rebuilds silver from `bronze` and `app`.


### 1.3 Diagram: Phase 2

Phase 2 adds four capabilities on the same Google data. Each is a separate DAG, so each can be built, tested and turned off on its own:

- private S3 retention of bronze (FR-14),
- LLM extraction stored as versioned suggestions (FR-13),
- gold conversion and response-time analytics (FR-15),
- failure alerts (FR-18).

The finance view (FR-16) and the daily digest (FR-17) remain stretch goals.

```mermaid
flowchart LR
    GOOGLE["Gmail<br/>Google Calendar"] --> MASTER["Google Workspace master"]
    INGEST["ingest_email<br/>ingest_calendar"] -- "scan API" --> MASTER
    MASTER --> BRONZE[("bronze")]
    MASTER --> APPDB[("app")]
    BRONZE --> SILVERDAG["transform_bronze_to_silver"]
    APPDB --> SILVERDAG
    SILVERDAG --> SILVER[("silver")]

    BRONZE --> ARCHIVE["archive_bronze_to_s3"] --> S3[("S3<br/>private archive")]
    SILVER --> ENRICH["enrich_interactions"]
    ENRICH <--> LLMP["LLM provider<br/>(chosen in SNX-24)"]
    ENRICH --> ENR[("enrichment<br/>versioned suggestions")]
    ENR --> SILVERDAG
    SILVER --> GOLDDAG["transform_silver_to_gold"]
    APPDB --> GOLDDAG
    GOLDDAG --> GOLD[("gold<br/>funnel · response times")]

    SILVER --> API["FastAPI"]
    GOLD --> API
    API --> DASH["Dashboard<br/>lead views + analytics view"]
    ALERTS["Every DAG: failure callback<br/>→ team notification"]

    AWSBILL["AWS Cost Explorer"] -.-> FIN[("finance view")]
    FIN -.-> API
    API -.-> DIGEST["Daily digest"]

    classDef phase2 stroke-width:3px
    classDef stretch stroke-dasharray: 5 5
    class ARCHIVE,S3,ENRICH,LLMP,ENR,GOLDDAG,GOLD,ALERTS phase2
    class AWSBILL,FIN,DIGEST stretch
```

Thick borders mark the Phase 2 additions; dashed ones are stretch goals.

### 1.4 Diagram: how it runs (Docker Compose)

Every component is a container in `compose.yaml`. Arrows show who calls whom, and the labels show what proves the caller's identity.

```mermaid
flowchart LR
    BROWSER["Staff browser"]

    subgraph HOST["Docker Compose"]
        WEB["web<br/>React · :5173"]
        API["api<br/>FastAPI · :8000"]
        SCHED["airflow-scheduler<br/>+ webserver · :8080"]
        MASTER["google-workspace-master<br/>:18100 → 8000"]
        PG[("postgres<br/>solnexus: bronze · app · silver<br/>airflow: Airflow metadata")]
        SECRETS[/".secrets/<br/>Google OAuth token (read-only)"/]
        MOCK["google-workspace-mock<br/>:18090 · profiles mock, test"]
    end

    GOOGLE["Google APIs<br/>gmail · calendar · oauth2"]

    BROWSER -- "HTTPS" --> WEB
    BROWSER -- "session cookie" --> API
    API -- "SQL" --> PG
    SCHED -- "SQL (run status, dbt)" --> PG
    SCHED -- "bearer token" --> MASTER
    MASTER -- "SQL (pooled)" --> PG
    SECRETS -. "mounted only here" .-> MASTER
    MASTER -- "OAuth refresh + REST" --> GOOGLE
    MASTER -. "local runs and tests:<br/>same paths, synthetic data" .-> MOCK
```

The mock Google server implements Google's paths, response shapes, errors and OAuth refresh, with synthetic data. Pointing the master's two Google addresses at it is a configuration change, so the master can't tell it apart from Google. Outside `local`, `ci` and `dev`, the master refuses any address that isn't https on `googleapis.com`.

### 1.5 Diagram: one scan, end to end

```mermaid
sequenceDiagram
    autonumber
    participant AF as Airflow ingest_email
    participant M as Google Workspace master
    participant G as Gmail API (or the mock)
    participant PG as PostgreSQL

    AF->>M: POST /api/scans {source: gmail, requested_by: run ID}
    M->>PG: insert queued scan (one active per account)
    M-->>AF: 201 scan_id (a retry of the same run gets 200, same scan)
    loop every 5 s, at most 25 min
        AF->>M: GET /api/scans/{scan_id}
        M-->>AF: queued / running / succeeded / failed
    end
    Note over M,G: background thread
    M->>PG: read checkpoint (historyId)
    M->>G: history.list since checkpoint (full sync if none, or if it expired)
    loop each page
        M->>G: fetch messages not yet in bronze
        M->>PG: one transaction: bronze rows, resolution, inquiries (+ checkpoint on the last page)
    end
    M->>PG: scan succeeded, with counts
    AF->>PG: record run in app.pipeline_runs
    AF-->>AF: emit GMAIL_BRONZE → transform_bronze_to_silver
```

A failed scan carries an `error_code` and a `retryable` flag. Airflow retries quota and transient failures. Revoked consent, a policy refusal, a wrong account or an unusable token file fail at once, because a person must act.

### 1.6 Component notes

| Component | Responsibility | Requirement(s) |
|---|---|---|
| Google Workspace master | Incremental, read-only Gmail and Calendar extraction; bronze writes with initial resolution; scan API | FR-01, FR-22, FR-03, NFR-09 |
| Mock Google server | Credential-free local runs, contract tests and fault injection, with synthetic data | NFR-02 (tested failure handling) |
| Lead spreadsheet import and export | Staff upload of both sheets through versioned adapters; current-list download | FR-02, FR-19 |
| Add clinic and editable rows | Named clinic creation; versioned, audited edits; Clinic name unknown until staff confirm | FR-20, FR-21 |
| Apache Airflow | Schedules, retries, run status and (Phase 2) failure alerts | FR-05, FR-18, NFR-02, NFR-08 |
| PostgreSQL `bronze` | Append-only evidence: one row per message, one row per calendar event version | FR-03, NFR-09 |
| PostgreSQL `app` | Operational truth: clinics, staff-confirmed identities, resolutions, inquiries, cursors, run status | FR-21, NFR-09 |
| dbt silver models | `leads`, `interactions` and `meetings` (SNX-73), published by atomic schema swap | FR-04, NFR-01, NFR-06 |
| FastAPI backend | Authenticated REST API for the dashboard | FR-06, FR-10, NFR-03 |
| React dashboard | Due today, Needs clinic name and All leads; analytics view in Phase 2 | FR-07, FR-08, FR-09 |
| Amazon S3 archive (Phase 2) | Private retention and replay of bronze | FR-14 |
| LLM enrichment (Phase 2) | Structured suggestions (status, next action, urgency) from conversation text, versioned and never overwriting staff state | FR-13 |
| dbt gold models (Phase 2) | Conversion funnel and response-time metrics | FR-15 |
| Failure alerts (Phase 2) | Notify the team of failed runs; the dashboard shows the last successful sync | FR-18, NFR-08 |
| Finance view, daily digest (stretch) | AWS cost reporting; emailed follow-up summary | FR-16, FR-17 |

---

## 2. Data Pipeline Architecture

### 2.1 Description

Airflow orchestrates the pipeline, and services and dbt do the work. Each layer has one job:

- **Bronze**: evidence exactly as the source returned it, tagged with source and ingestion time, never edited (NFR-09). Messages are one row each, because a sent email never changes. Calendar events are one row per *version*, because bookings are moved and cancelled, and Google's etag identifies each version.
- **App**: decisions people and rules make about the evidence: clinics, staff-confirmed identities, per-record resolutions, inquiries for unknown first contacts, sync cursors and run status. dbt reads it and never writes it.
- **Silver**: what the dashboard shows. dbt builds it into a staging schema, runs its data tests, and swaps it in atomically, so a failed build never replaces the published data (NFR-01, NFR-06).
- **Gold** (Phase 2): analytics on published silver and the clinic status history.

### 2.2 Diagram: Phase 1 data flow

```mermaid
flowchart LR
    subgraph SRC["Google APIs"]
        GAPI["Gmail<br/>history.list from historyId"]
        CAPI["Calendar<br/>events.list with syncToken (SNX-72)"]
    end

    subgraph MASTER["Google Workspace master"]
        GSCAN["Gmail scan<br/>selects client mail first (SNX-77)"]
        CSCAN["Calendar scan (SNX-72)"]
    end

    subgraph ORCH["Airflow"]
        DAG1["ingest_email<br/>hourly at :00"]
        DAG1C["ingest_calendar (SNX-72)"]
        DAG2["transform_bronze_to_silver<br/>after any ingest, and hourly at :30"]
    end

    subgraph BRONZE_L["bronze · append-only"]
        RAW["raw_messages<br/>one row per message"]
        RAWCAL["raw_calendar_events<br/>one row per event version"]
        QUAR["quarantined messages<br/>and calendar events"]
    end

    subgraph APP_L["app · operational truth"]
        CLINICS["clinics<br/>import · Add clinic · staff edits"]
        IDS["clinic_source_identities<br/>staff-confirmed email → clinic"]
        RES["message and calendar event<br/>resolutions + audit"]
        INQ["lead_inquiries<br/>Clinic name unknown"]
        OPS["ingestion_checkpoints · ingestion_scans<br/>pipeline_runs"]
    end

    subgraph SILVER_L["silver · dbt, swapped in atomically"]
        LEADS["leads"]
        INTER["interactions"]
        MEET["meetings (SNX-73)"]
    end

    GAPI --> GSCAN
    CAPI --> CSCAN
    DAG1 -- "scan API" --> GSCAN
    DAG1C -- "scan API" --> CSCAN
    GSCAN --> RAW
    CSCAN --> RAWCAL
    GSCAN --> QUAR
    CSCAN --> QUAR
    GSCAN -- "same transaction<br/>as each page" --> RES
    CSCAN --> RES
    RES --> INQ
    GSCAN --> OPS
    CSCAN --> OPS
    IDS -. "staff confirmation:<br/>bounded replay" .-> RES
    RAW --> DAG2
    RAWCAL --> DAG2
    CLINICS --> DAG2
    IDS --> DAG2
    RES --> DAG2
    INQ --> DAG2
    DAG2 --> LEADS
    DAG2 --> INTER
    DAG2 --> MEET
```

**Identity in one rule.** A message or booking is linked to a clinic only through a staff-confirmed identity: the connected Google account plus the other person's email address. Calendar events use the *Gmail* key of the same account, so one confirmation covers both a person's emails and their bookings, and an unknown person's first email and first booking share one inquiry ([identity contract](contracts/phase1-identity-v1.md)).

### 2.3 Diagram: Phase 2 data flow

```mermaid
flowchart LR
    subgraph PUB["Published Phase 1 data"]
        BRONZE[("bronze")]
        SILVER[("silver<br/>leads · interactions · meetings")]
        STATUS[("app.clinic_status_events")]
    end

    subgraph ORCH["Airflow"]
        ARCHIVE["archive_bronze_to_s3<br/>(SNX-39)"]
        ENRICH["enrich_interactions<br/>(SNX-24, SNX-38)"]
        SILVERDAG["transform_bronze_to_silver"]
        GOLDDAG["transform_silver_to_gold<br/>(SNX-40)"]
        ALERT["failure callbacks<br/>(SNX-42)"]
    end

    S3[("Amazon S3<br/>private archive<br/>+ reconciliation counts")]
    LLMP["LLM provider"]
    ENR[("enrichment.message_extractions<br/>append-only · per model and prompt version")]
    GOLD[("gold<br/>conversion_funnel · response_time_metrics")]
    NOTIFY["Team notification<br/>+ last successful sync on the dashboard"]

    BRONZE -- "rows since the last archived watermark" --> ARCHIVE --> S3
    SILVER -- "interactions without a current extraction" --> ENRICH
    ENRICH <--> LLMP
    ENRICH --> ENR
    ENR -- "suggestions, never staff state" --> SILVERDAG --> SILVER
    SILVER -- "after each publication" --> GOLDDAG
    STATUS --> GOLDDAG
    GOLDDAG --> GOLD
    ARCHIVE -.-> ALERT
    ENRICH -.-> ALERT
    GOLDDAG -.-> ALERT
    ALERT --> NOTIFY
```

### 2.4 Layer responsibilities

| Layer | Phase 1 | Phase 2 |
|---|---|---|
| Extraction | Google Workspace master: Gmail, and Calendar (SNX-72); staff spreadsheet import through the API | Unchanged |
| Orchestration | Airflow: one ingest DAG per source, silver after any ingest; retries and run status | Adds archive, enrichment and gold DAGs, and failure alerts |
| Bronze | PostgreSQL, append-only, source- and time-tagged | Plus a private S3 archive copied from bronze |
| App | Clinics, identities, resolutions, inquiries, cursors, run status | Unchanged |
| Intelligence | Rule-based resolution and statuses set by staff | LLM suggestions in `enrichment`, versioned and reviewable |
| Silver | dbt: `leads`, `interactions`, `meetings` | Plus suggestion columns from `enrichment` |
| Gold | None | dbt: conversion funnel and response-time metrics |
| Finance (stretch) | None | Billing summary from AWS Cost Explorer |

### 2.5 Cross-cutting pipeline properties

- **Idempotent ingestion (NFR-02).** Bronze keys come from the source: a Gmail message ID, or a calendar event ID plus its etag. A retried page stores nothing new. A sync cursor is saved in the same transaction as the last page it covers, so a failed run resumes without gaps (at-least-once fetch, exactly-once storage).
- **Traceability (NFR-09).** Every bronze row keeps its source channel, source IDs, payload and ingestion time. Silver rows carry the bronze ID they came from.
- **Safe publication (NFR-01, NFR-06).** Silver is built and tested in `silver_build`, then swapped in. The dashboard shows the last successful publication time, so failed runs never make data look fresh.
- **Reliability and observability (NFR-02, NFR-08).** The master classifies every failure once (`retryable` or not). Airflow retries what clears with time and fails at once on what needs a person. Every run is summarized in `app.pipeline_runs` for the dashboard, and Phase 2 adds notifications.
- **Security boundaries (NFR-03).** Staff reach data only through the signed-in API. Only the master holds Google credentials, and Airflow holds only the master's API token. Logs and stored errors never contain tokens, addresses or message content.
- **Adding a source (NFR-07).** A new source gets its own master service, its own bronze table at the grain that source changes at, and its own ingest DAG. Silver gains a model. The existing models and the identity rule stay as they are.

---

## 3. Architectural decisions

Re-evaluated on November 29, 2026, after SNX-70. **Status:** *Implemented* is built and tested. *Decided* is agreed and not built yet. *Proposed* awaits team confirmation.

| # | Decision | Status | Why | Alternatives considered |
|---|---|---|---|---|
| 1 | **One connector service per provider** (the Google Workspace master), called over a scan API | Implemented (SNX-70) | It owns credentials, cursors and its own dependencies, and has more than one possible caller. The contract is generated (OpenAPI) and tested against the real container | Airflow imports the connector code (rejected: Google token inside Airflow, shared dependencies, deploy coupling). One service for every provider (rejected: one provider's failure or deploy affects all) |
| 2 | **Airflow orchestrates and never extracts.** It starts and polls scans, retries, records runs and builds silver | Implemented | Clear ownership: when to run vs. how to read a source. A retry adopts the running scan (`requested_by` = run ID) instead of duplicating it | Extraction inside Airflow tasks (rejected with decision 1). Kafka/Flink streaming (rejected: hourly batches at SolTech's volume) |
| 3 | **One ingest DAG per source** (`ingest_email`, `ingest_calendar`); silver runs after *any* successful ingest, and hourly | Decided (Product Owner, Dec 2); built in SNX-72 | A Gmail outage doesn't stop calendar ingestion and vice versa. Each source keeps its own schedule, retries and run status. Silver rebuilds from whatever is newest | One combined DAG with two tasks (rejected: one red source turns the whole run red and couples their schedules) |
| 4 | **One PostgreSQL database, separate schemas** (`bronze`, `app`, `silver`, later `enrichment` and `gold`); every table created by the Alembic migrations in `api/` | Implemented; re-confirmed | One backup, one transaction scope: the master writes bronze and the initial resolution atomically. Schemas keep ownership visible | A database per service (rejected: no atomic bronze + resolution write, more operations). Moving migrations out of `api/` to a neutral folder (deferred: the location is odd now that the master writes most new tables, but moving it mid-delivery costs more than it saves) |
| 5 | **The connector writes bronze plus the initial resolution, inquiry and cursor in one transaction per page** | Implemented for Gmail; applies to Calendar | A record is never visible unresolved, an inquiry opens exactly once, and the cursor never passes data that isn't stored. Staff decisions made later (confirmations, corrections) are still applied by the API's bounded replay | A separate resolution job after ingestion (rejected: a window of unresolved records and two writers of the same rows). This means "connectors write bronze only" is not literally true; the rule is "connectors write evidence and the *first* system decision; staff decisions belong to the API" |
| 6 | **Calendar bronze is one row per event version, keyed by Google's etag** | Implemented in SNX-71 step 1 | Bookings change; versions keep every reschedule and cancellation as evidence while bronze stays append-only. The etag, not JSON bytes, defines a version | One row per event, updated in place (rejected: loses history and breaks append-only bronze) |
| 7 | **Calendar identity reuses the Gmail email key** of the same Google account | Decided (Product Owner, Nov 28) | Same account and same email address: one confirmation covers emails and bookings, and they share one inquiry | A separate `google_calendar` key (rejected: staff would confirm the same person twice) |
| 8 | **Silver is built in a staging schema, tested, then swapped in atomically** | Implemented (SNX-33) | Readers never see a half-built or failing build; `published_at` is honest | Building in place (rejected: partial results visible during and after failures) |
| 9 | **A mock Google server that behaves like Google** is part of the architecture | Implemented (SNX-69) | Credential-free local runs and CI; fault injection proves every failure path; the master can't tell it from Google | Mocking inside unit tests only (kept for unit tests, but it can't test HTTP, OAuth or the image) |
| 10 | **S3 is an archive copied from bronze by a DAG**, not a second write from the master | Decided: in scope (Product Owner, Nov 29); built in SNX-39 | No dual-write inconsistency: bronze stays the system of record. The copy is replayable and reconciled by an `ingested_at` watermark, and it can lag or be rebuilt without touching ingestion | The master writes to S3 and Postgres together (rejected: two writes can't commit atomically). S3 as the first landing zone (rejected: the Phase 1 contract and its idempotency live in Postgres) |
| 11 | **LLM output is a versioned, append-only suggestion** in `enrichment`, read by dbt; it never overwrites staff state | Decided (Product Owner, Nov 29); built in SNX-24 / SNX-38 (Dec 8). Provider: Gemini free tier on synthetic data only until SolTech uses real data, then Claude ([enrichment contract](contracts/conversation-enrichment-v1.md)) | Silver stays rebuildable and deterministic. Every suggestion is traceable to a model and prompt version and can be re-run. Matches the data contract's Phase 2 boundary | LLM between bronze and silver as silver's input (the earlier diagram; rejected: silver would change with each model call, couldn't be rebuilt, and could overwrite staff decisions) |
| 12 | **Gold is dbt on published silver and the clinic status history**, run after each silver publication | Decided (Product Owner, Dec 8); built in SNX-40 ([gold contract](contracts/gold-analytics-v1.md)). Gold is built in `gold_build` and swapped in like silver, by its own DAG triggered by silver's publication | Metrics only ever reflect a complete, tested silver. The funnel is built from status *transitions*, as the contract requires, not from a snapshot | Metrics computed in the API (rejected: untested and recomputed per request) |
| 13 | **Failure alerts come from Airflow callbacks**; the dashboard reads the existing `app.pipeline_status` | Decided (Product Owner, Dec 8); built in SNX-42: one email over SMTP after the final retry, deduplicated per run ([alerts contract](contracts/pipeline-alerts-v1.md)) | Every DAG already records `retrying`/`failed` through callbacks, so alerting is one more callback | A separate monitoring service (rejected: more to run than the team needs) |
| 14 | **Gmail messages are selected before bronze** by a deterministic, versioned rule chain on headers and labels; skipped mail is recorded without content ([selection contract](contracts/gmail-selection-v1.md)) | Decided (Product Owner, Nov 29); built in SNX-77 | Stores only client communication (data minimization) and stops noise inquiries. Known threads and people always win over noise rules, so no lead history has holes; unknown external senders are included by default so no lead is lost | Ingest everything and filter in silver (rejected: unrelated, possibly personal mail stored for good in append-only bronze). Label-only ingestion (kept as an option, not the default: one missed filter loses a lead). LLM classification (rejected: sends non-client mail to a third party and makes bronze depend on a model) |
| 15 | **Left out from the Glynac reference design:** the core/coordinator service, Kafka/Flink, a database per connector, PII masking | Decided | Airflow coordinates; volume is small; one Postgres (decision 4). SolTech staff own and read the data, and logs still never carry it | Adopting them (rejected: operating cost without a matching need) |

**Open questions for the team:**

- Decision 5: update the "connectors write bronze only" wording in `AGENTS.md` and `data-ingestion/README.md` to the precise rule.
- Decisions 12 and 13 were confirmed on December 8, 2026. Every Phase 2 ticket still needs live evidence (a real LLM call on synthetic text, a real SMTP send), as the roadmap requires.

---

*Derived from the SolTech EMR project proposal and software requirements (September 18, 2026), updated for the Google Workspace scope decision (November 28, 2026) and re-evaluated after the Google Workspace master (SNX-70).*
