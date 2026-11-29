# System Architecture

## Unified Lead & Client Communication Intelligence Pipeline
**SolTech EMR | CMSC 128 / CMSC 129 (SWE 1 & SWE 2)**

This document describes the architecture of the system in two parts:

1. **Overall System Architecture** — the end-to-end view, from source systems through to the dashboard used by SolTech staff.
2. **Data Pipeline Architecture** — a focused view of the ingestion → storage → transformation flow that powers the dashboard, including the bronze/silver/gold layering and orchestration.

Architecture is presented for **Phase 1**, this semester's minimum finished product, and **Phase 2**, pursued after Phase 1 acceptance as capacity and access allow. The requirements list defines the current phase boundary.

---

## 1. Overall System Architecture

### 1.1 Description

The system is organized into five layers:

- **Source Systems** — the external platforms where lead conversations originate (Gmail, Facebook Messenger, Viber), plus AWS billing data for the stretch-goal finance module.
- **Ingestion Layer** — Gmail conversation connector, plus staff import of existing clinic/lead spreadsheet records in Phase 1. Phase 2 adds Facebook Page ingestion after access review and supported Viber bot conversations after access and coverage are proven. Spreadsheet rows are not conversation messages.
- **Storage & Transformation Layer** — the bronze/silver/gold medallion architecture: raw storage, normalized structured tables, and (in Phase 2) aggregated analytics tables.
- **Serving Layer** — a FastAPI REST backend that exposes leads, interactions, and analytics data.
- **Application Layer** — the React dashboard used by SolTech's two authenticated team members. Phase 1 includes versioned operational row editing and a visible inquiry state for leads whose clinic name is still unknown. Phase 2 may add a daily digest email.

Authentication (FR-10) gates access to the dashboard and, transitively, to the API layer, satisfying the access-control requirement (NFR-03) given the sensitivity of clinic client data.

### 1.2 Diagram — Phase 1 (Semester 1 / SWE 1)

```mermaid
flowchart TB
    subgraph SRC["Source Systems"]
        GMAIL["Gmail\n(Google Workspace)"]
        STAFF["SolTech Staff\n(existing lead spreadsheet)"]
    end

    subgraph ING["Ingestion Layer"]
        GMAILCONN["Gmail API Connector"]
        UPLOAD["Lead spreadsheet\nimport/export"]
        AF["Apache Airflow\n(scheduling, retries, monitoring)"]
    end

    subgraph STORE["Storage & Transformation"]
        BRONZE[("Bronze Layer\nPostgreSQL\n(raw, source-tagged)")]
        SILVER[("Silver Layer\nPostgreSQL\ndbt models\nleads / interactions")]
    end

    subgraph SERVE["Serving Layer"]
        API["FastAPI REST Backend"]
    end

    subgraph APP["Application Layer"]
        AUTH["Login / Authentication\n(2 SolTech users)"]
        DASH1["'Leads to Follow Up Today' View"]
        DASH2["'All Leads' View\n(filter by status)"]
        LEADTOOLS["Lead spreadsheet upload/download\nand Add clinic"]
    end

    GMAIL --> GMAILCONN --> AF
    STAFF --> UPLOAD --> LEADTOOLS
    AF --> BRONZE
    AF -. "orchestrates dbt run" .-> SILVER
    BRONZE --> SILVER
    SILVER --> API
    API --> AUTH
    AUTH --> DASH1
    AUTH --> DASH2
    AUTH --> LEADTOOLS
    LEADTOOLS --> API
```

### 1.3 Diagram — Phase 2 (Semester 2 / SWE 2)

> **Scope update (November 28, 2026):** this delivery's data sources are Google Workspace only: Gmail and Google Calendar bookings (FR-22, [calendar contract](contracts/google-calendar-v1.md)). The Facebook and Viber connectors drawn below are out of scope and kept only as the design's extension points. Source connectors now run as the Google Workspace master service in `data-ingestion/`, orchestrated by Airflow in `data-platform/`.

Phase 2 adds Facebook Page and supported Viber bot ingestion to Phase 1's Gmail connector, introduces LLM extraction, adds S3 raw retention and gold analytics, and adds failure alerting. The existing lead spreadsheet cannot supply missing Viber conversation history. The daily digest is optional.

