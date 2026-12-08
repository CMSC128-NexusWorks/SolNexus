# Demo cancelled follow-up (SNX-82) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Suggest "Demo cancelled: offer a new time" for an open lead whose latest demo was cancelled and who has heard
nothing from SolTech since.

**Architecture:** One new first-match rule (`demo_cancelled`, rule 2) in `silver.leads`. The API only learns its sort
rank; the dashboard learns its label and proposed edit. No migration, no new column.

**Tech Stack:** dbt (Postgres), FastAPI/SQL, React + TypeScript (Vitest), MSW mocks.

**Spec:** `docs/superpowers/specs/2026-12-09-demo-cancelled-follow-up-design.md`

## Global Constraints

- Code value `demo_cancelled`; rule order: `demo_upcoming`, `demo_cancelled`, `demo_follow_up`, `reply_owed`,
  `suggest_close`, `prospect_quiet`.
- Label "Demo cancelled"; reason "The prospect's demo was cancelled and nothing was sent since: offer a new time."
- Accepting proposes status `follow_up_needed` and next-action date = today (Asia/Manila), like `prospect_quiet`.
- Cancellation time = the cancelled meeting's `last_changed_at`.
- Synthetic data only (`example.test`, invented clinic names). Commits `feat(snx-82)`, then `test(snx-82)`, then `docs(snx-82)`.

## Review Focus

