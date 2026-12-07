# Google Calendar booking contract — proposed v1

Status: **proposed for SNX-67 (FR-22)**. The product decisions marked *decided* were made by the Product Owner on
November 28, 2026. Items under [Open decisions](#open-decisions) still need team or client approval before the
dependent tickets claim acceptance. This document defines behavior; it does not claim the feature is implemented.

## Why calendar data

SolTech's prospects book through SolTech's web booking app, which hands off to Calendly, which writes the meeting into
the host's Google Calendar. The booking is therefore a lead signal as strong as a first email: someone chose a time to
talk. Ingesting it lets staff see, per lead, the meetings booked, moved and cancelled, and the next one coming up.

```
web booking app ──▶ Calendly ──▶ Google Calendar event (host = SolTech staff, attendee = invitee)
                                        │
                                        ▼  read-only, incremental
                      Google Workspace master ──▶ bronze.raw_calendar_events ──▶ dbt silver.meetings ──▶ API ──▶ dashboard
```

## Source and access

- **API:** Google Calendar API v3, `events.list` on one configured calendar (`GOOGLE_CALENDAR_ID`, default `primary`).
- **Scope:** `https://www.googleapis.com/auth/calendar.events.readonly`, the least privilege that reads events. No write
  scope, ever.
- **Account:** the same connected Google account as the Gmail mailbox. One OAuth token carries both scopes; adding
  Calendar means re-consenting once with both (the SNX-21 probe flow). `source_account_id` is that account's address,
  canonical lowercase, exactly as Gmail records it.
- **Recurring events** are read expanded (`singleEvents=true`): each occurrence is its own event with a stable ID, so a
  moved or cancelled occurrence is tracked like any single event.

## Selection (*decided*)

An event is ingested when at least one attendee's email domain is **not** in `GOOGLE_INTERNAL_DOMAINS` (SolTech's own
domains). Calendly bookings always list the invitee as an attendee, so they qualify; internal meetings, personal blocks
and events with no attendees are not stored. Organizer and room/resource attendees never count as external, and
neither does the connected account itself (by address, or Google's `self` flag), whatever `GOOGLE_INTERNAL_DOMAINS`
lists, as in [Gmail selection](gmail-selection-v1.md#how-it-is-read).

Once any version of an event has been stored, **every later version is stored**, even if it no longer qualifies (for
example, the invitee was removed). Otherwise silver would keep showing a stale version. A version that never qualified
is skipped and counted, not stored.

## SolTech's booking form (Calendly)

SolTech's website "Book your free demo" button opens a Calendly page for a 30-minute walkthrough. Its form asks for:

| Field | Required | Used as |
|---|---|---|
| Name | Yes | Proposed contact person |
| Email | Yes | **The identity key** of the booking (the invitee) |
| Add guests | No | Extra attendees. Recorded in `parsed_payload.calendly.guests`; never an identity key |
| Clinic/Hospital Name | Yes | **Proposed clinic name** of the inquiry the booking opens |
| Cellphone/Contact Number | Yes | Proposed contact number |

Calendly writes the invitee's answers into the Google Calendar event it creates (the event description), which the
connector reads within the Google Workspace scope. **This must be verified on SolTech's live account in SNX-72**,
including the exact description layout the parser reads. If Calendly does not write the answers there, the only copy
inside Google Workspace is Calendly's notification email, which the [Gmail selection contract](gmail-selection-v1.md)
then includes as booking evidence instead of skipping it.

Answers are self-reported by the prospect: useful, but not verified. A guest's email never becomes the event's
identity key, so adding a colleague does not turn a booking into an incomplete identity.

## Bronze: one row per event version

`bronze.raw_calendar_events` is append-only, like `bronze.raw_messages`, but its grain is **one version of one event**,
because calendar events change after they are created and messages do not.

| Field | Meaning |
|---|---|
| `source_channel` | `google_calendar` (lineage; identity resolution uses the email key below) |
| `source_account_id` | Connected Google account address, canonical lowercase |
| `source_calendar_id` | The calendar the event was read from |
| `source_event_id` | Google's event ID: stable across versions, unique within the calendar |
| `source_etag` | Google's version identifier for this event state |
| `source_updated_at` | Google's `updated` time for this version (UTC); orders versions |
| `event_status` | `confirmed`, `tentative` or `cancelled` as Google reported it |
| `external_participant_id` | For a Calendly booking, the **invitee's** canonical email (the person who filled in the form), even when guests were added. Otherwise the single external attendee's canonical email. Null when neither identifies exactly one person |
| `starts_at`, `ends_at`, `event_timezone` | Scheduled time; all-day events keep their date with a null time component recorded in `parsed_payload` |
| `ingested_at` | When SolNexus durably stored this version |
| `raw_payload` | The event JSON exactly as received |
| `parsed_payload` | Query aid derived from the payload (title, attendee list with response status, organizer) and, for a Calendly booking, the form answers: `calendly: {invitee_name, invitee_email, clinic_name, contact_number, guests}`. Not evidence: the description inside `raw_payload` is |

**Uniqueness and replay.** The key is `(source_account_id, source_calendar_id, source_event_id, source_etag)`. The etag is
Google's own version identity, so a retried page that returns the same version stores nothing new
(`ON CONFLICT DO NOTHING`). Comparing raw bytes would be wrong here: Google may serialize the same version with
different key order, so byte equality is not version equality.

**Deletions.** Incremental sync reports a deleted or declined-by-organizer event as `status: cancelled`. It is stored
as one more version. Nothing is ever deleted from bronze; silver decides what a cancellation means.

**Quarantine.** An event that cannot be parsed or that PostgreSQL rejects is quarantined with a reason, as messages are,
so one bad event cannot block the cursor.

## Incremental sync

The cursor is Calendar's `nextSyncToken`, stored in `app.ingestion_checkpoints` under
`(google_calendar, <account>, <calendar ID>)`, with the calendar ID in `source_scope` (migration 0029), and saved **in the same transaction as the last page it covers**, the rule
every connector follows.

- **No checkpoint:** full sync, page by page, then save the sync token from the last page.
- **Checkpoint:** `events.list` with `syncToken` returns only events changed since, including cancellations.
- **`410 Gone`:** the token expired; run a full sync again. Replays are no-ops in bronze, so re-reading is safe, only
  slower.

The first full sync is bounded to a recent window (`GOOGLE_CALENDAR_BACKFILL_DAYS`, default 90, implemented in
SNX-72). Whether Google still returns a sync token for a bounded full sync is verified on the live account with the
SNX-21 probe's `--calendar-check` (the mock does return one). If it does not, the master saves no cursor, counts
`full_sync_without_token`, and the next scan is a full sync again: correct, only slower.

## Identity and resolution (*decided*)

A booking links to a clinic through the **same staff-confirmed email identity as Gmail**: the identity key of a calendar
event is `(gmail, <connected account address>, <external attendee email>)`. The calendar belongs to the same Google
account as the mailbox, and the identifier is the same email address, so one staff confirmation covers both. The
event keeps `source_channel = google_calendar` for lineage. This is the one exception to "a confirmation for one channel
does not verify another" in [the identity contract](phase1-identity-v1.md#calendar-events-fr-22); it does not extend
to any other channel.

Resolution is per **event**, not per version, with the same outcomes and review reasons as messages
(`linked`, `needs_review`; `no_match`, `unconfirmed_source_identity`, `incomplete_source_identity`, ...). If a later
version changes the external attendee, the event is resolved again under the new key. Mapping confirmations,
corrections and revocations re-evaluate calendar events for the exact key, in the same bounded, replay-safe batches
as messages.

**Inquiries (*decided*).** The first stored version of an event whose invitee matches no known clinic opens an inquiry,
as a first inbound email does. Because the inquiry is unique per open identity key, an email and a booking from the same
person join one inquiry instead of creating two.

**Clinic name from the booking form (*decided by the Product Owner, December 1, 2026*).** Unlike an email inquiry, a
booking arrives with the clinic name the prospect typed into the form. The inquiry shows it as a **proposed name**
(labelled as coming from the booking form) instead of "Clinic name unknown", with the proposed contact person and
number. Staff confirm it in one action, and **the booking is the evidence**: the prospect's own form answer plays the
role that the reply to SolTech's question plays for an email inquiry
([identity contract](phase1-identity-v1.md)). Staff may correct the name while confirming, and the confirmation is
audited like any other. Before creating a clinic, staff see existing clinics that match the proposal (same email, or a
similar name from the workbook import), so a known clinic is linked rather than duplicated. A proposal never writes
`app.clinics` by itself: only the staff confirmation does.

## Silver

`silver.meetings`: one row per calendar event, built from its **latest version** (highest `source_updated_at`, then
latest `ingested_at`, then etag as a tie-break; a version without `source_updated_at` sorts first).

| Column | Meaning |
|---|---|
| `meeting_id` | Stable surrogate of `(source_account_id, source_calendar_id, source_event_id)` |
| `source_account_id`, `source_calendar_id`, `source_event_id` | The event's source key, for lineage |
| `record_type`, `lead_id` | The linked clinic, else the open inquiry with the same identity key; null when neither |
| `status` | `scheduled` (Google's `confirmed`), `tentative` or `cancelled` |
| `starts_at`, `ends_at`, `event_timezone` | Latest scheduled time: the latest version that carries a start time. Google's minimal cancellation carries none, so a cancelled meeting keeps the time it was cancelled from |
| `booked_at` | First stored version's `source_updated_at` (when the booking appeared) |
| `created_at` | Earliest Google `created` time among the stored versions: when the prospect made the booking. Null if no version carries it. Gold times "Demo booked" from it (added for [gold-analytics-v1](gold-analytics-v1.md)) |
| `last_changed_at` | Latest version's `source_updated_at` |
| `reschedule_count` | Number of versions whose start time differs from the previous version's that carried one (a cancellation is not a reschedule) |
| `is_calendly` | Suggestion derived from Calendly markers in the payload (`parsed_payload.calendly` present); not evidence |
| `external_participant_id` | The invitee named by the latest version that names one. Google's minimal cancellation names none, so a cancelled meeting keeps its invitee, and its lead |
| `latest_raw_calendar_event_id` | The bronze version `status` comes from, for lineage |

`silver.leads` gains `next_meeting_at` (earliest linked, non-cancelled meeting starting after `published_at`) and
`last_meeting_at` (latest linked, non-cancelled meeting that has started). The same read-time link check as clinic
history applies: a meeting is shown under a clinic only while its resolution is `linked` **and** the active mapping for
its identity key (`gmail`, account, `external_participant_id`) names the same clinic. A meeting not linked to a clinic belongs to the open inquiry
with the same identity key, if any. These and the other follow-up signals (intent, who is waiting, suggested action,
the booking form's proposed clinic details) are defined in the [lead follow-up contract](lead-follow-up-v1.md).

## API and dashboard

Settled with SNX-74 (December 2, 2026). Every route is on the authenticated router.

**Lead rows** in `GET /api/v1/leads`, `GET /api/v1/leads/due` and `GET /api/v1/leads/{lead_id}` gain:

| Field | Source | Meaning |
|---|---|---|
| `next_meeting_at` | Read time | Earliest start of the lead's non-cancelled meetings after `as_of` that pass the **live** link check below, so a revoked mapping hides a meeting at once, like `last_contact_at` |
| `intent`, `waiting_on`, `suggested_action` | `silver.leads` as of `published_at` | The [lead follow-up](lead-follow-up-v1.md) signals; null until the lead's first publication |
| `proposed_clinic_name`, `proposed_contact_person`, `proposed_contact_number`, `proposal_source` | `silver.leads` as of `published_at` | Inquiry rows only: the booking form's answers, labelled `booking_form`; null for clinics and email-only inquiries |

An inquiry row with a proposal has `next_action: "confirm_proposed_name"` instead of `"request_clinic_name"`: the
dashboard shows the proposed name, labelled as coming from the booking form, with a **Confirm** action, instead of
"Clinic name unknown" and "Email to ask". Its `clinic_name` stays null until staff confirm.

**`GET /api/v1/leads/{lead_id}/meetings`** (`limit` 1 to 100, default 50; opaque `cursor`), for a clinic or an open
inquiry, as history is. Items come from `silver.meetings` and pass a **live** link check: for a clinic, the event's
`app.calendar_event_resolutions` row is `linked` to it **and** the active mapping for the meeting's identity key names
it; for an inquiry, the meeting's identity key is the inquiry's and no live clinic link exists. Upcoming meetings come
first (earliest first), then the rest (latest first); cancelled meetings are included with their status.

| Field | Meaning |
|---|---|
| `meeting_id`, `status`, `starts_at`, `ends_at`, `event_timezone` | As in `silver.meetings` |
| `booked_at`, `last_changed_at`, `reschedule_count`, `is_calendly` | As in `silver.meetings` |
| `booking_event_id` | The stored version (`bronze.raw_calendar_events.raw_calendar_event_id`) that carries the booking form's answers, or null: the evidence `confirm-clinic` accepts |
| `proposed_clinic_name` | That version's clinic-name answer, on an inquiry's meetings only (null on a clinic's) |

The response also carries `lead_id`, `clinic_id` (null for an inquiry), `next_cursor` and the publication metadata
(`as_of`, `published_at`, ...). No titles, descriptions, guests, meeting links or attendee addresses are returned.

**`POST /api/v1/inquiries/{inquiry_id}/confirm-clinic`** takes **exactly one** kind of evidence: the existing
`question_message_id` and `reply_message_id`, **or** `booking_event_id`. Otherwise `422 invalid_evidence`. A booking is
valid evidence when that stored version belongs to the inquiry's account, names the inquiry's invitee (its identity
key), and carries a booking-form clinic name, **and** the event is still that person's: the latest version that names
an invitee names them (the order `silver.meetings` uses). The link rests on that latest version. Staff may correct the proposed name; `reason` is required either way, and
the audit events record the booking version as evidence (`evidence_calendar_event_ids`). Everything else is as for the
email evidence: version check, conflicts, an existing `clinic_id` or a new clinic, the mapping, the closed inquiry. The
evidence booking's resolution is linked in the same transaction; the person's other messages **and calendar events**
are re-evaluated by the same bounded, resumable replay job.

**`GET /api/v1/inquiries/{inquiry_id}/clinic-matches`** lists up to 20 existing clinics a staff member should consider
before creating a new one (FR-20, "link a known clinic rather than duplicate it"). Each item has `clinic_id`,
`clinic_name`, `version` and `basis`, a list of:

| Basis | Matches when |
|---|---|
| `shared_email` | The clinic's email equals the inquiry's invitee address (case-insensitive) |
| `exact_name` / `similar_name` | The clinic's name matches the proposed clinic name by the import's `candidates-v1` keys |
| `shared_phone` | The clinic's number and the proposed contact number share their last 10 digits |

Matches are suggestions for review only: nothing links or merges until staff confirm. An inquiry without a proposal
can still match by email.

When these shapes land, `web/src/lib/api/types.ts` and `web/src/mocks/` change in the same PR, as for every contract
change. Likewise, tables join the ownership table in [the Phase 1 data and API contract](phase1-data-api-v1.md) in
the PR that creates them: `bronze.raw_calendar_events` and `app.calendar_event_resolutions` with SNX-71,
`silver.meetings` with SNX-73.

## Logging and test data

Log lines carry counts, status codes and Google reasons only: never titles, descriptions, attendee addresses, form
answers (names, clinic names, contact numbers) or meeting links. Fixtures, the mock server and tests use synthetic
events with `example.test` addresses and placeholder numbers only. The mock's Calendly events carry form answers in
their description in the verified layout, including one booking with a guest.

## Open decisions

| Decision | Proposed default |
|---|---|
| `GOOGLE_INTERNAL_DOMAINS` value | SolTech's Workspace domain(s); set per environment |
| Does a meeting count toward `last_contact_at` or the Due today rule? | No in v1: meetings show as `next_meeting_at` / `last_meeting_at` only, so the existing due semantics do not change |
| Review UI for unresolved calendar events | Unknown invitees surface as inquiries; other `needs_review` events wait for a later review-queue ticket |
| Full-sync window | 90 days back (implemented). Whether Google returns a sync token for it: live check (`--calendar-check`) |
| Where Calendly's form answers appear | Assumed: the Google event description, labels `Invitee`, `Invitee Email`, `Clinic/Hospital Name`, `Cellphone/Contact Number`, `Guests:`. Live check (`--calendar-check`); if the answers are not there, ingest Calendly's notification emails as booking evidence (see SolTech's booking form) |
| Primary calendar title | Assumed to be the owner's address, so the master can refuse a token for another account; a display name skips that check. Live check (`--calendar-check`) |