```mermaid
flowchart TB
    subgraph SRC["Source Systems"]
        GMAIL["Gmail\n(Google Workspace)"]
        FB["Facebook Messenger\n(Graph API)"]
        VIBER["Viber\n(Bot/REST API)"]
        AWSBILL["AWS Cost Explorer\n(stretch goal)"]
    end

    subgraph ING["Ingestion Layer"]
        GMAILCONN["Gmail API Connector"]
        FBCONN["Facebook Graph API Connector"]
        VIBERCONN["Viber Bot/REST Connector"]
        BILLCONN["AWS Cost Explorer Connector\n(stretch goal)"]
        AF["Apache Airflow\n(scheduling, retries, failure alerting)"]
    end

    subgraph STORE["Storage & Transformation"]
        S3[("Data Lake\nAmazon S3\n(bronze/raw)")]
        BRONZE[("Bronze Layer\nPostgreSQL")]
        LLM["LLM Extraction &\nClassification Layer\n(status, next action, urgency)"]
        SILVER[("Silver Layer\ndbt models\nleads / interactions")]
        GOLD[("Gold Layer\ndbt models\nconversion funnel,\nresponse-time metrics")]
        FIN[("Finance Reporting View\n(stretch goal)")]
    end

    subgraph SERVE["Serving Layer"]
        API["FastAPI REST Backend"]
    end

    subgraph APP["Application Layer"]
        AUTH["Login / Authentication"]
        DASH1["'Leads to Follow Up Today' View"]
        DASH2["'All Leads' View"]
        DASH3["Analytics Views\n(conversion funnel, response time)"]
        DIGEST["Daily Email Digest\n(stretch goal)"]
    end

    subgraph ALERT["Alerting"]
        NOTIFY["Team Notification\non DAG failure"]
    end

    GMAIL --> GMAILCONN --> AF
    FB --> FBCONN --> AF
    VIBER --> VIBERCONN --> AF
    AWSBILL --> BILLCONN --> AF

    AF --> S3
    AF --> BRONZE
    AF -- "on failure" --> NOTIFY

    S3 --> LLM
    BRONZE --> LLM
    LLM --> SILVER
    SILVER --> GOLD
    BILLCONN --> FIN

    SILVER --> API
    GOLD --> API
    FIN --> API

    API --> AUTH
    AUTH --> DASH1
    AUTH --> DASH2
    AUTH --> DASH3
    API --> DIGEST
```

### 1.4 Component Notes

| Component | Responsibility | Requirement(s) |
|---|---|---|
| Gmail API Connector | Automated ingestion of lead email threads | FR-01 |
| Lead Spreadsheet Import | Staff-driven import of clinic/lead records from the existing SolTech workbook | FR-02 |
| Facebook Graph API Connector | Automated Facebook Page ingestion in Phase 2 | FR-11 |
| Viber Bot API Connector | Phase 2 ingestion of supported bot conversations after access review | FR-12 |
| Lead Spreadsheet and Add Clinic UI | Download current lead records and create named outbound clinic leads | FR-19, FR-20 |
| Editable dashboard rows | Correct operational fields with audit and version checks; show first-contact inquiries as Clinic name unknown until staff confirms a reply | FR-21 |
| Apache Airflow | Scheduling, retries, and (Phase 2) failure alerting | FR-05, FR-18, NFR-02, NFR-08 |
| PostgreSQL Bronze Layer | Immutable raw storage tagged by source/timestamp | FR-03, NFR-09 |
| Amazon S3 | Scalable raw data lake for unstructured conversation data | FR-14 |
| LLM Extraction Layer | Converts unstructured chat text into structured fields (status, next action, urgency) | FR-13 |
| dbt Silver Models | Normalized `leads` / `interactions` tables, deduplicated across channels | FR-04, NFR-01, NFR-06 |
| dbt Gold Models | Conversion funnel and response-time analytics | FR-15 |
| FastAPI Backend | REST API serving leads/interactions/analytics to the frontend | FR-06 |
| React Dashboard | Two-table lead view (Phase 1) plus analytics views (Phase 2) | FR-07, FR-08, FR-09 |
| Authentication | Login restricted to the two SolTech team members | FR-10, NFR-03 |
| Finance Reporting View | AWS billing (and optional manual entries) reporting | FR-16 (stretch) |
| Daily Digest Notification | Emailed summary of due follow-ups | FR-17 (stretch) |

---

## 2. Data Pipeline Architecture

This section zooms into the ingestion → storage → transformation flow — the medallion (bronze/silver/gold) pipeline referenced in Section 6 of the proposal — independent of the web/serving concerns covered above.

### 2.1 Description

The pipeline is orchestrated end-to-end by Apache Airflow, which triggers extraction jobs, bronze writes, dbt transformation runs, and (Phase 2) alerts on failure. Extraction runs in a separate connector service, the [Google Workspace master](../data-ingestion/google-workspace/google-workspace-master-service/README.md): Airflow starts and polls its scans over HTTP, and only the master holds Google credentials and writes bronze (SNX-70). Each layer has a distinct responsibility:

