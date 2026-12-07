# Pipeline failure alerts contract — v1

Status: scope **decided by the Product Owner on December 8, 2026** for FR-18 and NFR-02/NFR-08
([SNX-42](https://jemarcobriz123-1788442076746.atlassian.net/browse/SNX-42)). Architecture decision 13 applies: alerts
come from the Airflow failure callbacks every DAG already uses, not from a separate monitoring service.

## Why

Every scheduled DAG already records `retrying` and `failed` runs in `app.pipeline_runs`, and the dashboard shows the
last successful sync. Nobody is told, though, when a run fails for good: a broken Gmail token can leave the dashboard
quietly stale. An alert email closes that gap.

## Rules

- **One email per failed run, after the last retry.** Retries are normal; the `on_retry_callback` never alerts. Only
  `on_failure_callback` (the task is out of retries) sends. A transient failure that later succeeds sends nothing.
- **Deduplicated per run.** `app.pipeline_alerts` has one row per (`dag_id`, `airflow_run_id`). The row is inserted,
  and committed, before the send, so a second failing task in the same run or a repeated callback sends nothing more.
- **A failed send is visible.** The row ends `sent`, `failed` (with a redacted transport error) or `disabled` (alerts
  not configured). The callback never raises: an alert problem must not hide the real failure.
- **No client data.** The email names the pipeline, DAG, task, run id, try number, the already redacted error summary
  and a link to the task log. It never contains lead names, addresses or message text.

## Channel: email over SMTP

| Setting | Meaning |
|---|---|
| `ALERT_SMTP_HOST`, `ALERT_SMTP_PORT` | SMTP server. With no host, alerts are off and rows are recorded as `disabled` |
| `ALERT_SMTP_USERNAME`, `ALERT_SMTP_PASSWORD` | Optional login (e.g. a Google Workspace app password). Secrets live in `.env` |
| `ALERT_SMTP_STARTTLS` | `true` to upgrade the connection with STARTTLS (port 587) |
| `ALERT_FROM`, `ALERT_TO` | Sender, and comma-separated recipients (the dev team) |
| `ALERT_AIRFLOW_BASE_URL` | Base URL used in the email's log link |

Settings are validated together and every problem is reported at once. A partial configuration (a host with no
recipients) records the alert as `failed` with `misconfigured`, rather than silently dropping it.

Locally, the mock and demo stacks send to **Mailpit** (a fake SMTP server with a web inbox on `127.0.0.1:8025`).
Acceptance needs one real send to a team inbox (live evidence), recorded in the PR without credentials.

## Table `app.pipeline_alerts`

| Column | Meaning |
|---|---|
| `alert_id` | UUID |
| `pipeline`, `dag_id`, `airflow_run_id`, `task_id`, `try_number` | The failure |
| `status` | `sending`, `sent`, `failed`, `disabled` |
| `error_summary` | Redacted transport or configuration error |
| `created_at`, `sent_at` | Timing |

Unique on (`dag_id`, `airflow_run_id`). Rows are written by Airflow only.

## Dashboard

`GET /api/v1/pipeline/status` lists every pipeline, including `gold_publish` and `conversation_enrich`, with its last
run status and last success. The existing sync indicator and stale or failed warnings stay the dashboard's signal.

## Out of scope for v1

- Recovery ("back to normal") emails.
- Chat channels (Slack, Discord).
- Alerting on data-quality anomalies that don't fail a run.
