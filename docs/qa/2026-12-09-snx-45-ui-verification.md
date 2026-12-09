# UI verification: keyboard, responsive tables and error states (SNX-45)

**Date:** 2026-12-09
**Build:** `main` at `46486cf` (after #38, the Sol design and table fit), plus the fix on this branch.
**Browser:** Chromium (Playwright), mock mode (`VITE_USE_MOCKS=true`), synthetic data only.

This is mock-mode evidence. It covers the dashboard's own behaviour, not the live API, Google data or a deployed host. Those stay with SNX-43, SNX-44 and SNX-47.

## Journeys covered

| Journey | Route |
|---|---|
| Sign in | `/login` |
| Due today, Needs clinic name, Suggested follow-ups, All leads (search, status filter, edit row) | `/` |
| Clinic page with history | `/leads/{clinic_id}` |
| Inquiry page (unknown name, Email to ask) | `/leads/{inquiry_id}` |
| Add clinic | `/leads/new` |
| Analytics | `/analytics` |
| Upload workbook | `/imports` |
| Import results | `/imports/{batch_id}` |

## Keyboard

- **Sign in:** done with the keyboard alone. The Email field is the first Tab stop, Tab moves to Password, and Enter signs in.
- **Tab order:** on every page above, Tab visits every control in reading order and returns to the start.
  - Every Tab stop showed a visible focus ring.
  - No stop was invisible.
- **Analytics charts:**
  - **What happens:** the funnel steps, reply-time buckets, lost reasons, objections and the reply-time chart are focusable on purpose. Keyboard and screen-reader users can read each value, and each one shows a focus ring.
  - **Cost:** this adds 24 Tab stops.
  - **Decision:** it's the current design, not a defect.
- **Import review (SNX-66, PR #40):** deciding a group and resolving a field conflict were done with Tab, the arrow keys, Space and Enter.

## Widths

Tested at 1366, 1280, 1024, 768 and 390px wide. For each width the check counted three things:
- page overflow: the page itself scrolls sideways;
- table overflow: a table is wider than its frame;
- cell overflow: a cell's content is wider than the cell.

| Width | Result |
|---|---|
| 1366, 1280, 1024 | No page, table or cell overflow on any page. The top bar is one line. |
| 768 | **Before:** Suggested follow-ups scrolled sideways, and badges spilled into the next column. **After the fix:** no table scrolls sideways and no cell overflows on the dashboard or the inquiry page. The import results' held-rows table scrolls inside its own frame. |
| 390 | The lead tables overflow and the top bar takes two lines. **Not fixed: phones are not a target.** The two SolTech staff work on laptops, and a phone layout (rows as cards) would be a new feature. |

**Defect fixed (this branch):** at 768px, three elements couldn't wrap: the AI urgency badge, the "Proposed · from booking form" badge, and the **Accept suggestion** button. The badges overlapped the next column, and the button pushed Suggested follow-ups into a sideways scroll. All three now wrap where they're used in the tables. The shared Badge and Button components are unchanged.

## States

Each state was triggered through the mock's scenario picker.

| State | What staff see |
|---|---|
| Loading | "Loading leads…" (status) |
| Nothing due | "No leads due today." (status) |
| No leads | "No leads yet." (status) |
| API failure | After one automatic retry (about 4 seconds), "Couldn't load data" and "Pipeline status unavailable", each with **Retry** |
| Session expired | Sent to Sign in, with "Your session expired." (alert) |
| Pipeline failed | "A pipeline run failed. Showing the last successful publication…" (alert) |
| Stale data | "Lead data may be stale. The last published snapshot is older than 120 minutes…" (alert) |
| Analytics not built | "Analytics aren't built yet", with when they'll appear |
| Analytics with too little data | "Not enough data yet…" on each rate, and an empty message per chart |
| Row validation error | Covered by `review-regressions.test.tsx`: the field error is tied to its input, and the typed value is kept |

## Contrast

On the dashboard, the inquiry page, Analytics, Upload and Add clinic, every text element was measured against its actual background. Nothing fell below WCAG AA: 4.5:1 for body text, 3:1 for large text.

## Checks

```
cd web && npm run typecheck && npm run lint && npm run test && npm run build
```

Typecheck, lint and the build pass, and all 106 tests pass.
