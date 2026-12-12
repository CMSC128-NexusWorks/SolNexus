# SNX-87 PR 1: table layout Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make lead status visible at a glance, align the four dashboard tables, and make the lines inside grouped cells distinguishable. This covers SNX-88, SNX-89 and SNX-90.

**Architecture:**
- A `StatusPill` component replaces the plain `statusLabel()` text wherever a status is shown.
- A shared `lead-cells.tsx` holds four things that both `LeadTable` and `SuggestedFollowUps` use: the column widths, the Clinic / contact cell, the Next cell and the Last contact cell. One definition means the tables can't drift apart again.
- No API or contract change.

**Tech Stack:** React 19, TypeScript, Tailwind v4, shadcn/ui `Badge` and `Table`, lucide-react, Vitest with Testing Library, and the MSW mock API.

**Spec:** `docs/superpowers/specs/2026-12-13-dashboard-hci-design.md`, section "PR 1: table layout".

## Global Constraints

- Keep the five grouped columns. Headings:
  - Lead tables: `Clinic / contact` · `Status` · `Next` · `Last contact` · `Actions`
  - Suggested follow-ups: `Clinic / contact` · `Suggestion` · `Next` · `Last contact` · `Actions`
- Every table uses the widths `22% · 22% · 22% · 16% · 18%`, from one constant.
- Nothing scrolls sideways at 768px.
- Status text is always present in the pill. Colour is never the only signal, and every pill meets WCAG AA contrast.
- Missing values show as muted italic text: `No contact person`, `No phone`, `No email`, `Not scheduled`, `No next step`, `No meeting booked`.
- The clinic name has no icon.
- The AI urgency pill keeps `(AI)` and its tooltip.
- Comments explain purpose and non-obvious choices (AGENTS.md).

## Review Focus

1. **A lead with no contact person, phone or email.** All three lines still render, as placeholders, and nothing collapses. Test: Task 2, `shows a placeholder line for every missing contact value`.
2. **An inquiry with an AI urgency in Suggested follow-ups.** The pill is in the Suggestion cell, never in the clinic cell (this is the bug that was reported). Test: Task 3, `puts the urgency pill in the Suggestion column`.
3. **A closed lead.** The pill still reads "Closed · Lost (No response)", so the existing SNX-83 assertions hold. Test: Task 1, `labels a lost lead with its reason`, plus the existing `closed-leads.test.tsx`.
4. **An overdue open lead.** The Overdue marker moves to the follow-up line in Next, and a closed lead with an old date shows none. Test: Task 2, `marks an overdue follow-up on its date line`.
5. **A lead with no status.** It reads "Unknown" in a dashed pill and must not crash on a null status. Test: Task 1, `shows Unknown for a lead without a status`.

---

### Task 1: Status pill (SNX-88)

**Files:**
- Create: `web/src/features/leads/status-pill.tsx`
- Create: `web/src/features/leads/status-pill.test.tsx`
- Modify: `web/src/features/leads/lead-table.tsx` (Status cell: `statusLabel(row)` becomes `<StatusPill row={row} />`)
- Modify: `web/src/features/leads/clinic-header-card.tsx` (the Status `dd`, same swap)

**Interfaces:**
- Consumes: `statusLabel(row: LeadRow): string` from `status-label.ts`, which stays and still supplies the text.
- Produces: `StatusPill({ row }: { row: LeadRow }): JSX.Element`, with `data-status` set to `row.status_code ?? "unknown"`, plus `-won` or `-lost` for a closed lead with an outcome.

| Status | Classes (light) | Icon |
|---|---|---|
| contacted | `bg-blue-50 text-blue-800 border-blue-200` | `Phone` |
| proposal_sent | `bg-violet-50 text-violet-800 border-violet-200` | `FileText` |
| awaiting_demo | `bg-amber-50 text-amber-900 border-amber-200` | `CalendarClock` |
| follow_up_needed | `bg-orange-50 text-orange-900 border-orange-200` | `Bell` |
| closed, won | `bg-green-50 text-green-800 border-green-200` | `Check` |
| closed, lost or no outcome | `bg-muted text-muted-foreground border-border` | `X` |
| null | `border-dashed border-muted-foreground/50 text-muted-foreground bg-transparent` | none |

