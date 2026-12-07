# Mock Google datasets

Each `<name>.json` file here seeds the mock Google server with one Gmail mailbox and one Google Calendar, plus a list of
**scripted changes** that tests replay to exercise incremental sync. The mock loads the file named by `MOCK_DATASET`
(default `synthetic_soltech`). It refuses to start if the file is invalid or a scripted change cannot apply.

**Everything is synthetic.** People, clinics, addresses and links are invented and use `example.test` domains only, as
the repo's data rules require ([AGENTS.md](../../../../AGENTS.md)). A unit test fails if any other email domain appears.
Product details (SolTech's YAKAP EMR, plans, demo, support channels) are paraphrased from soltech.ph as of November 2026,
so the conversations read like real SolTech sales mail.

## `synthetic_soltech.json` at a glance

| | Count | Notes |
|---|---|---|
| Messages | 16 seeded, +1 scripted | Mailbox `sales@soltech.example.test`; history IDs start after `104000` |
| Calendar events | 8 seeded (13 stored), +1 scripted | Calendar owner `sales@soltech.example.test`, calendar time zone `Asia/Manila` |
| Scripted changes | 6 | New mail, a deletion, a reschedule, two cancellations, a new booking |

### Who is in it

| Clinic (invented) | Location | Story | Tests |
|---|---|---|---|
| Reyes Family Clinic | Imus, Cavite | Asks about pricing, eKonsulta import and staff accounts; SolTech replies; she books a Calendly demo, which is later rescheduled | A 3-message thread (inbound, outbound, inbound) threaded with `In-Reply-To`; a reschedule creating a new event version |
| Northpoint Medical Clinic | 3 branches, Cebu | Asks about multi-clinic reporting and Enterprise pricing; gets an all-day onboarding visit and a weekly go-live series | A first contact with no reply yet; an all-day event; a weekly series with one occurrence cancelled |
| Peña Pediatrics | Quezon City | Taglish inquiry about offline mode and training; books a demo, then cancels it | Non-ASCII name and subject (RFC 2047 encoding); a cancelled event |
| Villanueva Medical Clinic | Iloilo City, managed from California | The owner's son writes and books in Pacific time; a weekly onboarding sync runs over the US daylight-saving change | An email `Date` with a `-08:00` offset; an event in another time zone; a series whose UTC offset changes |
| Sunrise Family Health Center | Davao City | Scripted: new lead from Facebook, then books a demo | Incremental sync of new mail and a new booking from the same person (one shared inquiry) |

### Messages

| ID | Thread | Labels | From → to | What it is | Should the master ingest it? |
|---|---|---|---|---|---|
| `msg-001` | `thr-001` | INBOX | Reyes → SolTech | Pricing / migration inquiry | Yes, inbound first contact |
| `msg-002` | `thr-001` | SENT | SolTech → Reyes | Reply: Basic plan, eKonsulta import, demo link | Yes, outbound |
| `msg-003` | `thr-002` | INBOX, UNREAD | Northpoint → SolTech | Multi-branch and pricing question | Yes, inbound first contact |
| `msg-004` | `thr-003` | INBOX, CATEGORY_PROMOTIONS | Newsletter → SolTech | Industry newsletter with `List-Unsubscribe` / `List-Id` (deleted by a scripted change) | Selection: skip, `automated` |
| `msg-005` | `thr-002` | DRAFT | SolTech → Northpoint | Unsent Enterprise quote | No: drafts are skipped |
| `msg-006` | `thr-004` | SPAM | Fake "accreditation" sender | Phishing spam | No: spam is skipped |
| `msg-007` | `thr-005` | INBOX | SolTech onboarding → SolTech sales | Internal demo prep | Selection: skip, `internal_only` |
| `msg-008` | `thr-006` | INBOX | Peña → SolTech | Taglish inquiry, non-ASCII name | Yes, inbound first contact |
| `msg-009` | `thr-001` | INBOX | Reyes → SolTech | "I booked the demo" | Yes, same identity as `msg-001` |
| `msg-010` | `thr-007` | INBOX | Villanueva (California) → SolTech | Inquiry sent with a `-08:00` time | Yes, inbound first contact |
| `msg-012` | `thr-009` | INBOX, CATEGORY_UPDATES | Calendly → SolTech | "New Event" booking notification, `Auto-Submitted: auto-generated` | Selection: skip, `automated` (the calendar carries the booking) |
| `msg-013` | `thr-010` | INBOX | Vendor billing → SolTech | Hosting invoice | Selection: skip, `excluded_sender` when its domain is in `GMAIL_EXCLUDED_SENDERS` |
| `msg-014` | `thr-011` | INBOX, CATEGORY_PROMOTIONS | Expo organizer → SolTech | Booth sales, no list headers | Selection: skip, `gmail_category` |
| `msg-015` | `thr-001` | INBOX | Reyes → SolTech | Out-of-office auto-reply in her thread, `Auto-Submitted: auto-replied` | Selection: include, `known_thread` (it would otherwise be `automated`) |
| `msg-016` | `thr-012` | INBOX, `Label_SolNexus` | Clinic network (no-reply) → SolTech | Automated referral a staff label marks as relevant | Selection: include, `include_label` when `GMAIL_INCLUDE_LABEL_ID=Label_SolNexus` |
| `msg-017` | `thr-013` | SENT | SolTech → unknown clinic | Sales outreach | Selection: include, `external_contact`; no inquiry (outbound) |

The "Selection" decisions follow [the Gmail selection contract](../../../../docs/contracts/gmail-selection-v1.md)
(SNX-77), with `GOOGLE_INTERNAL_DOMAINS=soltech.example.test`, `GMAIL_EXCLUDED_SENDERS=cloudhost-vendor.example.test`
and `GMAIL_INCLUDE_LABEL_ID=Label_SolNexus` (how the contract tests and their master are configured): a full sync
stores 9 messages and records 6 skips (the draft and one per noise rule; spam is never listed). A first contact whose
person already booked a demo is a `known_participant` instead of an `external_contact`, once calendar ingestion has
opened that booking's inquiry.

Extra headers (`headers` in the file) are rendered into the message like real mail and served by `format=metadata`.

Messages are rendered once to RFC 822 bytes, deterministically (same file, same bytes), because the master treats a
replayed message whose bytes differ as a discrepancy.

### Calendar events

Bookings carry the answers to **SolTech's real booking form** (Calendly, "Book your free demo"): Name, Email,
Clinic/Hospital Name and Cellphone/Contact Number, all required, plus optional guests. Each description has the event
name ("30 Minute Meeting"), a Meet link, `Invitee:` / `Invitee Email:` lines, a `Guests:` list when there are guests,
the two form answers, cancel/reschedule links and the marker "Powered by Calendly.com". Contact numbers are
placeholders (`0917 000 01xx`).

**The description layout is assumed, not yet verified.** Calendly writes the invitee's answers into the Google event
it creates, but the exact layout on SolTech's account must be checked on the live account (SNX-72; calendar contract,
"SolTech's booking form"). When it is, update these four descriptions to match, since the master's parser reads them.

