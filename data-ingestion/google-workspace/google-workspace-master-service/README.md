# Google Workspace master (SNX-70, SNX-72, SNX-77)

The only part of SolNexus that talks to Google. It holds the OAuth token, reads Gmail and Google Calendar read-only,
and writes what it reads to `bronze` plus each record's initial resolution in `app`. Airflow never imports this
code: its `ingest_email` and `ingest_calendar` DAGs ask the master for a **scan** over HTTP and wait for the outcome.

```
Airflow ingest_email / ingest_calendar ──POST /api/scans──▶ master ──▶ Google (or the mock)
        │                                                     │
        └──GET /api/scans/{id} (poll)──▶                      └──▶ Postgres: bronze.*, app.*
```

## Run it

The master starts with the rest of the stack (`docker compose up -d`). It needs three things first:

1. **A Google token file** with Gmail **and** Calendar read access. Authorize the account once with the SNX-21 probe
   ([api/spikes/README.md](../../../api/spikes/README.md)); a token from before SNX-72 covers Gmail only, and the probe
   asks for consent again. It writes `.secrets/gmail-token.json`, which only the master mounts (read-only). On Linux, set `AIRFLOW_UID` in
   `.env` to your user ID (`id -u`): the token file is owner-only, and the master runs as that user.
2. **`.env` settings:** `GOOGLE_WORKSPACE_MASTER_API_TOKEN` (Compose gives the same value to the master and to
   Airflow), `GOOGLE_ACCOUNT_EMAIL` (the account that token was consented for) and, outside local runs,
   `GOOGLE_INTERNAL_DOMAINS` (SolTech's own domains). `.env.example` has them.
3. **The schema:** `docker compose run --rm --no-deps api alembic upgrade head` (0024 adds `app.ingestion_scans`,
   0025–0030 the calendar tables).

Check it:

```bash
curl http://127.0.0.1:18100/api/health          # liveness: the process is up
curl http://127.0.0.1:18100/api/health/ready    # readiness: database and token file, each "ok" or not
```

**Without a Google account:** point the master at the [mock Google server](../google-workspace-mock-server/README.md).
Only Google's addresses and the token file change; the master cannot tell it is not talking to Google.

```bash
docker compose --profile mock up -d google-workspace-mock
# then, in .env:
#   GOOGLE_GMAIL_API_ROOT=http://google-workspace-mock:8090/gmail/v1/users/me
#   GOOGLE_CALENDAR_API_ROOT=http://google-workspace-mock:8090/calendar/v3
#   GOOGLE_TOKEN_URI=http://google-workspace-mock:8090/token
# and give the master the mock's public fake credentials (contract-tests/fixtures/mock-google-token.json)
# as its token file, with GOOGLE_ACCOUNT_EMAIL=sales@soltech.example.test.
```

That writes the mock's synthetic mailbox into whatever database the master uses, and bronze is append-only, so do
it against a database you can throw away.

## Configuration

Read once at startup. Every problem is reported together, grouped by setting with how to fix it, and the process
exits with code 1 instead of starting half-configured. Secret values are never printed.

| Variable | Default | Meaning |
|---|---|---|
| `MASTER_ENVIRONMENT` | `local` | `local`, `ci`, `dev`, `staging` or `production`. Outside `local`/`ci`/`dev` the strict rules below apply |
| `MASTER_LOG_LEVEL` | `INFO` | Python log level |
| `DATABASE_URL` | required | `postgresql://…` for the SolNexus database |
| `MASTER_API_TOKEN` | required | The bearer token Airflow presents. Strict: at least 32 characters and not a placeholder |
| `GOOGLE_TOKEN_FILE` | `/run/secrets/google-token.json` | The consent flow's authorized-user file. Must exist and be readable |
| `GOOGLE_ACCOUNT_EMAIL` | required | The account the token belongs to. Every scan checks it; a different mailbox fails as `account_mismatch` |
| `GOOGLE_GMAIL_API_ROOT` | `https://gmail.googleapis.com/gmail/v1/users/me` | Gmail's address. Strict: https on `googleapis.com` only |
| `GOOGLE_CALENDAR_API_ROOT` | `https://www.googleapis.com/calendar/v3` | Calendar's address. Same rule |
| `GOOGLE_INTERNAL_DOMAINS` | the account's domain locally; **required** outside `local`/`ci`/`dev` | SolTech's own email domains, comma-separated (subdomains included): calendar attendees and mail participants there are not prospects. Never guessed in production, where a wrong value turns staff into leads or drops bookings |
| `GOOGLE_CALENDAR_ID` | `primary` | Which calendar a calendar scan reads |
| `GOOGLE_CALENDAR_BACKFILL_DAYS` | `90` | Days back that the first (and any recovery) full calendar sync reads (1 to 3650) |
| `GOOGLE_TOKEN_URI` | `https://oauth2.googleapis.com/token` | Google's token endpoint. Same rule. Passed to google-auth explicitly, because it ignores the `token_uri` inside token files |
| `GMAIL_LABEL_ID` | empty | Gmail label ID that marks lead mail. Set, only that label is read and selection is in label-only mode (rule 0 only). Empty means the whole mailbox, selected by the rules |
| `GMAIL_EXCLUDED_SENDERS` | empty | Selection rule 7: comma-separated addresses (`billing@vendor.example.test`) or domains (`vendor.example.test`, subdomains included) whose mail is never client communication |
| `GMAIL_INCLUDE_LABEL_ID` | empty | Selection rule 3: a Gmail label **ID** (e.g. `Label_12`) staff apply to include a message the rules would skip |
| `GMAIL_BACKFILL_QUERY` | `newer_than:30d` | Gmail search that bounds the first full sync and any recovery resync |
| `MASTER_DB_POOL_SIZE` | `5` | Most database connections held (1 to 50), and at least `MASTER_MAX_CONCURRENT_SCANS` + 2: each running scan holds one for its whole run, and polls and readiness need the rest. Connections open on first use; a caller waits up to 10 s for a free one |
| `MASTER_MAX_CONCURRENT_SCANS` | `2` | Scans run at once across sources (1 to 4) |

The strict rules mean a production master can never be pointed at the mock or started with `.env.example`'s token.

## Scan API

The contract is [contracts/master-api.openapi.json](../contracts/master-api.openapi.json), generated from the code.
After changing a route or model, regenerate it with `python export_openapi.py` here; a unit test fails until the
committed file matches. Every `/api/scans` route needs `Authorization: Bearer <MASTER_API_TOKEN>`.

| Request | Answers |
|---|---|
| `POST /api/scans` `{"source": "gmail", "requested_by": "..."}` | **201** a new queued scan. **200** this requester's own scan, still active (a retry adopts it). **409** another requester's scan is active (`active_scan_id` in the body). **501** source not configured on this master. **503** database unavailable, or the start collided with a scan finishing at that moment (try again) |
| `GET /api/scans/{scan_id}` | **200** the scan. **404** unknown ID. Poll until `status` is `succeeded` or `failed` |
| `GET /api/scans?source=gmail&limit=20` | Recent scans, newest first |

A scan moves `queued → running → succeeded | failed`, never backwards. The database allows one active scan per
source and account (a partial unique index), so two callers can never sync the same mailbox at once.

**`requested_by` is an idempotency key.** Airflow sends `airflow:ingest_email:<run_id>`. When a task retries
while its scan is still running, the same key gets that scan back (200) and resumes polling. No second scan
starts.

**A failed scan says whether a retry can help** (`retryable`), so callers don't need their own copy of the rule:

| `error_code` | `retryable` | Meaning |
|---|---|---|
| `quota_exhausted` | true | Gmail's daily quota is used up; it resets |
| `retries_exhausted` | true | Throttling or an outage outlasted the client's backoff |
| `interrupted` | true | The master restarted mid-scan; the next start marked it failed |
| `internal_error` | true | Anything unexpected; details in the master's log |
| `auth_required` | false | Consent expired or was revoked, or the token file is missing, unreadable or malformed; re-authorize or fix the mount |
| `permission_denied` | false | An admin policy, missing scope or refused request |
| `account_mismatch` | false | The token file belongs to a different account than `GOOGLE_ACCOUNT_EMAIL` |

`error_summary` is one line safe for the dashboard: exception class and first line with quoted text masked, or a
PostgreSQL error's class, SQLSTATE and constraint. Responses never include the scanned account's address.

Every error uses one envelope: `{"success": false, "error": "CODE", "message": "...", "status": N}`, never a stack trace.

## How a calendar scan works

The rules are the [calendar contract's](../../../docs/contracts/google-calendar-v1.md); this is how the code applies
them.

1. **Cursor.** No sync token yet: a full sync of events from `GOOGLE_CALENDAR_BACKFILL_DAYS` ago (`timeMin`).
   Otherwise `events.list` with the stored token returns only events changed since, cancellations included. An
   expired token (410), at any page, restarts as a full sync (`mode: full_resync`); bronze ignores versions it holds.
2. **Account.** On the primary calendar, Google titles the calendar with the owner's address; a different address
   fails the scan as `account_mismatch` before anything is written. A title that is not an address is not compared.
3. **Parsing** (`calendar_parsing`). External attendees are those outside `GOOGLE_INTERNAL_DOMAINS` (organizer and
   rooms never count). The identity is the **Calendly invitee** (never a guest), else the single external
   attendee. SolTech's booking-form answers go into `parsed_payload.calendly`. An event that cannot be keyed or read
   is quarantined, and one with no ID at all is counted as `unidentifiable`.
4. **Storing** (`calendar_store`, one transaction per page). A version is stored if it has an external attendee
   **or** bronze already holds its event, so a cancellation (Google sends no attendees) is still recorded. A replay
   (same etag) stores nothing. The first stored version resolves the event under the **Gmail** identity key, and
   an unknown invitee opens a "Clinic name unknown" inquiry or joins the one open for that person. A later version
   re-resolves only when it is live and names a different invitee, and never over a staff decision.
5. **Cursor saved** with the last page. If Google returns no sync token for a bounded full sync,
   `full_sync_without_token` counts it and the next scan is a full sync again.

Gmail and calendar scans of one account may run at the same time: the database allows one active scan per source.

## How a Gmail scan works

1. Check the token's account against `GOOGLE_ACCOUNT_EMAIL`, then read the mailbox's current `historyId`.
2. **No checkpoint:** list messages matching `GMAIL_BACKFILL_QUERY`. **Checkpoint:** list only messages added since
   that `historyId`. If Gmail has expired it (about a week), run a full resync (`mode: full_resync`).
   A full sync lists every page first, then works **oldest first** (Gmail lists newest first), so a thread's first
   message is decided before its replies.
3. For each page, skip IDs bronze already holds and **select** the rest
   ([Gmail selection contract](../../../docs/contracts/gmail-selection-v1.md)): fetch each one's metadata only
   (`format=metadata`, labels and 8 headers), look up the page's known threads and people in two queries, and decide
   with rules v1. Only an included message is downloaded (`format=raw`), recording its rule in
   `parsed_payload.selection`.
4. Store the page in one transaction: bronze rows, initial resolution, inquiries for unknown first contacts, and a
   content-free row in `app.message_selection_skips` per skipped message. Counts add one key per rule
   (`included_external_contact`, `skipped_automated`, ...).
5. The last page's transaction also saves the new checkpoint. A scan that fails midway leaves the old checkpoint,
   so the next one re-lists from there and skips what was already stored (at-least-once fetch, exactly-once storage).

| Module | Job |
|---|---|
| `master_settings.py` | Startup configuration and its checks |
| `master_database.py` | Bounded, lazily connected connection pool |
| `master_app.py` | The FastAPI app: health, readiness, error envelope, startup recovery and shutdown |
| `scan_api.py` | The scan routes, bearer-token check and `retryable` rule |
| `services/scan_records.py` | `app.ingestion_scans` rows and their forward-only transitions |
| `services/scan_runner.py` | Background scans on a bounded thread pool, error codes, crash recovery |
| `services/google_api.py` | OAuth session, bounded backoff and error classes shared by every Google client |
| `services/gmail_client.py` | Read-only Gmail REST calls |
| `services/gmail_sync.py` | Full (oldest first) or incremental listing, selection, page by page, checkpoint after the last page |
| `services/gmail_selection.py` | Selection rules v1 as a pure function: metadata + settings + known facts → include or skip, with the rule |
| `services/selection_lookup.py` | A page's known threads and known people, in two queries |
| `services/gmail_parsing.py` | Gmail `format=raw` message → `MessageEnvelope` |
| `services/message_store.py` | Bronze insert with replay protection, resolution, inquiry, skip rows and checkpoint in one transaction per page |
| `services/message_resolution.py` | Identity-contract rules for `linked` / `needs_review` and when to open an inquiry |
| `services/checkpoints.py` | The cursor each source resumes from, in `app.ingestion_checkpoints` (per calendar for Calendar) |
| `services/identity_lookup.py` | Staff-confirmed mappings and candidate clinics for one identity key, shared by both stores |
| `services/calendar_client.py` | Read-only `events.list`: full, incremental, paging; `SyncTokenExpired` on 410 |
| `services/calendar_parsing.py` | A Google event → one bronze version: external attendees, invitee identity, Calendly answers, times |
| `services/calendar_store.py` | Calendar versions, per-event resolution, booking inquiries, quarantine and cursor in one transaction per page |
| `services/calendar_sync.py` | Full, incremental or resync; account check; counts |

## Tests

```bash
docker compose --profile test run --rm google-workspace-master-tests      # ruff, then unit + integration tests
docker compose --profile test run --rm google-workspace-contract-tests    # the master against the running mock
```

- **Unit** (`tests/unit/`): no database and no network. A guard fails any test that opens a socket.
- **Integration** (`tests/integration/`): real Postgres, Google faked in memory. They skip unless
  `SOLNEXUS_TEST_DATABASE_URL` points at the throwaway `solnexus_ingest_test` database
  ([data-platform/README.md](../../../data-platform/README.md#tests) shows how to create it).
- **Contract** ([../contract-tests/](../contract-tests)): the master's code in-process, and the master's image over
  HTTP, both against the mock Google, for Gmail and Calendar. They need the same database URL.
- **Live** (not automated): three calendar behaviours can only be confirmed on the real account; the SNX-21 probe's
  `--calendar-check` measures them ([api/spikes/README.md](../../../api/spikes/README.md#calendar-live-check-snx-72)).
  Whether Gmail applies its category labels (selection rule 6) is measured by `--category-check`
  ([api/spikes/README.md](../../../api/spikes/README.md#gmail-category-live-check-snx-77)).

## Troubleshooting

| Symptom | Cause | What to do |
|---|---|---|
| The container exits at once with `Google Workspace master: configuration is invalid (N problem(s))` | Startup validation found problems | Fix each setting the report names, then `docker compose up -d google-workspace-master` |
| `/api/health/ready` is 503 with `"database": "unavailable"` | Postgres is down or `DATABASE_URL` is wrong | Liveness stays 200 on purpose, so Docker does not restart a healthy process over a database outage. Fix the database; readiness recovers by itself |
| `/api/health/ready` is 503 with `"google_token_file": "unreadable"` | The token file is missing or unreadable (often the owner-only file and the wrong `AIRFLOW_UID`) | Re-run the consent flow, or set `AIRFLOW_UID` to the file's owner |
| Airflow's task fails at once with `rejected Airflow's token` | Airflow's and the master's tokens differ | Both come from `GOOGLE_WORKSPACE_MASTER_API_TOKEN` in Compose; recreate both after changing it (`docker compose up -d`) |
| Airflow says `another scan is still active on the master (scan …)` | A manual scan, or one left running by a killed task, holds the account | Nothing to do; Airflow retries after it finishes. `GET /api/scans?source=gmail` shows who requested it |
| Scans fail with `account_mismatch` | The token file was consented for a different mailbox or calendar | Re-authorize the right account, or correct `GOOGLE_ACCOUNT_EMAIL` |
| Calendar scans fail with `permission_denied` (403 `insufficientPermissions`) | The token predates SNX-72 and covers Gmail only, or the Calendar API is not enabled in the Google Cloud project | Enable the Calendar API, then re-run the SNX-21 probe: it asks for consent to both scopes once |
| Every calendar scan reports `full_sync_without_token: 1` | Google returned no sync token for the bounded full sync | Correct but slow (each scan re-reads the window). Record it with the probe's `--calendar-check` and raise it on SNX-72 |
| Bookings are stored but `parsed_payload.calendly` lacks the clinic name | Calendly's description layout differs from the one the parser assumes | Run the probe's `--calendar-check`, then update `CALENDLY_FIELDS` in `services/calendar_parsing.py` and the mock's booking descriptions |
| A calendar's data must be read again from scratch | e.g. after a parser fix | Delete its row in `app.ingestion_checkpoints` (`source_channel = 'google_calendar'`, `source_scope` = the calendar ID); the next scan is a full sync, and bronze keeps the versions it holds |
| Scans left `running` after the master was killed | The process died mid-scan | The next start marks them `failed` with `interrupted` (retryable). The checkpoint was not advanced, so nothing is lost |
| Messages a person expected in the dashboard are missing | Selection skipped them | `SELECT rule_code, count(*) FROM app.message_selection_skips GROUP BY 1` shows which rule. A sender to always include: apply `GMAIL_INCLUDE_LABEL_ID`'s label in Gmail (a Gmail filter can do it). A vendor wrongly included: add it to `GMAIL_EXCLUDED_SENDERS`. Rule changes are a new rules version ([contract](../../../docs/contracts/gmail-selection-v1.md#changing-the-rules-later)) |
| Gmail contract tests fail on a local database: noise seed messages (`msg-004`, `msg-007`, ...) are found in bronze, or an included message has no `parsed_payload.selection` | The local `solnexus_ingest_test` stored the seed before selection existed. Bronze is append-only, and a stored message is never selected again | Drop and recreate that throwaway database, then migrate it ([data-platform/README.md](../../../data-platform/README.md#tests)). CI starts from an empty one every run |
| The first contract-test run after `--build` changed the master or mock image errors at setup; running it again passes | Seen locally a few times during SNX-72 and SNX-77, never in CI or from cached images; the cause is not pinned down (most likely the rebuilt dependency container still starting) | Run the tests again. If it repeats, `docker compose --profile test rm -sf google-workspace-master-for-tests google-workspace-mock`, then run them again |
| Contract tests fail `test_master_is_ready_against_the_test_database` | `docker compose run` reused a `google-workspace-master-for-tests` container that was started earlier with a different (or no) `SOLNEXUS_TEST_DATABASE_URL`: Compose does not recreate a running dependency | `docker compose --profile test rm -sf google-workspace-master-for-tests`, then run the contract tests again with the URL set |

Logs and errors carry status codes, Google's reasons, scan IDs and counts. They never include tokens, addresses,
message content, event titles or booking-form answers.