- **Bronze** — raw, untransformed data, tagged with source channel and ingestion timestamp, preserved for traceability (NFR-09) and retained even if downstream transformation logic changes.
- **Silver** — cleaned, deduplicated, and normalized `leads` and `interactions` tables, produced by modular dbt models (NFR-01, NFR-06). In Phase 2, an LLM extraction step sits between bronze and silver to convert unstructured message text into structured fields (status, next action, urgency/sentiment) before the dbt models consume it.
- **Gold** (Phase 2 only) — aggregated analytics: the lead conversion funnel and response-time metrics.

### 2.2 Diagram — Phase 1 Data Flow

```mermaid
flowchart LR
    subgraph EXTRACT["Extraction"]
        E1["Gmail API\nExtraction Script"]
        E2["Existing lead spreadsheet\nimport"]
        E4["Add clinic"]
    end

    subgraph ORCH["Orchestration"]
        DAG1["Airflow DAG:\ningest_email"]
        DAG2["Airflow DAG:\ntransform_bronze_to_silver"]
    end

    subgraph BRONZE_L["Bronze Layer (PostgreSQL)"]
        RAW["raw_messages\n(source, timestamp, payload)"]
    end
    subgraph APP_L["Operational app data (PostgreSQL)"]
        CLINICS["clinics\n(staff/import values, stable clinic ID)"]
        INQUIRIES["lead_inquiries\n(clinic name unknown pending staff confirmation)"]
        LINKS["staff-confirmed source identity\nand message resolution"]
    end

    subgraph SILVER_L["Silver Layer (PostgreSQL, via dbt)"]
        LEADS["leads\n(clinics and open inquiries,\ncontact, status, next_action_date)"]
        INTER["interactions\n(lead_ref, channel,\ntopic, timestamp)"]
    end

    E1 --> DAG1 --> RAW
    E2 -. "lead records; two sheet adapters in SNX-20" .-> CLINICS
    E4 -. "named clinic creation" .-> CLINICS
    RAW --> INQUIRIES
    INQUIRIES --> DAG2
    INQUIRIES -. "staff confirms reply and source mapping" .-> CLINICS
    RAW --> DAG2
    CLINICS --> DAG2
    LINKS --> DAG2
    DAG2 -- "dbt run" --> LEADS
    DAG2 -- "dbt run" --> INTER
    RAW --> LINKS
    CLINICS --> LINKS
    INTER -.->|linked by confirmed clinic ID| LEADS
```

### 2.3 Diagram — Phase 2 Data Flow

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

### 2.4 Layer Responsibilities Summary

| Layer | Phase 1 | Phase 2 |
|---|---|---|
| Extraction | Gmail API + existing lead spreadsheet import | Adds Facebook Page and supported Viber bot messages; AWS Cost Explorer is stretch only |
| Orchestration | Airflow DAGs with retries | Airflow DAGs with retries + failure alerting |
| Bronze / Raw | PostgreSQL, source + timestamp tagged | PostgreSQL + Amazon S3 (data lake) |
| Intelligence | Rule-based status parsing (baseline) | LLM-based extraction & classification |
| Silver | dbt models: `leads`, `interactions` | dbt models: `leads`, `interactions` (fed by LLM output) |
| Gold | — | dbt models: conversion funnel, response-time metrics |
| Finance (stretch) | — | Billing summary view from AWS Cost Explorer |

### 2.5 Cross-Cutting Pipeline Properties

- **Deduplication (NFR-01):** the silver-layer dbt models are responsible for resolving the same lead appearing across multiple channels into a single `leads` record, linked to many `interactions` rows rather than fragmenting history by source.
- **Traceability (NFR-09):** every bronze-layer record retains its originating channel and ingestion timestamp, so any `leads`/`interactions` row can be traced back to its raw source.
- **Reliability & Observability (NFR-02, NFR-08):** Airflow provides retries on failure in Phase 1 and adds failure alerting in Phase 2, so pipeline health is visible to the team rather than failing silently.
- **Scalability of source integration (NFR-07):** because each source lands in the same bronze schema (source channel + timestamp + raw payload) before transformation, adding a new channel means adding a new extractor and Airflow DAG, not redesigning the silver/gold data model.

---

*This architecture document is derived from the SolTech EMR project proposal and software requirements list (September 18, 2026) and reflects the phased Semester 1 / Semester 2 scope defined therein.*
