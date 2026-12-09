# Demo cancelled: offer a new time (SNX-82)

Short design. Approved approach: JP, December 9, 2026.

## Intent

A prospect who cancels a booked demo, often over a schedule conflict, is still worth contacting: a new time, a later
appointment, or a check-in. Today the cancelled meeting shows in the lead's meetings list, but nothing prompts staff:
the lead keeps its status (e.g. "Awaiting demo"), its next meeting goes blank, and without a follow-up date it never
reaches Due today. The goal is that it shows up in **Suggested follow-ups** until someone acts.

- **Goal:** every open lead whose latest demo was cancelled, and who has heard nothing from SolTech since, is suggested
  as "Demo cancelled: offer a new time".
- **Non-goals:** knowing who cancelled (Google Calendar doesn't say); emailing the prospect automatically; changing the
  lead's status without staff.
- **Anti-goal:** the suggestion lingering after staff have acted (rebooked or written to them).

## Approaches

1. **New suggested-follow-up rule (chosen).** One more rule in the existing first-match list. It reuses the
   Suggested follow-ups view, its accept-as-audited-edit flow and its ordering. The lead stays open.
2. **"Not now" status that hides the lead until a revisit date.** A new status code touches the API contract, the gold
   funnel and the workbook import. Heavier, and it hides the lead instead of prompting.
3. **Close as lost with a "timing" reason.** It counts against the funnel and, for inquiries, removes the lead from
   every list (see SNX-83).

## The rule

New suggested action `demo_cancelled`, inserted as **rule 2**, right after `demo_upcoming`:

| # | Code | Matches when | What staff should do |
|---|---|---|---|
| 1 | `demo_upcoming` | `next_meeting_at` is set | Prepare for the demo |
| **2** | **`demo_cancelled`** | **A cancelled meeting was scheduled after the last held one (or none was held), and SolTech has sent nothing since it was cancelled** | **Offer a new time** |
| 3 | `demo_follow_up` | … (unchanged, renumbered) | |

- **Cancellation time** is the meeting's `last_changed_at` (the cancelled version's provider update time).
- **"Scheduled after the last held one"** keeps an old cancellation from resurfacing once a later demo has taken place.
  A cancelled meeting with no start time counts as after.
- **After `demo_upcoming`:** a rebooked demo (Calendly's reschedule is a cancellation plus a new booking) shows as
  upcoming, not cancelled.
- **Before `demo_follow_up`:** if a demo was held and a later meeting was cancelled, the cancellation is the newer fact.
- **Ends when** SolTech sends any message after the cancellation, a new meeting is booked, or staff close the lead
  (closed leads get no suggestion).

## Accepting it

Proposed audited edit, like `prospect_quiet`: status `follow_up_needed`, next-action date = today. The lead then sits
in Due today until staff reschedule or close it.

## What changes

| Layer | Change |
|---|---|
| `silver.leads` (dbt) | A `lead_cancellations` CTE (latest qualifying cancellation per lead) and the new `case` branch. `silver.yml` accepted values. dbt unit tests: cancelled only → suggested; cancelled then rebooked → `demo_upcoming`; cancelled then SolTech emailed → not suggested; held demo after the cancelled one → not `demo_cancelled`; closed → none |
| API | The `ORDER BY` rank in `api/app/leads/repository.py` gains `demo_cancelled` as 2 and shifts the rest |
| Frontend | `SuggestedAction` in `types.ts`, a label and reason in `follow-up.ts`, the accept edit, mocks and tests |
| Docs | `docs/contracts/lead-follow-up-v1.md`: rule table, order, accept table |

No migration and no new column: the cancellation time stays inside the model.

## Calls made by Claude (check these)

- **Wording:** label "Demo cancelled", reason "The prospect's demo was cancelled and nothing was sent since: offer
  a new time."
- **No age limit:** an old cancellation nobody acted on stays suggested until someone writes, rebooks or closes the
  lead, like `demo_follow_up` today.
- **Either side cancelling** counts. If SolTech cancelled, they usually email the prospect, which ends the suggestion.