| ID | When | Kind | Should the master ingest it? |
|---|---|---|---|
| `evt-calendly-reyes-demo` | 2026-12-02 10:00 Manila (rescheduled to 12-04 15:00) | Calendly demo | Yes: external attendee |
| `evt-calendly-villanueva-demo` | 2026-12-03 17:00 Los Angeles (= 12-04 09:00 Manila) | Calendly demo, other time zone, **with a guest** (the clinic manager) | Yes. Two external attendees, but the identity is the invitee, never the guest |
| `evt-calendly-pena-demo` | 2026-12-03 14:00 Manila (cancelled) | Calendly demo | Yes, including the cancellation |
| `evt-northpoint-onboarding-day` | 2026-12-07, all day | Onboarding visit | Yes |
| `evt-northpoint-golive-weekly` | Weekly from 2026-12-02 14:00 Manila, 4 times (12-16 cancelled) | Recurring series | Yes, as 4 occurrences |
| `evt-villanueva-weekly-dst` | Weekly from 2027-03-04 17:00 Los Angeles, 3 times | Series across daylight saving | Yes, as 3 occurrences |
| `evt-internal-standup` | 2026-12-01 09:00 Manila | Internal meeting | **No**: no external attendee |
| `evt-personal-block` | 2026-12-01 13:00 Manila | Personal work block | **No**: no attendees |

The ingest column follows the [calendar contract](../../../../docs/contracts/google-calendar-v1.md): only events with at
least one attendee outside SolTech's domains.

