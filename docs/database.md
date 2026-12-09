# Database schema and ownership

The Phase 1 business schema lives in the `solnexus` PostgreSQL database. Airflow keeps its own metadata in the separate `airflow` database, which migrations never touch. Design rationale is in [the ERD draft](contracts/phase1-erd-schema-draft.md) and [the identity contract](contracts/phase1-identity-v1.md); this page records what is implemented.

## Running migrations

Migrations live in [api/migrations/versions](../api/migrations/versions) and run through the `api` image. Run them explicitly; the API does not migrate on startup.

**Fresh setup or after pulling new migrations:**

```bash
docker compose up -d postgres
docker compose build api                                   # only when api/requirements.txt changed
docker compose run --rm --no-deps api alembic upgrade head
docker compose run --rm --no-deps api alembic current      # expect the newest revision with (head)
```

**Existing volume:** the same commands. Alembic records applied revisions in `public.alembic_version` and runs only the missing ones, so an existing scaffold database upgrades in place. Do not use `docker compose down -v` to "reset" a database: it deletes the volume.

Postgres runs `docker/postgres/init.sql` only when its volume is empty, which is why business tables are not created there.

**Synthetic development data** (optional, safe to rerun):

```bash
set -a; . ./.env; set +a
docker compose exec -T postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -v ON_ERROR_STOP=1 \
  < api/fixtures/dev_seed.sql
```

**Review the SQL of a migration without a database:** `docker compose run --rm --no-deps api alembic upgrade head --sql`.

**Adding a migration:** create the next numbered file in `api/migrations/versions` with `docker compose run --rm --no-deps api alembic revision --rev-id 0015 -m "create app.example"` (pass the next number; without `--rev-id` Alembic uses a random hash). Write the DDL by hand with `op.execute`, include a `downgrade`, and before opening a PR check `upgrade head`, `downgrade -1`, `upgrade head` and the `--sql` output against a throwaway database. CI's **Backend** job checks every migration this way (`upgrade head`, `downgrade base`, `upgrade head`, plus the `--sql` render), so a migration without a working `downgrade` fails the required check. A downgrade that would lose data it cannot express must refuse with a clear error instead (see 0028). A downgrade drops its tables with their rows, so never run one against a database whose data you need.

## Who owns what

Each schema has exactly one tool that changes its structure.

| Schema | Structure owned by | Rows written by | Rebuilt? |
|---|---|---|---|
| `bronze` | Alembic (`api/migrations`) | Ingestion connectors, insert only | Never |
| `app` | Alembic (`api/migrations`) | API, ingestion, import, resolution job | Never |
| `silver` | dbt (`data-platform/dbt/models/silver`) | dbt only | Yes, on any dbt run |
| `gold` | dbt (`data-platform/dbt/models/gold`) | dbt only, built in `gold_build` and swapped in after each silver publication ([gold analytics](contracts/gold-analytics-v1.md)) | Yes. Plain tables only, never views: silver's swap drops `silver_previous` with `CASCADE`, which must not reach gold |
| `enrichment` | Alembic (`api/migrations`) | The `enrich_conversations` DAG, insert only ([conversation enrichment](contracts/conversation-enrichment-v1.md)) | Never; read by dbt |
| `public` | Alembic's `alembic_version` table and the `citext` extension | Alembic | No |

Rules that follow from this:

- dbt reads `bronze` and `app` through [data-platform/dbt/models/sources.yml](../data-platform/dbt/models/sources.yml) and never writes to them. A staff edit stored in `silver` would be lost on the next dbt run.
- The API never writes to `silver`. It reads silver, plus `app` rows for edits not yet projected (`pending_projection`).
- A schema change to `bronze` or `app` is a new Alembic revision. Never edit a merged revision.

## Tables

