# Lead follow-up signals contract — v1

Status: scope **decided by the Product Owner on December 1, 2026**
([SNX-73](https://jemarcobriz123-1788442076746.atlassian.net/browse/SNX-73), scope update); the silver columns below
are implemented in SNX-73 and published by every silver run. **Thresholds are defaults awaiting SolTech's answers**
and are settings, not code. The API and dashboard that show these columns are SNX-74 and SNX-75.

## Why

SolTech's leads arrive two ways, and they behave differently:

1. **Demo booking** (website → Calendly → Google Calendar). The prospect is usually interested, and SolTech always
   follows up after the demo.
2. **Email inquiry.** Often a request for details; SolTech replies, and the prospect frequently never answers.

Until now the dashboard ranked work by the staff-entered `next_action_date` alone, ignoring the two strongest signals
the pipeline already holds: **a booking exists**, and **who is waiting on whom**. This contract derives those signals
in `silver.leads`, for confirmed clinics **and** open inquiries.

## Principles

- **Suggestions only.** Every column here is derived and rebuilt on each silver run. None of them writes `app`;
  staff act on a suggestion through the normal audited edit (status, next action, or closing an inquiry).
- **Evidence-based and deterministic.** Signals come from provider event times (`event_at`, meeting `starts_at`) and
  directions, never from sync time and never from an LLM, so the same data always gives the same suggestion.
- **Only linked evidence counts.** A message or meeting counts toward a lead only through the identity rules
  ([identity contract](phase1-identity-v1.md)): a clinic through its read-time link check, an inquiry through its
  exact identity key.
- **As of the snapshot.** Time comparisons use the build's snapshot time (`published_at`, the moment the build started
  reading `bronze` and `app`), so the whole of one publication answers "now" the same way.

## Which evidence belongs to a lead

| Lead | Messages (`silver.interactions`) | Meetings (`silver.meetings`) |
|---|---|---|
| Clinic | `is_linked` and `clinic_id` = the clinic (resolution `linked` **and** the active mapping agree) | `record_type = 'clinic'` and `lead_id` = the clinic (same two checks, per event) |
| Open inquiry | Not linked to a clinic, and the message's exact `(source_channel, source_account_id, external_participant_id)` equals the inquiry's key: `inquiry_id` set | Not linked to a clinic, and the event's identity key `(gmail, account, invitee)` equals the inquiry's key: `record_type = 'inquiry'` |

An inquiry's evidence moves to its clinic when staff confirm it: the mapping makes the messages and meetings link to
the clinic, and the closed inquiry leaves `silver.leads`. Nothing is counted twice.

## Columns added to `silver.leads`

| Column | Meaning |
|---|---|
| `last_interaction_at`, `interaction_count` | As before for clinics; **now also for inquiries** (previously null and 0) |
| `last_inbound_at` | Latest `event_at` of the lead's inbound messages |
| `last_outbound_at` | Latest `event_at` of the lead's outbound messages |
| `waiting_on` | `soltech` when the latest message is inbound (the prospect wrote last); `prospect` when it is outbound (an outbound message at the same time as an inbound one counts as the reply); null without messages |
| `next_meeting_at` | Earliest start of the lead's non-cancelled meetings starting **after** the snapshot time |
| `last_meeting_at` | Latest start of the lead's non-cancelled meetings that **have started** by the snapshot time |
| `intent` | `demo_booked` when the lead has at least one non-cancelled meeting; otherwise `email_inquiry` when it has an inbound message; otherwise null (for example an imported clinic with no evidence yet) |
| `suggested_action` | The first matching rule below, or null |
| `proposed_clinic_name`, `proposed_contact_person`, `proposed_contact_number`, `proposal_source` | Inquiry rows only: the booking form's answers (`clinic_name`, `invitee_name`, `contact_number` in `parsed_payload.calendly`) from the inquiry's **latest booked** Calendly meeting with a clinic name, and `proposal_source = 'booking_form'`. All null for clinics and email-only inquiries. Proposals: only a staff confirmation creates or names a clinic ([calendar contract](google-calendar-v1.md#identity-and-resolution-decided)) |

Messages without a provider event time count toward `interaction_count` but never toward any of the times above.

## Suggested actions (v1)

Evaluated in order; **the first match decides**. A lead whose `status_code` is `closed` gets none.

| # | Code | Matches when | What staff should do |
|---|---|---|---|
| 1 | `demo_upcoming` | `next_meeting_at` is set | Prepare for the demo |
| 2 | `demo_cancelled` | A cancelled meeting scheduled after `last_meeting_at` (or with no start time, or the lead has no held meeting), and no outbound message since it was cancelled | Offer a new time (SNX-82) |
| 3 | `demo_follow_up` | `last_meeting_at` is set and no outbound message since it started | Follow up after the demo (SolTech always does) |
| 4 | `reply_owed` | `waiting_on = 'soltech'` for at least `reply_owed_after_hours` | Reply to the prospect |
| 5 | `suggest_close` | `waiting_on = 'prospect'` for at least `suggest_close_after_days` | Consider closing the lead (no response) |
| 6 | `prospect_quiet` | `waiting_on = 'prospect'` for at least `prospect_quiet_after_days` | Nudge the prospect |

"Waiting for at least N" is measured from `last_inbound_at` (rule 4) or `last_outbound_at` (rules 5 and 6) to the
snapshot time. Meetings come first because a booked or held demo is the strongest signal SolTech has; rule 5 comes
before rule 6 because it is the longer wait.

**Cancelled demos (rule 2).** A cancellation's time is the meeting's `last_changed_at`: when the cancelled version
arrived. Either side cancelling counts, and there is no age limit: the lead stays open and the suggestion stays until
SolTech writes (an outbound message at the cancellation's instant counts as written) or staff close the lead. A
rebooked demo shows as `demo_upcoming` (Calendly's reschedule is a cancellation plus a new booking), and a demo held
after an earlier cancellation shows as `demo_follow_up`, so an old cancellation never resurfaces.

## Thresholds

dbt variables (`data-platform/dbt/dbt_project.yml`), overridable per environment without a code change through the
`FOLLOW_UP_*` settings the silver build passes to dbt ([data-platform/README.md](../../data-platform/README.md#what-silver-holds)).
Defaults are proposals until SolTech answers:

| Variable | Default | Question for SolTech |
|---|---|---|
| `reply_owed_after_hours` | `0` | How soon must a prospect's message be answered before it shows as owed? |
| `prospect_quiet_after_days` | `3` | After how many days without an answer is a prospect "quiet"? |
| `suggest_close_after_days` | `14` | After how many days without an answer should closing be suggested? |

`prospect_quiet_after_days` must be smaller than `suggest_close_after_days`; the build fails otherwise.

## API and dashboard

Lead rows carry `intent`, `waiting_on` and `suggested_action` as of `published_at`
([calendar contract, API and dashboard](google-calendar-v1.md#api-and-dashboard)). **`GET /api/v1/leads/suggested`**
(`limit` 1 to 100, `cursor`, publication metadata, the lead-row shape) lists the leads with a suggested action, in the
rules' order (`demo_upcoming`, then `demo_cancelled`, ..., `prospect_quiet` last), then by clinic name: the dashboard's **Suggested
follow-ups** view, next to Due today (SNX-75). The suggestion is a snapshot but the status is read live, so a lead staff
closed since the last publication leaves the list at once.

Accepting a suggestion is an ordinary audited row edit (`PATCH /clinics/{id}` or `/inquiries/{id}`) that staff review
before saving. The dashboard proposes:

| Suggestion | Proposed edit |
|---|---|
| `demo_upcoming` | Status `awaiting_demo`; next-action date = the demo's date (Asia/Manila) |
| `demo_cancelled` | Status `follow_up_needed`; next-action date = today |
| `demo_follow_up` | Status `follow_up_needed`; next-action date = today |
| `reply_owed` | Next-action date = today |
| `suggest_close` | Status `closed` |
| `prospect_quiet` | Status `follow_up_needed`; next-action date = today |

Only values that differ from the row are sent, with the reason "Accepted suggested follow-up: <suggestion>". The
suggestion itself changes only when the evidence does, at the next silver publication.

## Out of scope for v1

- Demo attendance (whether a demo actually happened). A meeting that has started counts as held; a no-show is a
  staff edit.
- Business hours and holidays: thresholds are elapsed time.
- Changing the Due today rule or `last_contact_at`: meetings and suggestions do not change them
  ([calendar contract, open decisions](google-calendar-v1.md#open-decisions)).
- Closing inquiries (a staff action, SNX-75) and the "Suggested follow-ups" view (SNX-75). *Since December 8, 2026,
  accepting a `suggest_close` suggestion closes the lead as **lost** with reason `no_response`
  ([gold contract](gold-analytics-v1.md)); an inquiry is closed through `POST /api/v1/inquiries/{id}/close`.*
- An LLM-written suggestion (Phase 2 enrichment may *add* a suggestion, never replace these rules). Since December 8,
  2026, the AI summary ([conversation-enrichment-v1](conversation-enrichment-v1.md)) is shown next to these rules and
  never changes `suggested_action`.
