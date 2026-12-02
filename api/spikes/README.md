# SNX-21 Gmail OAuth probe

This one-off Docker service proves that the team-controlled synthetic mailbox can grant read-only Gmail access, return a conversation, and refresh its OAuth token. It does not ingest into PostgreSQL; that belongs to SNX-32.

The [October 26 findings and GO evidence](../../docs/spikes/SNX-21-gmail-oauth-findings.md) record repeated real API results, access ownership, OAuth limits, and the SNX-32 handoff. JM Briz owns recovery and credential/token rotation for this test setup.

## Set up the test

In the Google Cloud project containing the Desktop OAuth client, enable the Gmail API and the Google Calendar API. In Google Auth Platform, keep Audience set to External / Testing, add the SolTech test mailbox as a test user, and add `https://www.googleapis.com/auth/gmail.readonly` and `https://www.googleapis.com/auth/calendar.events.readonly` under Data Access. Both are read-only; the master never writes to Gmail or Calendar. Use two controlled accounts to create a synthetic inbound/outbound/reply thread, then choose the thread's actual subject for the query below. Only the account granting API access needs to be a test user.

1. Put the downloaded Desktop OAuth client JSON at `.secrets/gmail-oauth-client.json`. Keep `.secrets/` private and git-ignored. The test mailbox must be an OAuth test user and contain only synthetic conversations.
2. Build the probe image: `docker compose --profile spike build gmail-spike`.
3. Run a query matching exactly one test thread. This is the subject used for the verified spike:

   ```bash
   docker compose --profile spike run --rm --service-ports gmail-spike \
     --query 'subject:"Question about SolTech EMR"' --verify-refresh
   ```

The command prints an authorization URL. Open it in a browser on the same computer running Docker, select the test mailbox, and grant the requested read-only access. The callback uses `localhost:8765`; Compose publishes it only on the host's loopback interface. OAuth tokens are saved as `.secrets/gmail-token.json` with owner-only permissions. On Linux, set `SNX_LOCAL_UID` and `SNX_LOCAL_GID` if your user IDs differ from 1000 so the container can write that file.

The output reports only a hashed thread/message fingerprint, count, direction, UTC event time, and whether plain text is present. Rerun the same command to confirm stable fingerprints. `--verify-refresh` forces a token exchange on each run. Never paste the authorization URL, tokens, or raw mailbox content into Jira or Git.

External / Testing authorizations for this Gmail scope expire after seven days, including the refresh token. See [Google's audience rules](https://support.google.com/cloud/answer/15549945?hl=en). The findings document distinguishes this test setup from production verification and Workspace administrator approval.

**One consent, both scopes (SNX-72).** The probe asks for Gmail and Calendar read access together, and the master uses that one token for both. A token saved before SNX-72 covers Gmail only; the probe notices and asks for consent again, once. Until then, calendar scans fail as `permission_denied`.

## Calendar live check (SNX-72)

The master's calendar ingestion was built and tested against the mock Google server. Three of its assumptions can only be confirmed on the real account it will ingest:

1. **Where and how Calendly writes SolTech's booking-form answers** into the Google event description (the master's parser reads the labels `Invitee`, `Invitee Email`, `Clinic/Hospital Name`, `Cellphone/Contact Number` and a `Guests:` list).
2. **Whether a full sync bounded to the last 90 days still returns a sync token.** If not, every scan is a full sync: correct, but slower.
3. **Whether the primary calendar's title is the account's address**, which the master uses to refuse a token for another account.

Run it against **the account the master will ingest**: the calendar SolTech's Calendly writes bookings into (with SolTech's consent), or a team test account with its own Calendly event type that asks the same questions. Book at least one demo through that Calendly page first, with a synthetic invitee (`example.test`-style address you control), a placeholder number, and one guest.

```bash
docker compose --profile spike run --rm --service-ports gmail-spike --calendar-check
```

It prints counts, booleans and the form's field **labels** only, never titles, attendees, answers or addresses, so the output can go into Jira:

| Output | Expected | If not |
|---|---|---|
| `calendly_bookings` | 1 or more | No event carried "Powered by Calendly.com": check that Calendly is connected to this calendar and adds event details |
| `expected_labels_missing` | `[]` | Calendly's layout differs: update `CALENDLY_FIELDS` in the master's `services/calendar_parsing.py`, the mock's four booking descriptions and their tests to the labels seen |
| `calendly_descriptions_are_html` | either | The parser handles both; record which |
| `bounded_full_sync_returned_sync_token` | `true` | Every calendar scan stays a full sync (`full_sync_without_token` in its counts); consider an unbounded first sync (`GOOGLE_CALENDAR_BACKFILL_DAYS` cannot express it yet) |
| `primary_calendar_title_is_this_account` | `true` | The master skips its calendar account check when the title is not an address; the Gmail scan of the same token still checks the account |

Record the output as a comment on SNX-72, and update the calendar contract's open decisions with the answers.

## Gmail category live check (SNX-77)

Gmail selection's rule 6 skips mail Gmail filed under Promotions, Social, Updates or Forums. Whether Google Workspace
applies those `CATEGORY_*` labels when the inbox's category tabs are turned off can only be seen on the real account.
Run it with the inbox's tabs set as they will be in production:

```bash
docker compose --profile spike run --rm --service-ports gmail-spike --category-check
```

It prints counts only: each category label's mailbox-wide total, and how many of the latest 100 inbox messages
(read with `format=minimal`: labels, no headers or bodies) carry each one.

| Output | Meaning |
|---|---|
| `categories_applied: true` | Rule 6 matches on this account: nothing to change |
| `categories_applied: false` with tabs off | Gmail does not categorize here, so rule 6 never matches. Selection is still correct (rules 5 and 7 catch most of that mail, rule 8 includes the rest), only less strict. Record it; whether to add rules is a new rules version |

Record the output, with whether the tabs were on or off, as a comment on SNX-77, and update the selection contract's
open items with the answer.

## Expected result and troubleshooting

Success requires `refresh_succeeded: true`, three messages in the synthetic sample, inbound/outbound/inbound directions, and `text_present=true` for each. Repeating the query should preserve thread/message fingerprints and source timestamps unless you change the conversation. A successful repeat read does not prove database deduplication.

| Symptom | Action |
| --- | --- |
| `found 0 or more` | This means zero matching threads. Replace the example with your actual subject and verify which test mailbox granted consent. |
| More than one matching thread | Narrow the Gmail query; the probe intentionally refuses to choose an arbitrary conversation. |
| Consent cannot reach `localhost:8765` | Keep the container running, include `--service-ports`, use a browser on the Docker host, and ensure port 8765 is free. |
| Wrong/missing OAuth state | Use the fresh URL from the current run. Unrelated callbacks are rejected without ending the wait; consent times out after five minutes. |
| `invalid_grant` or expired/revoked token | Follow the recovery procedure in the findings: revoke the grant when appropriate, remove only the ignored token file, and reauthorize. Do not replace the client JSON for an ordinary token expiry. |
| Permission denied on the mounted files | Set `SNX_LOCAL_UID`/`SNX_LOCAL_GID` in `.env` to your Linux user IDs; preserve owner-only credential/token permissions. |
| Docker Compose build panics in its Bake integration | Use `COMPOSE_BAKE=false docker compose --profile spike build gmail-spike` as a local workaround for the Compose version used during this spike. |
| HTTP 403/429 or transient 5xx | The probe has no automatic backoff. Record the failure, check policy/quota guidance, and wait before retrying; see the findings for the proposed SNX-32 retry policy. |

## Local verification without Gmail access

```bash
docker compose --profile spike config --quiet
docker compose --profile spike build gmail-spike
docker compose --profile spike run --rm --no-deps gmail-spike --help
```

The `--help` command exits before loading credentials or making Gmail calls. Rebuild the image after changing the probe or its `requirements.txt`; this service installs its dependencies in Docker, not the host Python environment.