1. A Calendly reschedule (old event cancelled, new one booked): must show `demo_upcoming`, not `demo_cancelled`. Pinned in Task 1.
2. A cancelled meeting with no start time (Google's minimal cancellation of a never-timed event): counts as after the last held demo. Pinned in Task 1.
3. A later demo held after an earlier cancellation: must not resurface the old cancellation. Pinned in Task 1.
4. An outbound message at the exact cancellation instant: counts as SolTech having written (`>=`), like `waiting_on`. Pinned in Task 1.
5. An unknown action reaching the API sort: it would get a NULL rank and break keyset paging. Task 2 pins that the rank covers exactly the dbt accepted values.

---

### Task 1: `demo_cancelled` in silver.leads

**Files:**
- Modify: `data-platform/dbt/models/silver/leads.sql` (new CTE after `lead_meetings`, a join in the final select, new `case` branch after `demo_upcoming`, comment)
- Modify: `data-platform/dbt/models/silver/silver.yml:162` (accepted values)
- Test: `data-platform/dbt/models/silver/_unit_tests.yml` (new unit test)

**Interfaces:**
- Produces: `silver.leads.suggested_action` may be `'demo_cancelled'`.

- [ ] **Step 1: Write the unit test `leads_suggest_offering_a_new_time_after_a_cancelled_demo`**, modelled on
  `leads_suggested_actions_first_match_wins` (same empty inputs, `as_of: '2026-12-01 00:00:00+00'`), clinics `21…01`–`21…07`:

  | Clinic | Meetings (status, starts_at, last_changed_at) | Messages | Expect |
  |---|---|---|---|
  | 01 Cancelled | cancelled 11-28, changed 11-26 | outbound 11-20 | `demo_cancelled` |
  | 02 Rebooked | cancelled 11-28 (changed 11-26) + scheduled 12-05 | — | `demo_upcoming` |
  | 03 Answered | cancelled 11-28, changed 11-26 | outbound 11-27 | not `demo_cancelled` (expect `prospect_quiet`) |
  | 04 Held later | cancelled 11-10 (changed 11-08) + scheduled 11-25 | outbound 11-20 | `demo_follow_up` |
  | 05 Closed | cancelled 11-28, changed 11-26; status `closed` | — | null |
  | 06 No start | cancelled, starts_at null, changed 11-26 | — | `demo_cancelled` |
  | 07 Same instant | cancelled 11-28, changed 11-26 00:00 | outbound 11-26 00:00 | not `demo_cancelled` (expect `prospect_quiet`) |

- [ ] **Step 2: Implement.** CTE `lead_cancellations(record_type, lead_id, last_cancelled_at)`:
  `max(m.last_changed_at)` over `meetings` with `status = 'cancelled'` and `record_type is not null`, left-joined to
  `lead_meetings`, keeping rows where `lm.last_meeting_at is null or m.starts_at is null or m.starts_at > lm.last_meeting_at`.
  Left-join it only in the final select (`left join lead_cancellations as lc on lc.record_type = signals.record_type
  and lc.lead_id = signals.lead_id`), beside `lead_insights`, so it never becomes a public column of `silver.leads`.
  Branch: `when lc.last_cancelled_at is not null and (last_outbound_at is null or last_outbound_at < lc.last_cancelled_at) then 'demo_cancelled'`.
  Add `'demo_cancelled'` to `silver.yml` accepted values, in rule order.
- [ ] **Step 3: Verify.** dbt CI job (`dbt build` + unit tests on an empty migrated DB). Locally only if Docker is up:
  `data-platform/README.md#tests`. Expected: the new test and `leads_suggested_actions_first_match_wins` pass.
- [ ] **Step 4: Commit** `feat(snx-82): suggest offering a new time after a cancelled demo` (model + yml), then
  `test(snx-82): cover cancelled, rebooked, answered and later-held demos` (unit test).

### Task 2: API rank

**Files:**
- Modify: `api/app/leads/repository.py:62-63` (`SUGGESTED_ACTION_RANK`)
- Test: `api/tests/test_lead_meetings.py` (pure test, no DB)

**Interfaces:**
- Consumes: Task 1's value set.

- [ ] **Step 1: Test `test_the_suggested_rank_follows_the_contracts_rule_order`**: parse the `WHEN '<code>' THEN '<n>'`
  pairs from `SUGGESTED_ACTION_RANK`; assert codes ordered by rank `==` `["demo_upcoming", "demo_cancelled",
  "demo_follow_up", "reply_owed", "suggest_close", "prospect_quiet"]` and ranks are `"1"`..`"6"`.
- [ ] **Step 2: Implement** the new rank; run `docker compose run --rm api pytest tests/test_lead_meetings.py -k rank`
  (or CI **Backend**). Expected: PASS.
- [ ] **Step 3: Commit** `feat(snx-82): sort cancelled demos second in suggested follow-ups` + `test(snx-82): …`.

### Task 3: Dashboard

**Files:**
- Modify: `web/src/lib/api/types.ts:81-82` (`SuggestedAction`)
- Modify: `web/src/features/leads/follow-up.ts` (`SUGGESTED_ACTIONS` entry, `acceptChanges` case)
- Modify: `web/src/mocks/handlers.ts` (`order`), `web/src/mocks/data.ts` (one synthetic lead with `demo_cancelled`)
- Test: `web/src/features/leads/follow-up.test.ts`, `web/src/features/leads/meetings-and-follow-ups.test.tsx`

- [ ] **Step 1: Tests.** Add `["demo_cancelled", { status_code: "follow_up_needed", next_action_date: "2026-12-02" }]`
  to the `it.each`; assert `SUGGESTED_ACTIONS.demo_cancelled.label === "Demo cancelled"`; in the page test, the mock
  lead appears second in Suggested follow-ups with "Demo cancelled".
- [ ] **Step 2: Implement**; run `npm run typecheck && npm run lint && npx vitest run --no-file-parallelism` in `web/`. Expected: all pass.
- [ ] **Step 3: Commit** `feat(snx-82): show the demo-cancelled suggestion on the dashboard` + `test(snx-82): …`.

### Task 4: Contract

**Files:** Modify `docs/contracts/lead-follow-up-v1.md` (rule table and numbering, order sentence, accept table).

- [ ] **Step 1:** Insert rule 2 with the spec's wording, renumber 3–6, add the accept row; commit `docs(snx-82): add the demo-cancelled rule to the follow-up contract`.