| Table | Holds | Change rule |
|---|---|---|
| `bronze.raw_messages` | One row per source message: exact payload bytes, source IDs, event and ingest times | Append-only. `INSERT ... ON CONFLICT DO NOTHING` on `raw_messages_source_key` |
| `bronze.quarantined_messages` | Source messages a connector could not parse or store, with the reason and bytes when readable | Append-only; one row per source key |
| `bronze.raw_message_discrepancies` | A replay whose payload bytes differ from the stored first copy | Append-only; one row per distinct differing payload |
| `bronze.raw_calendar_events` | One row per **version** of one Google Calendar event: the event JSON, Google's etag, status, times, the invitee's email, and (for Calendly bookings) the form answers in `parsed_payload` | Append-only. `INSERT ... ON CONFLICT DO NOTHING` on `raw_calendar_events_version_key` (account, calendar, event ID, etag): a replay stores nothing, a moved or cancelled booking stores one more row |
| `bronze.quarantined_calendar_events` | Calendar event versions a connector could not parse or store, with the reason and the payload when readable | Append-only; one row per version key. A missing etag counts as one version (`NULLS NOT DISTINCT`), so resyncs do not pile up rows |
| `app.staff_users` | The SolTech dashboard accounts | Create or reset with `python -m app.staff_account`; deactivate with `is_active`; never delete |
| `app.staff_sessions` | Sign-in sessions; only a hash of each cookie token | Insert on login; revoke with `revoked_at`. See [authentication](authentication.md) |
| `app.clinics` | Confirmed clinic leads. A closed clinic records `close_outcome` (`won` or `lost`) and, when lost, `lost_reason` (migration 0033); a clinic closed before 0033 keeps a null outcome | Versioned edits: `SET ..., version = version + 1 WHERE version = :expected`. CHECKs: an outcome only on a closed row, a reason exactly when lost |
| `app.lead_inquiries` | Unknown-name first contacts, opened by a first email **or** a first demo booking: exactly one of `origin_raw_message_id` and `origin_raw_calendar_event_id`. Same `close_outcome`/`lost_reason` columns; an inquiry is never `won` (it must become a clinic first) | Versioned edits, as for clinics. One open inquiry per identity key, so an email and a booking from the same person share one. Closed as lost only by `POST /inquiries/{id}/close`, never by PATCH, and reopened only by `POST /inquiries/{id}/reopen` (state back to `open`, `closed_at` and the outcome cleared). A reopen is refused while the same identity has another open inquiry |
| `app.clinic_source_identities` | Staff-confirmed source identity to clinic links | Revoke once, then insert a replacement; no other change |
| `app.message_resolutions` | Current `linked` or `needs_review` decision per message | Update; write a resolution event in the same transaction |
| `app.message_resolution_events` | History of changed resolutions | Append-only |
| `app.calendar_event_resolutions` | Current `linked` or `needs_review` decision per calendar **event** (not per version), with the version it was based on | Update; write a resolution event in the same transaction. A composite foreign key makes the basis a version of the same event; it changes only when the invitee changes |
| `app.calendar_event_resolution_events` | History of changed calendar resolutions, including a new basis with the same outcome | Append-only |
| `app.clinic_field_events` | Audit of staff row edits and name confirmations. A confirmation cites its evidence: the question and reply (`evidence_message_ids`) **or** the demo booking version (`evidence_calendar_event_ids`, SNX-74), never both | Append-only |
| `app.identity_replay_jobs` | Bounded, resumable re-evaluation after a staff confirmation: the identity's messages (`phase = 'messages'`, cursor `after_id`), then its calendar events (`phase = 'calendar'`, cursor `after_calendar_id`, `after_event_id`, SNX-74) | Advanced one batch per transaction by `python -m app.leads.replay`; ends `complete`, or `superseded` when the mapping is revoked first |
| `app.clinic_status_events` | Staff status transitions and import baselines, for clinics **and** inquiries: exactly one of `clinic_id` and `inquiry_id` (migration 0033; the name is kept). A close event carries `outcome` and, when lost, `lost_reason`. An inquiry's reopen is origin `inquiry_reopen` (migration 0036). Gold times every funnel stage from this table | Append-only. Writes may pass an explicit time (`at`) only from server-side code such as the demo seeder, because the trigger forbids re-stamping later; no request model accepts it |
| `app.import_batches`, `app.import_rows` | Workbook uploads and per-row results; `match_basis` says why an accepted row points at its clinic | Written in the upload's transaction; a row changes once more when staff decide it. See [workbook import](workbook-import.md) |
| `app.import_row_decisions` | Staff decisions on possible-duplicate import rows: action, clinic, chosen name, actor, reason | Append-only |
| `app.import_field_reviews`, `app.import_field_review_candidates` | Cross-sheet value conflicts and their staff decisions | Update to resolve |
| `app.message_selection_skips` | Gmail messages selection decided not to ingest (SNX-77): Gmail IDs, the skipping rule and the rules version only, never addresses or content | Append-only; one row per (account, message, rules version), so replays add nothing and a new rules version records its own decision |
| `app.ingestion_checkpoints` | Each connector's resume cursor: Gmail's `historyId` per mailbox (`source_scope` empty), Calendar's sync token per calendar (`source_scope` = calendar ID) | Upsert, only in the transaction that stores the last page it covers. Deleting a row forces that mailbox's or calendar's next scan to run a full sync |
| `app.pipeline_runs` | One Airflow run of `gmail_ingest`, `calendar_ingest`, `silver_publish`, `gold_publish` or `conversation_enrich`: status, attempt, counts, a redacted error summary | Updated in place across retries by the DAGs; `silver_publish` and `gold_publish` turn `succeeded` only in the transaction that swaps their schema in, and only they record `data_as_of` |
| `app.pipeline_alerts` | One failure email per Airflow DAG run (FR-18): pipeline, DAG, run, task, try, status `sending`, `sent`, `failed` or `disabled`, a redacted error summary | Inserted with `ON CONFLICT DO NOTHING` on (`dag_id`, `airflow_run_id`), so a repeated callback sends nothing; then updated once to its final status ([pipeline alerts](contracts/pipeline-alerts-v1.md)) |
| `enrichment.conversation_extractions` | One LLM extraction attempt per Gmail thread: content hash, provider, model, prompt version, status, the structured fields (never message text), token counts | Append-only. The partial unique index on (account, thread, hash, provider, model, prompt version) `WHERE status <> 'error'` is the cache: unchanged threads are never sent again; transport errors are retried |
| `app.ingestion_scans` | One scan the Google Workspace master runs for Airflow (Gmail or Calendar): status, mode, counts, an `error_code` Airflow maps to retry-or-alert, a redacted summary | Written by the master only. At most one queued or running scan per source and account, enforced by a partial unique index; finished/failed consistency enforced by CHECK constraints |
| `app.pipeline_status` (view) | Latest run and last success per pipeline, one row each even before the first run | Read-only; `silver_publish.last_succeeded_data_as_of` is the contract's `published_at`, and `gold_publish`'s is the analytics `as_of` |

