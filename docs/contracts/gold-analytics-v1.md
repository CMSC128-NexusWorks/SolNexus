# Gold analytics contract — v1 (conversion funnel and response times)

Status: scope **decided by the Product Owner on December 8, 2026** for FR-15
([SNX-40](https://jemarcobriz123-1788442076746.atlassian.net/browse/SNX-40) models and API,
[SNX-41](https://jemarcobriz123-1788442076746.atlassian.net/browse/SNX-41) analytics view). It resolves the gold
questions that [phase1-data-api-v1.md](phase1-data-api-v1.md#phase-2-boundaries) left unapproved: the cohort rule,
skipped stages, what `closed` means, the response pairing and business hours. Every threshold is a dbt var, so SolTech
can change it without a code change.

## Why

SolTech's owners ask two questions the lead lists cannot answer: **are we converting leads**, and **are we losing deals
because we reply too slowly?** Gold answers them from evidence the pipeline already holds (message directions and times,
Calendly bookings, staff status changes) instead of from a status snapshot, which can't say *when* a lead moved.

## Principles

- **Evidence, not snapshots.** A stage counts only when an event proves it: a message, a booking, a meeting that
  started, or a staff status change. The current `status_code` alone never makes a conversion.
- **Unknown is null, not zero.** A rate whose denominator is zero is null. An unanswered message has no response time
  (it is counted as unanswered), never 0 seconds. Missing evidence is disclosed in `gold.data_coverage`.
- **One instant.** Gold is built from the **published** silver and evaluated at silver's snapshot time (`as_of` =
  silver `published_at`). `app` rows recorded after that instant are ignored, so silver and gold describe the same moment.
- **Rebuildable.** Gold is dbt tables in the `gold` schema, rebuilt and swapped atomically after every silver
  publication (pipeline `gold_publish`). Nothing in gold is edited by hand or by the API.
- **Import baselines are not transitions.** A status read from the legacy workbook (`origin = 'import_baseline'`) shows
  what the sheet said, not when the clinic got there, so it never times a stage.

## Journeys

The funnel's unit is a **lead journey**: one attempt to win one clinic.

| Journey | Key | Evidence it owns |
|---|---|---|
| Confirmed clinic | `clinic_id` | Messages and meetings linked to the clinic, **plus** everything of the inquiry that was confirmed into it (`lead_inquiries.confirmed_clinic_id`) |
| Inquiry never confirmed (open or closed as lost) | `inquiry_id` | Messages and meetings with the inquiry's exact identity key `(source_channel, source_account_id, external_participant_id)` that fall in the inquiry's window |

**Inquiry window.** One person can open several inquiries over time (a lost prospect who writes again opens a new one).
A message or meeting with an inquiry's identity key belongs to the inquiry whose window contains its time: from that
inquiry's first evidence (its origin message or booking) to the next inquiry's first evidence for the same key. Evidence
before the first inquiry belongs to the first. Silver only attributes evidence to **open** inquiries, so gold does this
attribution itself (`int_journey_messages`, `int_journey_meetings`) and silver's contract is unchanged.

**Channel** is the journey's first touch: `calendly` (a Calendly booking came first), `email` (an inbound email came
first), `outreach` (SolTech wrote first) or `imported` (no conversation at all, e.g. a workbook clinic).

**Cohort** is the Asia/Manila calendar month of the journey's first contact. Journeys with no contact time (imported,
never contacted) are not in any cohort; they are counted in coverage.

## Funnel stages (Product Owner, December 8, 2026)

FR-15 lists *contacted → proposal sent → demo → closed*. SolTech demonstrates the product before it quotes, so the
funnel uses the same stages **in SolTech's order**:

| # | Stage | Reached at (earliest evidence) |
|---|---|---|
| 1 | Contacted | First message in either direction, or the first booking's creation time for a booking-first lead |
| 2 | Demo booked | Earliest of: a meeting's creation time (`silver.meetings.created_at`, else `booked_at`), a staff status change to `awaiting_demo` |
| 3 | Demo held | Start of the first non-cancelled meeting that started by `as_of` (attendance is not tracked; a started meeting counts as held, as in [lead-follow-up-v1](lead-follow-up-v1.md)) |
| 4 | Proposal sent | First staff status change to `proposal_sent` |
| 5 | Won | Closed with outcome `won` as of the snapshot; timed by the close event that still holds (see "Closing") |

**Skipped stages count as passed.** A journey that reached a later stage counts as having reached every earlier stage
("reached this stage or beyond"), which keeps the funnel monotonic. A clinic that signs without a demo still counts in
"Demo held". Times between stages are measured only where both timestamps exist.

**Closing (Product Owner, December 8, 2026).** Closing a lead records an outcome:

- `won`: SolTech won the clinic. Only a confirmed clinic can be won (an unnamed inquiry can't sign a contract).
- `lost`, with a reason: `no_response`, `not_interested`, `price`, `chose_competitor`, `duplicate` or `other` (`other`
  needs a written reason). An inquiry can be closed as lost without naming its clinic
  (`POST /api/v1/inquiries/{id}/close`).

A lead that is reopened (its status leaves `closed`) is open again; its next close decides the outcome. An inquiry is
reopened with `POST /api/v1/inquiries/{id}/reopen`, which clears its `closed_at` and outcome and writes an
`inquiry_reopen` status event (SNX-83). Clinics closed before outcomes existed keep a null outcome and are reported in
coverage as `legacy_closed_without_outcome`.

- **Status and outcome are taken as of the snapshot.** Gold reads `app` minutes after silver's snapshot time, so a
  clinic's current row is rewound: every audited change to `status_code`, `close_outcome` or `lost_reason` made after
  the snapshot is undone from `app.clinic_field_events` (`int_journey_clinics`). An inquiry counts as closed only if
  its `closed_at` is at or before the snapshot.
- **Corrections win.** Staff may change a closed lead's outcome (won to lost, or another lost reason) without
  reopening it. That writes field audits but no new close event, so the outcome and lost reason come from the row as of
  the snapshot, and the close event is only a fallback. The close time stays the original close's.
- **A close is dated only by the event that still holds:** the journey's latest status event, if it is a close. A lead
  that was reopened and then closed again without an event (an import review choosing the workbook's "Closed") has no
  close time and, without an outcome on its row, counts as closed with unknown outcome.

## Response time

The unit is a **customer turn**: one or more inbound messages in a row from the prospect. The turn starts at its first
inbound message and is answered by the next outbound message in the same journey. A follow-up nudge ("any update?")
before SolTech replies is part of the same turn, so it is not an extra unanswered message. *This refines the earlier
rule ("pair to the first outbound before the next inbound"), which would have counted every nudge as unanswered.*

Each turn stores two durations (Product Owner, December 8, 2026):

| Measure | Meaning |
|---|---|
| `wall_seconds` | Plain elapsed time |
| `business_seconds` | Only the time inside business hours: Monday–Saturday, 08:00–18:00 Asia/Manila. A message at 17:50 answered at 08:10 the next working day took 20 business minutes. No public holidays in v1 |

The dashboard shows business hours by default, against a **4-business-hour target** (`within_target`). A turn with no
reply by `as_of` is **unanswered**: counted separately, never given a duration. Messages without a provider event time
are excluded from durations and counted in coverage.

**First response** (speed to lead) runs from the prospect's first touch, an inbound email or a Calendly booking, to
SolTech's first outbound message after it. A journey SolTech started (`outreach`) has no first response. Its bucket, in
business time, feeds the speed-to-lead chart: `under_1h`, `1h_to_4h`, `4h_to_1_business_day` (up to one business day,
10 hours with the defaults), `over_1_business_day`, `no_reply`. A Calendly-first journey's first response is measured
from the booking, so it has no matching turn; `response_turns.is_first_response` marks only an email-first journey's
first turn.

## Settings (dbt vars)

| Var | Default | Meaning |
|---|---|---|
| `business_timezone` | `Asia/Manila` | Time zone for business hours, cohorts, weeks and the heatmap |
| `business_day_start_hour`, `business_day_end_hour` | `8`, `18` | Business hours, local |
| `business_last_isodow` | `6` | Business days are ISO 1 (Monday) to this day (6 = Saturday) |
| `response_target_business_hours` | `4` | Response target |
| `deal_value_php` | `150000` | **Illustrative** value of one won clinic, in PHP. Shown labelled "illustrative" everywhere; SolTech replaces it with real figures |
| `speed_to_lead_maturity_days` | `30` | An open journey counts in speed-to-lead win rates only once its first contact is this old, so young leads aren't counted as losses |
| `kpi_period_days` | `30` | KPI window; each KPI is compared with the window before it |

Airflow passes overrides from optional `GOLD_*` settings (`GOLD_BUSINESS_TIMEZONE`, `GOLD_DEAL_VALUE_PHP`, ...; see
`data-platform/include/solnexus_ingest/gold.py`). dbt validates every value and fails the build, keeping the previous
gold, on a bad one.

## Tables (`gold` schema)

| Table | Grain | Purpose |
|---|---|---|
| `lead_journeys` | One per journey | Channel, cohort, stage timestamps, outcome, lost reason, current stage, first response, days to close, illustrative value |
| `response_turns` | One per customer turn | Turn start, local `week_start`, reply time, `wall_seconds`, `business_seconds`, `within_target`, `is_first_response`, `is_unanswered`; for an unanswered turn `waited_wall_seconds`, `waited_business_seconds` and `is_overdue` (past the target). Untimed messages make no turn; they are counted in `data_coverage` |
| `funnel_monthly` | Cohort month × channel (`all` included) × stage | Journeys reached, rate of cohort, rate from previous stage, median days from previous stage |
| `response_time_weekly` | ISO week (local) × channel (`all` included) | Turns, answered, unanswered, median and p90 in both measures, share within target |
| `speed_to_lead` | First-response bucket × channel (`all` included) | Mature journeys, won, win rate |
| `lost_reasons` | Close month × lost reason | Counts |
| `objections` | Objection code | Journeys whose latest AI insight names it ([conversation-enrichment-v1](conversation-enrichment-v1.md)); codes only, never free text |
| `kpi_summary` | KPI | Current and previous value, unit, period bounds |
| `leads_at_risk` | Open journey waiting on SolTech past the target | Business hours waiting, illustrative value, lead id and record type |
| `inbound_heatmap` | Local day of week × hour | First contacts and inbound messages over the last 90 days |
| `data_coverage` | One per check | What was excluded or unknown, with counts |
| `build_info` | One row | `as_of` and the var values used |

Gold also publishes five internal tables, `int_journey_clinics` (clinic status and outcome as of the snapshot),
`int_journey_inquiries`, `int_journey_messages`, `int_journey_meetings` and `int_journey_status_events`, so an operator
can see why a message or booking landed in a journey and so dbt can unit-test the attribution. The API never reads them.

**Share within target** counts answered turns within the target, over answered turns plus unanswered turns already past
the target. An unanswered turn still inside the target is left out: its outcome is not known yet.

## API

All endpoints are on the authenticated router (401 without a staff session) and read only `gold`.

| Endpoint | Returns |
|---|---|
| `GET /api/v1/analytics/overview?months=6` (1–12) | `publication`, `is_demo_data`, `settings`, `kpis`, `funnel` (all channels and per channel), `speed_to_lead`, `channels`, `lost_reasons`, `objections`, `heatmap`, `coverage` |
| `GET /api/v1/analytics/response-times?weeks=26` (4–52) | `publication` plus weekly rows |
| `GET /api/v1/analytics/at-risk?limit=20` (1–100) | `publication` plus at-risk rows, longest wait first |

`publication` is `{published_at, as_of, is_stale}` for `gold_publish`. Before the first gold build every section is
empty and `published_at` is null, so the dashboard says "analytics not built yet" instead of showing zeros.
`is_demo_data` is true only when the server runs with `DEMO_DATA_LABEL=true` (the synthetic demo stack); the dashboard
then shows a "Demo data (synthetic)" badge.

How the API reads gold:

- **The window** (`months`) is counted back from the month of gold's `as_of`, in the business timezone. The funnel
  sums each stage's `journeys_reached` over the window's cohorts, then derives `rate_of_cohort` and
  `rate_from_previous` from those sums. `channels` (calendly, email, outreach) is read from the same rows: leads, demos
  booked and won per first-touch channel. Medians are not re-aggregated across months, so the overview has none.
- **One statement per response.** Each endpoint reads gold in a single SQL statement, so a gold swap mid-request
  never mixes two builds.
- `kpis` carry `metric`, `unit`, `higher_is_better`, `current_value` and `previous_value`; their shared windows are
  in `kpi_period`. A null value is unknown, never 0.
- After a publication, a missing gold table answers `503 data_unavailable`, never a 500 with SQL in it.

Examples: [fixtures/phase1-api-examples-v1.json](fixtures/phase1-api-examples-v1.json) (`analytics_*` keys).

## Out of scope for v1

- Public holidays and per-staff working hours.
- Calls, Viber and in-person conversations as responses (not ingested).
- Revenue from real contracts: deal value stays an illustrative setting.
- Attribution of won deals to campaigns or referral sources.