- [ ] **Step 1: Write the failing tests** in `status-pill.test.tsx`. Render `<StatusPill row={...} />` with partial `LeadRow` fixtures (cast `as LeadRow`):
  - `labels each status in words`: `contacted` gives text "Contacted" and `data-status="contacted"`.
  - `labels a lost lead with its reason`: `closed` + `lost` + `no_response` gives "Closed · Lost (No response)" and `data-status="closed-lost"`.
  - `labels a won lead`: gives "Closed · Won" and `data-status="closed-won"`.
  - `shows Unknown for a lead without a status`: `status_code: null` gives "Unknown", `data-status="unknown"`, and no `svg` inside the pill.
- [ ] **Step 2: Run** `npx vitest run src/features/leads/status-pill.test.tsx`. Expected: FAIL (module not found).
- [ ] **Step 3: Implement `StatusPill`** with `Badge variant="outline"`, the classes and icon from the table, and the text from `statusLabel(row)`. Icons are `aria-hidden`. Add `h-auto whitespace-normal` so a long lost reason wraps inside the column, as the urgency badge already does (SNX-45).
- [ ] **Step 4: Swap it into the two callers.** Run `npx vitest run src/features/leads`. Expected: PASS, including `closed-leads.test.tsx`, because the text is unchanged.
- [ ] **Step 5: Commit** `feat(snx-88): show each lead status as a coloured pill with an icon` (component and callers), then `test(snx-88): cover the status pill's labels and unknown state` (the test file).

### Task 2: Shared columns and icon-labelled cells (SNX-89)

**Files:**
- Create: `web/src/features/leads/lead-cells.tsx`
- Create: `web/src/features/leads/lead-cells.test.tsx`
- Modify: `web/src/features/leads/lead-table.tsx`
- Modify: `web/src/features/leads/suggested-follow-ups.tsx`

**Interfaces:**
- Consumes: `LeadRow`, `formatDateTime`, `manilaDate`, `LeadLink`, `Badge`.
- Produces (all exported from `lead-cells.tsx`):
  - `LEAD_COLUMN_WIDTHS = ["w-[22%]", "w-[22%]", "w-[22%]", "w-[16%]", "w-[18%]"] as const`
  - `LeadTableHeader({ second }: { second: "Status" | "Suggestion" })`: renders the `TableHeader` row.
  - `IconLine({ icon, children, missing }: { icon: LucideIcon; children?: ReactNode; missing: string })`: one line with a fixed-width icon gutter. When `children` is null, undefined or `""`, it renders `missing` in `italic text-muted-foreground`.
  - `ClinicContactCell({ row }: { row: LeadRow })`: the name link (bold, no icon); the proposed badge and "Clinic name not confirmed yet" when `!clinic_name && proposed_clinic_name`; `User`, `Phone` and `Mail` lines; then "Staff changes pending sync" when `pending_projection`.
  - `NextCell({ row }: { row: LeadRow })`: a `Calendar` line `Follow up on <date>` (or `Not scheduled`) with an `Overdue` marker (`AlertCircle`, `text-destructive`) when the lead is open and its date is before today in Manila; an `ArrowRight` next-step line; a `Clock` next-meeting line.
  - `LastContactCell({ row }: { row: LeadRow })`: today's timestamp and channel content, without the Overdue marker, which moved to `NextCell`.

- [ ] **Step 1: Write the failing tests** in `lead-cells.test.tsx`, rendering each cell inside `<table><tbody><tr>` and wrapping `LeadLink` cells with a `MemoryRouter`:
  - `shows a placeholder line for every missing contact value`: with `contact_person`, `contact_number` and `email` all null, the cell shows "No contact person", "No phone" and "No email".
  - `shows the contact values when present`: "Dr. Example Person", "0917 000 0000", "person@example.test".
  - `marks an overdue follow-up on its date line`: an open lead with `next_action_date: "2000-01-01"` gives a line containing both "2000-01-01" and "Overdue". A closed lead with the same date has no "Overdue".
  - `shows placeholders in Next`: with every value null, the cell shows "Not scheduled", "No next step" and "No meeting booked".
  - `uses the same column widths in every table`: render `<LeadTableHeader second="Status" />` and `<LeadTableHeader second="Suggestion" />`. Each one's `columnheader` classNames contain `LEAD_COLUMN_WIDTHS` in order.