Append-only tables reject `UPDATE`, `DELETE` and `TRUNCATE` with a trigger. Every service currently connects as one superuser, which bypasses `GRANT`/`REVOKE`, so the triggers are what stops accidental edits. They do not stop an owner who disables them.

## Silver contract (built by SNX-29)

`silver.interactions`: one row per `bronze.raw_messages` row, unique on `raw_message_id`.

- `clinic_id` is set only when the message's `app.message_resolutions` row is `linked` **and** an active `app.clinic_source_identities` row for the message's exact `(source_channel, source_account_id, external_participant_id)` points to the same clinic. Otherwise it is null and the row stays available for review.
- Parsed status or next-action values are suggestions with a `parser_version`; they never change `app` rows. `topic`, `derived_status_code`, `derived_next_action_date` and `parser_version` exist but stay null until the baseline rules are approved and ingestion fills `parsed_payload`.

`silver.leads`: one row per confirmed clinic or open inquiry, unique on `(record_type, lead_id)`.

- `record_type = 'clinic'` comes from `app.clinics`; `record_type = 'inquiry'` comes from `app.lead_inquiries` where `state = 'open'`, with `clinic_name` null and `clinic_name_state = 'unknown'`.
- Operational fields come from `app` unchanged. `last_interaction_at` and `interaction_count` are derived from linked `silver.interactions`: for a clinic, its linked messages; for an open inquiry, the unlinked messages with its exact identity key (SNX-73).
- Follow-up signals (`last_inbound_at`, `last_outbound_at`, `waiting_on`, `next_meeting_at`, `last_meeting_at`, `intent`, `suggested_action`, and the booking form's `proposed_*` fields for inquiries) are suggestions defined in [the lead follow-up contract](contracts/lead-follow-up-v1.md). They never write `app`.
- Every silver row is a snapshot as of the last successful publication (`published_at` = `app.pipeline_status.last_succeeded_data_as_of` for `silver_publish`). That is the time the build started reading `bronze` and `app`, not the later swap time, so every change committed before `published_at` is in silver. Airflow builds silver into `silver_build` and swaps it in only after every model and dbt test passed (SNX-33), so a failed run keeps the previous tables and `published_at`. A mapping revocation or correction made after that run still counts toward the old clinic's `last_interaction_at` and `interaction_count` until the next run. Clinic history must apply the read-time link check in [the data/API contract](contracts/phase1-data-api-v1.md); whether the API also recomputes these two columns at read time, or shows them as of `published_at`, is open for SNX-30.
- Clinics with no messages still appear. That includes clinics from the workbook import: they enter silver at the next publication, which runs hourly even when Gmail ingestion is failing.

`silver.meetings` (SNX-73): one row per calendar event at its latest version, unique on `meeting_id`, linked to a clinic or an open inquiry by the same two checks as messages ([calendar contract](contracts/google-calendar-v1.md#silver)).

Nothing outside the `silver` schema may depend on silver tables (views, foreign keys): the publish step drops the previous schema with `CASCADE`.

dbt tests on these models should check uniqueness of the keys above and relationships to their `app` and `bronze` sources.
