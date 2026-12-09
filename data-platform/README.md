# Data platform: Airflow and dbt

The batch side of SolNexus, laid out like the Glynac Airflow platform: DAGs and their helper package at the
root, the dbt project in [dbt/](dbt), both run by the project's Airflow image. Source connectors are not
here: they live in [data-ingestion/](../data-ingestion/README.md), and the platform only orchestrates them.

Three DAGs run the Phase 1 pipeline (SNX-33, SNX-72); two more add Phase 2 gold analytics and AI insights (SNX-67):

| DAG | Schedule (Asia/Manila) | Does |
|---|---|---|
| `ingest_email` | Hourly at :00 (`GMAIL_SYNC_SCHEDULE`) | Asks the Google Workspace master for a Gmail scan over HTTP and waits for it (SNX-70). The scan copies the mailbox into `bronze.raw_messages` (SNX-32), opens an unknown-name inquiry for each inbound first contact, and never links a message to a clinic without a staff-confirmed source identity |
| `ingest_calendar` | Hourly at :15 (`CALENDAR_SYNC_SCHEDULE`) | Asks the master for a Google Calendar scan and waits for it (SNX-72). The scan stores every version of each booking with an external attendee in `bronze.raw_calendar_events`, resolves each event through the Gmail identity of its Calendly invitee, and opens (or joins) a "Clinic name unknown" inquiry for an unknown one. Its own DAG, so a Gmail outage does not stop bookings |
| `transform_bronze_to_silver` | After every successful `ingest_email` **or** `ingest_calendar` run or new AI insights (`ENRICHMENT_UPDATED`), plus hourly at :30 (`SILVER_REFRESH_SCHEDULE`) | `build_silver` runs `dbt build --selector silver` into `silver_build` as of the run's snapshot time. `publish_silver` swaps it in as `silver` (`interactions`, `meetings`, `leads`), records the publication and emits `SILVER_PUBLISHED` |
| `transform_silver_to_gold` | After every silver publication (`SILVER_PUBLISHED`) | `build_gold` runs `dbt build --selector gold` into `gold_build` as of **silver's** snapshot time, rebuilding if a newer silver lands mid-build. `publish_gold` swaps it in as `gold` (funnel, response times, KPIs: [gold analytics](../docs/contracts/gold-analytics-v1.md)) and records `gold_publish`. A gold failure never touches silver |
| `enrich_conversations` | After every silver publication (`SILVER_PUBLISHED`) | Sends each lead's changed Gmail threads to the LLM (Gemini free tier, synthetic data only, for now) and stores one validated insight per thread in `enrichment.conversation_extractions` ([conversation enrichment](../docs/contracts/conversation-enrichment-v1.md)). Unchanged threads are never re-sent. **Skipped** with no `GEMINI_API_KEY` or nothing new; on new insights it emits `ENRICHMENT_UPDATED` so silver shows them |

Each DAG allows one active run at a time. The hourly silver run keeps spreadsheet imports and staff edits flowing into silver while both ingestions are down. The schedules are proposed defaults and still need team approval. The DAGs only orchestrate. The Gmail and Calendar connector is a separate service, the [Google Workspace master](../data-ingestion/google-workspace/google-workspace-master-service/README.md): it holds the Google token and writes bronze, and Airflow calls its scan API without importing its code or seeing Google credentials.

| Module (`include/solnexus_ingest/`) | Job |
|---|---|
| `core/runs.py` | Run status in `app.pipeline_runs`: `running` at task start, `retrying` / `failed` from task callbacks, `succeeded` with the work |
| `core/orchestration.py` | Names the DAGs share: warehouse connection, the `GMAIL_BRONZE`, `CALENDAR_BRONZE`, `SILVER_PUBLISHED` and `ENRICHMENT_UPDATED` datasets, the schedule timezone |
| `core/alerts.py` | The failure email: claim the run in `app.pipeline_alerts`, send over SMTP, record `sent` / `failed` / `disabled`; called by the final-failure callback only |
| `core/publication.py` | The build-and-swap both dbt layers use: run dbt with a selector, stamp the passing build, swap the schema in with its run record in one transaction, under a per-layer advisory lock |
| `ingest_tasks.py` | The task body both ingest DAGs run: mark the run, scan on the master, record counts, fail at once when a person must act |
| `master_scans.py` | Client for the master's scan API: start or adopt a scan, poll it, and turn the outcome into "retry later" or "needs an operator" |
| `silver.py` | Silver's publication: `silver_build`, the snapshot time and any follow-up threshold overrides |
| `gold.py` | Gold's publication: `gold_build`, silver's snapshot time, the mid-build race check and any `GOLD_*` setting overrides |
| `enrichment/` | FR-13 insights: thread selection and hashing (`select_threads.py`), the provider-neutral `ConversationExtractor` and the Gemini adapter, settings with the synthetic-only guard, the run loop (`run.py`) and the SNX-24 evaluation (`evaluate.py`) |