- [ ] **Step 2: Run** `npx vitest run src/features/leads/lead-cells.test.tsx`. Expected: FAIL (module not found).
- [ ] **Step 3: Implement `lead-cells.tsx`** from the Interfaces above.
  - The icon gutter is `inline-flex items-start gap-1.5` with the icon at `mt-0.5 size-3.5 shrink-0 text-muted-foreground`, so wrapped text stays aligned.
  - Keep the existing `font-mono text-xs` on the follow-up date.
- [ ] **Step 4: Use the cells in both tables.**
  - `LeadTable` and `SuggestedFollowUps` use `LeadTableHeader` and the three cells. The Suggestion cell and the actions stay table-specific.
  - Rows get `hover:bg-muted/40`, and cells change `p-3` to `px-3 py-4`.
  - Add `flex flex-col items-start gap-2` to the Actions cell so several actions stack.
  - Run `npx vitest run src/features/leads`. Expected: PASS. If an existing test asserted the moved Overdue marker or the old missing-email behaviour, update its expectation to the new spec, not the other way round.
- [ ] **Step 5: Commit** `feat(snx-89): align the lead tables and label each line in grouped cells with an icon`, then `test(snx-89): cover placeholder lines, overdue marker and shared widths`.

### Task 3: Urgency pill in the second column (SNX-90)

**Files:**
- Modify: `web/src/features/leads/suggested-follow-ups.tsx` (move `<UrgencyBadge>` from the clinic cell to the top of the Suggestion cell)
- Modify: `web/src/features/leads/lead-table.tsx` (wrap `<UrgencyBadge>` in a `div` so it always takes its own line)
- Modify: `web/src/features/leads/insight-and-close.test.tsx`

**Interfaces:**
- Consumes: `UrgencyBadge` from `insight.tsx`, unchanged.

- [ ] **Step 1: Write the failing test** `puts the urgency pill in the Suggestion column` in `insight-and-close.test.tsx`:
  - Render `renderApp("/")` and find the region "Suggested follow-ups".
  - Find the row containing "Medium urgency (AI)". The mock `reply_owed` lead has `urgency: "medium"`.
  - Assert the pill is inside `cells[1]` and not inside `cells[0]`, where `cells = within(row).getAllByRole("cell")`.
- [ ] **Step 2: Run** `npx vitest run src/features/leads/insight-and-close.test.tsx`. Expected: FAIL (the pill is in `cells[0]`).
- [ ] **Step 3: Move the pill.** In Suggested, render it first in the Suggestion cell, inside `<div className="mb-1">`. In `LeadTable`, wrap it in `<div className="mt-1">`, after the status lines.
- [ ] **Step 4: Run** `npx vitest run src/features/leads`. Expected: PASS.
- [ ] **Step 5: Commit** `test(snx-90): show the urgency pill sits in the clinic cell of suggested follow-ups` (test only, seen failing), then `fix(snx-90): put the AI urgency pill in the second column of every table`. This is the bug order: test first.

### Task 4: Docs and full checks

**Files:**
- Modify: `web/README.md`. The intro paragraph should say the tables keep five grouped columns with icon-labelled lines and status pills, and link the design doc.
- Add: `docs/superpowers/specs/2026-12-13-dashboard-hci-design.md` and this plan.

- [ ] **Step 1: Update `web/README.md`.**
- [ ] **Step 2: Run the CI frontend checks** in `web/`: `npm run typecheck && npm run lint && npm run format:check && npm run test && npm run build`. Expected: all pass. If `format:check` fails, run `npx prettier --write` on the changed files and rerun.
- [ ] **Step 3: Render check.** In mock mode at 1366, 1024 and 768px:
  - no table scrolls sideways
  - columns line up between Due today and Suggested
  - "Clinic name unknown" has no pill beside it
- [ ] **Step 4: Commit** `docs(snx-87): record the dashboard and lead dialog HCI design and the PR 1 plan` (spec and plan), then `docs(snx-89): describe status pills and icon-labelled table cells in the frontend README`.