### Scripted changes, in order

| # | Change | What it exercises |
|---|---|---|
| 0 | `add_message` `msg-011` from Sunrise | Gmail incremental sync picks up new mail |
| 1 | `delete_message` `msg-004` | Gmail history reports a deletion |
| 2 | `reschedule_event` Reyes demo to 12-04 15:00 | A new event version: new `etag`, `sequence` + 1, same ID |
| 3 | `cancel_event` Peña demo | A cancellation reaches incremental sync as `status: cancelled` |
| 4 | `cancel_event` `evt-northpoint-golive-weekly_20261216T060000Z` | Cancelling one occurrence leaves the rest of the series |
| 5 | `add_event` Sunrise demo | A booking from the same person as new mail (one inquiry, not two) |

## `soltech_demo.json`: the six-month demo dataset

The final-presentation demo's mailbox and calendar (SNX-67): about 155 invented leads over 26 weeks, around 900
messages and 130 meetings (demo bookings and onboarding visits), plus newsletters, vendor invoices, internal mail,
Calendly notifications and spam that the master must skip.

- **Generated, never edited by hand.** `python demo/generate_soltech_demo.py` writes it together with
  `demo/soltech_demo_history.json` (the staff actions over the same months). CI runs it with `--check`, so a change
  to the generator without regenerating fails the build.
- **Its story is designed:** SolTech replies slowly in weeks 1 to 13 and fast in weeks 14 to 26, and faster first
  replies win more often. The presentation calls it illustrative synthetic data.
- **It is meant to be shifted:** the demo stack sets `MOCK_TIME_SHIFT=whole_weeks`, so the history ends in the current
  week. Subjects and bodies contain weekday names but no dates.
- **Bookings carry `booked_at`** (and a few `cancelled_at`), so gold sees when each demo was booked.

How the demo uses it: [docs/demo-runbook.md](../../../../docs/demo-runbook.md).

## How the mock turns the file into Google data

- **Recurring events** are stored as expanded occurrences, never as the series itself, because the master reads with
  `singleEvents=true`. Occurrence IDs follow Google's format: `<series id>_<start in UTC>`, e.g.
  `evt-northpoint-golive-weekly_20261209T060000Z` (`_<YYYYMMDD>` for all-day series).
- **Times:** an event time is either `{"date": "2026-12-07"}` (all day) or a local `date_time` with no offset plus an
  IANA `time_zone`. Series repeat in local wall-clock time, so a 17:00 Los Angeles meeting stays at 17:00 after daylight
  saving starts and its UTC offset changes from `-08:00` to `-07:00`. Message `sent_at` values must carry an offset.
- **Versions:** every event write gets the next calendar change number, a new `etag` and `updated` time. Seeded
  versions use `seeded_at` as their time, so seeding is deterministic.
- **Booking times (optional):** an event's `booked_at` becomes its first version's `created`/`updated` instead of
  `seeded_at`, and `cancelled_at` adds a second, cancelled version at that time (single events only). Seeded writes are
  numbered in time order. A months-long history needs them: gold times "demo booked" from `created`, so without them
  every booking would look booked on the seed day. A full sync never returns a booking cancelled before it, as in
  Google.
- **Moving to the current week:** with `MOCK_TIME_SHIFT=whole_weeks` every time in the file (and every scripted change,
  including occurrence IDs) moves forward by whole weeks so the data ends in the current week. Write datasets with
  that in mind: put dates in times only, never in subjects or bodies ("Thursday's demo", not "the Dec 3 demo").

## Adding or editing a dataset

1. Copy `synthetic_soltech.json` to `<new_name>.json` (lowercase letters, digits and `_` only) and edit it.
2. Keep every address on an `example.test` domain and every person and clinic invented.
3. Start the mock with `MOCK_DATASET=<new_name>`. If anything is wrong, it lists every problem with the field or the
   scripted change's position, and does not start.
4. Run the mock's tests: `docker compose --profile test run --rm google-workspace-mock-tests`.

The schema lives in [`mock_dataset.py`](../mock_dataset.py): unknown fields are errors, and the only supported
recurrence rules are `RRULE:FREQ=DAILY;COUNT=n` and `RRULE:FREQ=WEEKLY;COUNT=n`.