## How a run works

Both ingest DAGs run the same task body (`ingest_tasks.run_master_scan`); `ingest_email` is shown, and `ingest_calendar` differs only in its source (`google_calendar`), pipeline (`calendar_ingest`) and dataset (`CALENDAR_BRONZE`).

1. `sync_gmail` marks the run `running` in `app.pipeline_runs`.
2. It starts a scan: `POST /api/scans` with `requested_by = airflow:ingest_email:<run_id>`. Because the key is the run
   ID, not the try, a retry whose scan is still running gets that scan back and keeps waiting. It never starts a second one.
3. It polls `GET /api/scans/{scan_id}` every 5 seconds. A failed poll (network blip, master restarting) is logged and
   polling continues, because the scan keeps running in the master. After 25 minutes, below the task's 30-minute
   timeout, it stops with "still running", and the retry adopts the scan.
4. **Succeeded:** record the counts, mark the run `succeeded` and emit `GMAIL_BRONZE`, which starts silver.
   **Failed:** the master's `retryable` flag decides. True (quota, exhausted backoff, an interrupted scan) leaves it
   to Airflow's retries. False (revoked consent, admin policy, wrong account) fails at once with `AirflowFailException`.

What a scan does inside the master (cursors, full and incremental sync, replay protection): the master's README for
[Gmail](../data-ingestion/google-workspace/google-workspace-master-service/README.md#how-a-gmail-scan-works) and
[Calendar](../data-ingestion/google-workspace/google-workspace-master-service/README.md#how-a-calendar-scan-works).

## Run it

**One-time setup (Linux):** set `AIRFLOW_UID` in `.env` to your user ID (`id -u`). Airflow and the master both run as that user: Airflow to write its logs, the master to read the owner-only OAuth files in `.secrets/`, which only the master mounts. If Airflow has already run under the old UID, remove its log volume once (`docker compose down` then `docker volume rm solnexus_airflow_logs`) so the new user can write logs.

1. Authorize the test mailbox once with the SNX-21 probe ([api/spikes/README.md](../api/spikes/README.md)). That creates `.secrets/gmail-token.json`.
2. Set `GOOGLE_WORKSPACE_MASTER_API_TOKEN` and `GOOGLE_ACCOUNT_EMAIL` in `.env` (see `.env.example`).
3. Apply migrations: `docker compose run --rm --no-deps api alembic upgrade head`.
4. Start the stack (`docker compose up -d`): Airflow and the master. Check the master with `curl http://127.0.0.1:18100/api/health/ready`. New DAGs start **paused** (`DAGS_ARE_PAUSED_AT_CREATION`), so nothing runs until you choose to start it. Unpause both DAGs in the UI at `localhost:8080`, or:

   ```bash
   docker compose exec airflow-scheduler airflow dags unpause ingest_email
   docker compose exec airflow-scheduler airflow dags unpause ingest_calendar
   docker compose exec airflow-scheduler airflow dags unpause transform_bronze_to_silver
   ```

   To run each DAG once without the scheduler:

   ```bash
   docker compose run --rm airflow-scheduler airflow dags test ingest_email
   docker compose run --rm airflow-scheduler airflow dags test ingest_calendar
   docker compose run --rm airflow-scheduler airflow dags test transform_bronze_to_silver
   ```

   Use `airflow dags test`, not `airflow tasks test`. The latter runs the task with try number 0, which
   `app.pipeline_runs` rejects (`attempt` starts at 1), so the run can't be recorded.

The task's return value (shown in XCom and the log) is the master's `scan_id` plus counts only: `mode`, `pages`, `inserted`, `already_stored`, `duplicate`, `discrepancy`, `quarantined`, `inquiries_opened`, `skipped_by_label`, `deleted_before_fetch`, and one key per Gmail selection rule (`included_external_contact`, `skipped_automated`, ...; [contract](../docs/contracts/gmail-selection-v1.md#recording-decisions)). The `scan_id` finds the same scan in `app.ingestion_scans` and in the master's log.

| Setting (`.env`) | Default | Read by | Meaning |
|---|---|---|---|
| `GOOGLE_WORKSPACE_MASTER_API_TOKEN` | placeholder in `.env.example` | Airflow and the master | The bearer token Airflow presents to the scan API. Compose gives both the same value |
| `GOOGLE_WORKSPACE_MASTER_URL` | `http://google-workspace-master:8000` (set in `compose.yaml`) | Airflow | Where the master is |
| `GMAIL_LABEL_ID` | empty | the master | Gmail label ID that marks lead mail; applies to every scan (label-only mode). Empty means the whole mailbox, selected by the rules |
| `GMAIL_EXCLUDED_SENDERS`, `GMAIL_INCLUDE_LABEL_ID` | empty | the master | Gmail selection: senders never ingested, and a label that always includes ([contract](../docs/contracts/gmail-selection-v1.md#configuration)) |
| `GMAIL_BACKFILL_QUERY` | `newer_than:30d` | the master | Gmail search that limits the first sync and any recovery resync |
| `CALENDAR_SYNC_SCHEDULE` | `15 * * * *` | Airflow | When `ingest_calendar` runs, a quarter hour after Gmail |
| `GOOGLE_INTERNAL_DOMAINS`, `GOOGLE_CALENDAR_ID`, `GOOGLE_CALENDAR_BACKFILL_DAYS` | account's domain locally, `primary`, `90` | the master | Who counts as internal, which calendar, how far back the first calendar sync reads ([details](../data-ingestion/google-workspace/google-workspace-master-service/README.md#configuration)) |

The master's other settings: [its configuration table](../data-ingestion/google-workspace/google-workspace-master-service/README.md#configuration).

**Only client communication is ingested** (SNX-77). [Gmail selection](../docs/contracts/gmail-selection-v1.md) skips newsletters, notifications, staff-to-staff and vendor mail before anything is downloaded or stored; each skip leaves a content-free row in `app.message_selection_skips`. A message from an unknown external person is still included (and opens a "Clinic name unknown" inquiry) unless a rule identifies it as noise.

## Run against the mock

The whole chain (mock Google → master → bronze → Airflow → dbt silver → API → dashboard) runs locally with no Google
account. [compose.mock.yaml](../compose.mock.yaml) points the master at the mock Google server (with its public, fake
credentials), gives every service its own database `solnexus_mock`, and makes the dashboard call the real API.
Every command needs both files and the `mock` profile.

```bash
set -a; . ./.env; set +a
MOCK="docker compose -f compose.yaml -f compose.mock.yaml --profile mock"

# Once: the mock database, its schema, and a synthetic staff account.
docker compose up -d postgres
docker compose exec -T postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "CREATE DATABASE solnexus_mock"
URL="postgresql://$POSTGRES_USER:$POSTGRES_PASSWORD@postgres:5432/solnexus_mock"
docker compose run --rm --no-deps -e DATABASE_URL="$URL" api alembic upgrade head
docker compose run --rm --no-deps -e DATABASE_URL="$URL" api python -m app.staff_account staff@example.test

# Start everything, then run the pipeline once (it also runs hourly while the DAGs are unpaused).
$MOCK up -d --build
for d in ingest_email ingest_calendar transform_bronze_to_silver; do $MOCK exec -e USER=airflow airflow-scheduler airflow dags unpause $d; done
$MOCK exec -e USER=airflow airflow-scheduler airflow dags trigger ingest_email
$MOCK exec -e USER=airflow airflow-scheduler airflow dags trigger ingest_calendar
```

Silver rebuilds by itself after each ingestion. Then sign in at <http://localhost:5173> with the staff account.

| What | Where |
|---|---|
| Dashboard | <http://localhost:5173> |
| API docs | <http://localhost:8000/docs> |
| Airflow (runs, logs; admin from `.env`) | <http://localhost:8080> |
| Master readiness | <http://127.0.0.1:18100/api/health/ready> |
| Mock state (counts only) | <http://127.0.0.1:18090/_mock/state> |
| Failure alert inbox (Mailpit) | <http://127.0.0.1:8025> |

Make things happen in the mock, then trigger the two ingest DAGs again:

- `curl -X POST http://127.0.0.1:18090/_mock/scripted-changes/next`: the dataset's next scripted change (new mail, a deleted message, a reschedule, cancellations, a new lead who emails then books), one per call.
- `curl -X POST http://127.0.0.1:18090/_mock/reset`: back to the seed. The database keeps what it stored; to start clean, `$MOCK down`, then drop and recreate `solnexus_mock`.

`$MOCK down` stops everything and keeps the data. The dev database is never touched.

**The demo stack** adds [compose.demo.yaml](../compose.demo.yaml) on top: its own `solnexus_demo` database, the
generated six-month `soltech_demo` dataset moved to the current week, and the staff history replayed at its original
times, so gold has six months to measure. `demo/bootstrap.sh` does every step above for it; see the
[demo runbook](../docs/demo-runbook.md).

## What silver holds

| Table | One row per | Built from |
|---|---|---|
| `silver.interactions` | Bronze message, linked to a clinic (both link checks) or to the open inquiry with its exact identity key | `bronze.raw_messages`, resolutions, mappings, inquiries |
| `silver.meetings` | Calendar event at its latest version: status, latest time, `booked_at`, `reschedule_count`, linked like messages (SNX-73, [calendar contract](../docs/contracts/google-calendar-v1.md#silver)) | `bronze.raw_calendar_events`, event resolutions, mappings, inquiries |
| `silver.leads` | Confirmed clinic or open inquiry, with follow-up signals: who is waiting, next and last meeting, intent, a suggested action, and for booking inquiries the form's proposed clinic details (SNX-73, [lead follow-up contract](../docs/contracts/lead-follow-up-v1.md)) | `app`, plus the two tables above |

The API reads all three tables (lead rows and meetings since SNX-74). When deploying a version that adds a silver table, run `transform_bronze_to_silver` once before the API serves traffic; until then the lead endpoints fail on the missing table.

**"Now" is the snapshot time.** Every time rule (an upcoming meeting, how long a lead has waited) is evaluated at the build's snapshot time, the same moment recorded as `published_at`, passed to dbt as the `as_of` variable. A local `dbt build` without it uses the current time.

**Follow-up thresholds** are dbt variables with proposed defaults awaiting SolTech's answers. Override them per environment without a code change:

| Setting (`.env`) | dbt default | Meaning |
|---|---|---|
| `FOLLOW_UP_REPLY_OWED_AFTER_HOURS` | `0` | Hours after the prospect's last message before `reply_owed` |
| `FOLLOW_UP_PROSPECT_QUIET_AFTER_DAYS` | `3` | Days after SolTech's last message before `prospect_quiet` |
| `FOLLOW_UP_SUGGEST_CLOSE_AFTER_DAYS` | `14` | Days after SolTech's last message before `suggest_close` |

Empty keeps the default. A value that is not a whole number, or a "quiet" not shorter than "suggest close", fails `build_silver` at compile time; the previous silver stays live.

## Run status and freshness

Every run writes one row to `app.pipeline_runs`. The dashboard-facing summary is the `app.pipeline_status` view:

```sql
SELECT pipeline, last_run_status, last_run_error_summary, last_succeeded_at, last_succeeded_data_as_of
FROM app.pipeline_status;
```

`last_succeeded_data_as_of` for `silver_publish` is the `published_at` the API shows: the moment the build started reading `bronze` and `app`. `last_succeeded_at` is when it was swapped in. Both change only when a complete, fully tested build has been swapped in, so a failed run never makes data look fresh. `counts` holds the Gmail summary above, or dbt node counts and published row counts (`interactions_rows`, `meetings_rows`, `leads_rows`) for silver. `error_summary` holds an exception class and its first line only. Full tracebacks stay in the Airflow task log.

If a worker is killed mid-task, so that no callback runs, the row can stay `running` or `retrying`. The next run writes its own row, and the view always reports the latest run.

## Failures and recovery

| Symptom | Cause | What to do |
|---|---|---|
| Task fails at once with `Gmail needs operator action: scan … failed and needs operator action (auth_required: …)` | Consent expired (External/Testing consent lasts 7 days) or was revoked, or the token file is missing, unreadable or malformed (`TokenFileUnusable`) | Re-authorize with the SNX-21 probe: remove only `.secrets/gmail-token.json`, rerun the probe, then rerun the DAG. The master reads the token file at each scan, so it needs no restart. Nothing is lost, because the checkpoint was not advanced |
| Task fails at once with `… (permission_denied: …)` | A Workspace admin policy blocks the app, or a scope is missing | An admin must allow the app. Retrying won't help |
| Task fails at once with `… (account_mismatch: …)` | The token file belongs to a different mailbox than `GOOGLE_ACCOUNT_EMAIL` | Re-authorize the right account, or correct the setting |
| Task fails at once with `the master rejected Airflow's token` | Airflow's and the master's API tokens differ | Both come from `GOOGLE_WORKSPACE_MASTER_API_TOKEN`; after changing it, recreate both with `docker compose up -d` |
| Task fails at once with `set GOOGLE_WORKSPACE_MASTER_URL …` | Airflow is missing the master's address or token | Set them as in `.env.example`, then recreate the Airflow containers |
| Task retries with `the master is unreachable (ConnectionError)` | The master is not running, often because it stopped at startup over a setting | `docker compose ps google-workspace-master`, then `docker compose logs google-workspace-master`: its startup report names each setting to fix |
| Task retries with `scan … failed, retry later (quota_exhausted: …)` | The Google project's daily quota is used up | Nothing to fix. Airflow retries, and a later run continues from the checkpoint once the quota resets. If it keeps happening, check the project's quota in Cloud Console |
| Task retries with `… (retries_exhausted: …)` | Throttling or an outage outlasted the master's backoff (5 tries, 1 s growing to a 32 s cap, plus jitter) | Airflow retries twice, 5 minutes apart. Pages already committed are kept. Throttling lines such as `Gmail call failed (403 rateLimitExceeded); retry …` are in the master's log |
| Task retries with `another scan is still active on the master` | A manual scan, or one left running by a killed task, holds the mailbox | Nothing to do; a retry starts once it finishes |
| Task retries with `scan … was still running after 25 min` | An unusually long scan, such as a large first sync | Nothing to do; the retry adopts the same scan and keeps waiting. If it never finishes, check the master's log |
| Log shows `Stored Gmail historyId expired; running a full resync` and the summary has `mode: full_resync` | The checkpoint is older than Gmail's history retention (about a week) | Nothing to do. The run lists `GMAIL_BACKFILL_QUERY` again, and only messages bronze doesn't have yet are downloaded. Widen the query if the DAG was paused longer than its window |
| `quarantined` > 0 in the summary | A message couldn't be parsed, or Postgres rejected it. The run skipped it so the checkpoint could move on | Check `reason` in `bronze.quarantined_messages`. After fixing the parser, delete the account's row in `app.ingestion_checkpoints` to force a full resync. The message is then stored normally, and the quarantine row stays as history. Many quarantined messages at once usually means a parser bug, not bad mail |
| `discrepancy` > 0 in the summary | A message came back with different bytes | Compare the row in `bronze.raw_message_discrepancies` with its `raw_messages` row. The first copy stays the evidence |
| `build_silver` fails at once with `dbt build failed on N node(s): test.…` | A dbt data test failed, so the new silver would break a contract | Not retried, because rebuilding the same data cannot help. The previous silver and `published_at` stay live. To inspect it, build into a schema of your own: `docker compose run --rm airflow-scheduler bash -c "cd /opt/airflow/dbt && dbt build --selector silver --vars '{silver_schema: silver_inspect}'"`. **Never** pass `silver_build`: it belongs to the DAG, and publish refuses a build it did not stamp. Fix the data or model, then clear the task in the UI, and drop `silver_inspect` when you are done. The failed build's `silver_build` is dropped at once, so it can never be published |
| `build_silver` fails with `Compilation Error in model leads` naming a `FOLLOW_UP_*` threshold | A follow-up threshold setting is not a whole number, or quiet is not shorter than suggest-close | Fix the setting in `.env`, recreate the Airflow containers (`docker compose up -d`), then clear the task |
| `build_silver` fails with `dbt build exited with code …` or a model `error` | Database unreachable, or a SQL or compile error | Retried twice (2 then 4 minutes). If retries run out, check the task log for the dbt output |
| `publish_silver` fails with `LockNotAvailable` | A long API read held silver for more than 30 s during the swap, or a build held the build lock that long | Retried automatically. Nothing changed, because the swap rolled back |
| `build_silver` fails with `BuildInProgressError` | Another build or publish holds the build lock, e.g. an `airflow dags test` beside the scheduler | Retried automatically once the other one finishes |
| `publish_silver` fails at once with `StaleBuildError` | `silver_build` is not this run's passing build: another run rebuilt it, or someone ran dbt into it | Not retried. Clear `build_silver` for this run (that reruns both tasks), or just wait for the next run |
| An alert email `[SolNexus] <pipeline> failed (<dag>)` arrives | A task ran out of retries ([pipeline alerts](../docs/contracts/pipeline-alerts-v1.md)). One email per failed run; retries alone never email | Open the task-log link in the email and find the error in this table. Each alert is recorded in `app.pipeline_alerts`: `failed` there means the email itself could not be sent (`error_summary` names the SMTP error or the misconfigured `ALERT_*` setting) |
| An alert email says `Task: none, the whole run failed` and the dashboard shows the pipeline `failed` with "the run passed its time limit" | A task hung, for example on a database lock, and the run passed its `dagrun_timeout` (3 h, or 4 h for enrichment) | Open the run link in the email: the task still `running` or `queued` at the timeout is the one that hung. Check the warehouse for a lock or idle transaction (`pg_stat_activity`), then let the next scheduled run retry |
| `app.pipeline_status` shows `silver_publish` succeeded long ago | `transform_bronze_to_silver` is paused, or every run fails | Unpause it, or read `last_run_error_summary` and the task log |

Log lines and errors include status codes, Google's reason, scan IDs, dbt node IDs and counts. They never include tokens, addresses or message content.

**Rerunning safely.** You can clear and rerun any task. `sync_gmail` starts (or adopts) a scan that resumes from the committed checkpoint, and bronze ignores replays. `build_silver` starts from an empty `silver_build`. `publish_silver` swaps in only the build its own run stamped, or changes nothing. Clearing either task on a run that already published does nothing: the run stays `succeeded`, and its publication stays the one recorded. To rebuild silver from scratch, trigger `transform_bronze_to_silver`. Bronze and `app` are never modified by it.

## Tests

The tests run in the Airflow image. The Postgres-backed tests need their **own throwaway** database, `solnexus_ingest_test`, migrated to head. Don't point them at the dev database or at the backend suite's `solnexus_test`: these tests leave rows that can never be deleted (bronze and staff-confirmed mappings are append-only), and that would break the backend suite's cleanup. The fixture refuses any database whose name doesn't end in `_ingest_test`.

```bash
set -a; . ./.env; set +a
docker compose exec -T postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "CREATE DATABASE solnexus_ingest_test"
docker compose run --rm --no-deps -e DATABASE_URL="postgresql://$POSTGRES_USER:$POSTGRES_PASSWORD@postgres:5432/solnexus_ingest_test" \
  api alembic upgrade head
SOLNEXUS_TEST_DATABASE_URL="postgresql://$POSTGRES_USER:$POSTGRES_PASSWORD@postgres:5432/solnexus_ingest_test" \
  docker compose --profile test run --rm airflow-tests
```

**dbt's own tests** (schema tests, singular tests in `dbt/tests/`, and unit tests in `dbt/models/silver/_unit_tests.yml`, which feed each model synthetic inputs) run in CI's **dbt** job on an empty database: it proves every model compiles and builds and every unit test passes, while the data tests on real rows run inside each silver and gold DAG run. To run them yourself on rows, use the same throwaway database, building into a schema of your own and dropping it afterwards:

```bash
docker compose run --rm --no-deps -e POSTGRES_DB=solnexus_ingest_test --entrypoint bash airflow-scheduler \
  -c "cd /opt/airflow/dbt && dbt build --selector silver --vars '{silver_schema: silver_inspect}' --target-path /tmp/t --log-path /tmp/l"
docker compose exec -T postgres psql -U "$POSTGRES_USER" -d solnexus_ingest_test -c "DROP SCHEMA silver_inspect CASCADE"
```

Gold's tests (`dbt/models/gold/_unit_tests.yml` holds hand-worked fixtures: business hours across a weekend, a nudge
inside one turn, an unanswered turn, implied stages, a reopened close, lost-inquiry attribution) run the same way with
`--selector gold --vars '{gold_schema: gold_inspect}'`; they read the live `silver` of that database. Drop
`gold_inspect` afterwards. Never pass `gold_build`: it belongs to `transform_silver_to_gold`.

If `SOLNEXUS_TEST_DATABASE_URL` is not set, only the database tests are skipped. Arguments after the service name go to pytest, for example `docker compose --profile test run --rm airflow-tests -k silver`. All test data is synthetic. `test_master_scans.py` drives the scan-API client against a fake master (no network). The Gmail connector's tests moved with it to the Google Workspace master: run them with `docker compose --profile test run --rm google-workspace-master-tests`, against the same database. The contract tests drive the real master over HTTP.
