# Dashboard HCI fixes

Tickets:
- SNX-87, the dashboard, with subtasks SNX-88 to SNX-93.
- SNX-95, the lead dialog and forms, with subtasks SNX-96 to SNX-101.
- SNX-94, deferred follow-up: the layout preference.

 Decided by JP on December 13, 2026, after an HCI pass on the running dashboard.

## Why

SolTech's two staff members use the dashboard to decide who to call and to keep lead records correct. The HCI pass found six problems that slow them down:

1. **Statuses are hard to spot.** They are plain text with no colour or icon.
2. **There is no calendar.** Lead tracking runs on dates: follow-up dates and booked meetings.
3. **Columns don't line up between tables.** The tables share column names but set their own widths (`lead-table.tsx` 23/18/26/18/15%, `suggested-follow-ups.tsx` 22/24/21/15/18%).
4. **The AI urgency pill is misplaced in Suggested follow-ups.** It sits in the Clinic / contact cell. When there is no contact person, it lands inline beside the name ("Clinic name unknown [Medium urgency]").
5. **Filtering is missing.** Only All leads has search and a single-status filter.
6. **Sections blur together.** The four stacked tables are separated only by a heading and some space.

## Goals, non-goals, anti-goals

**Goals:**
- Status is readable at a glance.
- The four tables share one layout.
- Every table can be searched and filtered.
- Each section is clearly its own section.
- Dates can be seen on a calendar.

**Non-goals:** these each get their own session.
- The spreadsheet view and find/replace.
- Forecasting.
- A layout preferences setting (SNX-94, deferred).

**Anti-goals:** the work fails, however polished it looks, if it does any of these.
- Due today or Needs clinic name is no longer visible on login with no clicks (NFR-04, FR-07).
- Colour becomes the only signal of status.
- A filter silently drops leads that exist.

## Constraints

- **NFR-04 and FR-07:** on login, Due today and Needs clinic name are on screen with no navigation or filtering.
- **Client's own description:** wireframe 02 quotes LJ (client interview, September 3, 2026): today's calls, "then below it the whole list". Wireframe 05 shows each section with Hide/Show and a count.
- **Data contract:** search or filters must not hide Due today or Needs clinic name on first load (`phase1-data-api-v1.md`, Dashboard and export semantics).
- **Contract changes move together:** any API change updates `web/src/lib/api/types.ts` and `web/src/mocks/` in the same PR.
- **Rules that stay:** derived fields stay read-only. AI output stays labelled as an AI suggestion. The existing edit, confirm, close and reopen flows don't change.

## Approaches considered

**Table columns:**
- **One field per column, eight columns (rejected).** Easy to scan down a column, but it needs sideways scrolling below laptop width and undoes SNX-81's verified fit.
- **Keep the five grouped columns and label each line with an icon (chosen).** Same layout and fit, and the lines inside a cell become distinguishable.

**Separating the sections:**
- **Stacked cards (chosen).** Each section is a bordered card with a count and Hide/Show. It meets NFR-04 and FR-07 and matches the client's description and wireframe 05.
- **Tabs (rejected for now).** Cleaner, but All leads leaves the screen and Needs clinic name risks being hidden. JP wants staff to be able to choose tabs later through a preferences setting (SNX-94).
- **Separate pages (rejected).** This breaks NFR-04 for everything except the landing page.

**Filtering:**
- **Filter only the rows already loaded (rejected).** Lists load 50 at a time, so a match on a later page would show as "no results". That is a silent failure, and the worst kind for a cleanup tool.
- **Filter in the API (rejected for now).** Correct at any size, but every new filter needs a contract change, SQL and tests, and every filter change waits on a request.
- **Load each whole list once, filter in the browser (chosen).** Correct as long as the whole list is loaded, which it is. Filtering is instant, needs no API change, and gives the coming find/replace work the whole list. It fits SolTech's scale (the demo grows by about 25 leads a month). A guard shows a warning past 2,000 leads, so it can never fail silently. If the lead count grows into the thousands, only the data loading moves to the API; the filter UI stays.

**Calendar meetings:**
- **Use each lead's `next_meeting_at` (rejected).** No API change, but only one upcoming meeting per lead, so past weeks would show no meetings.
- **New endpoint for meetings in a date range (chosen).** It shows past, cancelled and multiple upcoming meetings.

## Decisions

### PR 1: table layout (SNX-88, SNX-89, SNX-90)

**Keep the five grouped columns (SNX-81).** The tables keep today's grouped columns: **Clinic / contact · Status (Suggestion in Suggested follow-ups) · Next · Last contact · Actions**. SNX-81 checked these down to 768px with no sideways scrolling, and eight per-field columns would give that up. Every table takes its widths from one shared definition, so columns line up from table to table.

**Icon-labelled lines inside grouped cells.** The real problem is that the lines inside a grouped cell blur together. So every line except the clinic name gets a muted Lucide icon, in a fixed-width gutter, so the text lines up:

| Cell | Lines, in fixed order |
|---|---|
| Clinic / contact | Clinic name (bold, no icon: it is the row's title). Proposed-name badge when present. `user` contact person, `phone` phone, `mail` email. "Staff changes pending sync" when present. |
| Status | Status pill, then the AI urgency pill on its own line, then the suggested topic and "Suggested: …" as muted lines. |
| Next | `calendar` follow-up date (with Overdue marker), `arrow-right` next step, `clock` next meeting. |
| Last contact | Time, then channel (already has its icon). |
| Actions | As today. Several actions stack vertically. |

**Missing values.** Every line is always shown, so rows keep the same shape and blanks stand out. A missing value reads as muted italic text: "No contact person", "No phone", "No email". Today a missing email line simply disappears.

**Row separation.** Slightly more row padding, and a subtle hover highlight, so it is obvious where one tall row ends and the next begins.

**Suggested follow-ups** keep their Suggestion column and the "Accept suggestion" button as they are. The urgency pill moves from the Clinic / contact cell into the Suggestion column, in the same position Status holds in the other tables.

**Status pills.** Each status gets a colour, an icon and its text:

| Status | Colour | Lucide icon |
|---|---|---|
| Contacted | blue | `phone` |
| Proposal sent | violet | `file-text` |
| Awaiting demo | amber | `calendar-clock` |
| Follow-up needed | orange | `bell` |
| Closed · Won | green | `check` |
| Closed · Lost | grey | `x` (reason stays in the text) |
| Unknown | dashed grey outline | none |

The text is always present, and every pill meets WCAG AA contrast. The same pill is used in the lead dialog.

**AI urgency pill.** It always sits in the Status column, on its own line, keeping its "(AI)" marker and tooltip.

This supersedes one choice in `2026-12-09-sol-design-and-lead-tables.md` (SNX-81): text-only status badges. JP chose the change after the HCI pass. SNX-81's grouped columns and no-sideways-scroll fit stay.

### PR 2: sections (SNX-91)

**Stacked cards.** The dashboard becomes bordered cards, in this order: Due today, Needs clinic name, Suggested follow-ups, All leads. Each card header shows the title, a count ("Due today · 5") and Hide/Show.

**Hide/Show memory.** It is saved in `localStorage`, keyed by staff account, and every card starts open. This settles SNX-50.

**Swappable layout.** The sections are defined as data (id, title, data hook, empty text, header actions) and rendered by a separate layout component. SNX-94 can then add a tabs layout without rewriting the cards. When SNX-94 lands, Hide/Show memory moves into its preferences store.

**The All leads Download button** moves into that card's header.

### PR 3: filters (SNX-92)

**One filter bar per card.** One filter bar component sits in every card header, and each card's filters are independent. The filters are:
- **Search:** case-insensitive, across clinic or proposed name, contact person, phone and email.
- **Status:** pick several.
- **Follow-up date range.**
- **Missing info:** phone, email or clinic name.

**Whole lists, filtered in the browser.** Each card loads its whole list by fetching every page and filtering in the browser. The background refresh keeps the existing query refresh behaviour.

**2,000-lead guard.** If a list stops at 2,000 leads, the card shows "Showing the first 2,000 leads; filters may be incomplete".

**Which filters persist.** All leads keeps its filters in the URL, as today, so they survive refresh and navigation. The other cards' filters reset on refresh.

**First load.** Every card starts unfiltered.

**What gets replaced.** The current server-side `q` and `status` search on All leads is replaced, and the free-standing filter box between the tables goes away.

### PR 4: calendar page (SNX-93)

**New endpoint.** `GET /api/v1/meetings?from=<date>&to=<date>` returns every meeting in the range that passes the same **live** link check as `GET /leads/{lead_id}/meetings`. It includes cancelled meetings, with their status. Each item carries the meeting fields that endpoint already returns, plus `lead_id`, `record_type` and the display name. Update `google-calendar-v1.md`, `phase1-data-api-v1.md`, `types.ts` and the mocks in the same PR. Backend tests cover the range bounds and the live link check.

**Nav.** A new "Calendar" item in the header nav: Dashboard · Calendar · Analytics.

**Views.** Month view by default, plus a week view. Weeks start on Monday, and dates use the Asia/Manila business calendar.

**Entries:**
- A follow-up date is a dot with the clinic name.
- A meeting is a block with its time, marked if cancelled.
- Clicking either opens the lead dialog.

**Overdue follow-ups** stay on their original date in red. An "Overdue (n)" strip above the grid lists them.

**Closed leads.** Their follow-up dates are left off; their past meetings stay.

**Filters.** Search and status only.

## Lead dialog and forms (SNX-95)

Decided by JP on December 13, 2026, after the same HCI pass. Both PRs come after SNX-87's PR 1, because they reuse its status pill and icon-labelled lines.

### Findings

1. **The clinic name scrolls away.** The whole dialog scrolls as one piece, title included (`lead-dialog.tsx`), so staff lose track of which clinic they are on.
2. **Everything is one long column.** The details card holds 10 fields, followed by the AI summary, meetings, the full email history, and, for an inquiry, the Confirm clinic form at the very bottom (`lead-detail.tsx`). Edit clinic opens its form inside the details card, which pushes everything else further down.
3. **No icons or colour.** Status is plain text, and inbound and outbound emails look the same.

Also:
- **Add clinic is its own page** (`/leads/new`).
- **Edit row, Reopen and Accept suggestion** each expand a form under the row, which pushes the table down.

### Approaches considered

- **Two panes: details on the left, tabs on the right (chosen).** The details you check most never scroll away, the long history stays in its own tab, and an inquiry's main job (confirming the clinic) comes first.
- **Tabs only** (Overview / Activity / AI summary). Less to build, but the details disappear whenever you read the history.
- **Collapsible sections in today's single column.** Smallest change, but the header still scrolls away and the history still pushes everything down.

### PR 1: lead dialog (SNX-96 to SNX-99)

**Pinned header (SNX-96).** The top of the dialog stays fixed while the body scrolls. It shows:
- the clinic name
- the status pill and urgency pill
- the main actions: Edit, Reopen, Email to ask

**Two panes (SNX-96).** The dialog widens, and its body splits in two:
- **Left pane, always visible.** In the same order as the table columns, so the dialog reads like the row expanded:
  1. Status: pill, then urgency, suggested topic and "Suggested: …"
  2. Contact: `user`, `phone`, `mail`
  3. Next: `calendar` follow-up date, `arrow-right` next step, `clock` next meeting
  4. Last contact and channel
  5. Address: `map-pin`
  6. "Staff changes pending sync", when present
- **Right pane, tabs:** Activity, AI summary, and Confirm clinic for an open inquiry. An open inquiry opens on Confirm clinic; everything else opens on Activity. Only the tab content scrolls.

On narrow screens the dialog becomes one column, with the details shrunk into the pinned header and the tabs below.

**Editing in place (SNX-97).** Edit turns the left pane into the edit form, with Save and Cancel, so nothing else moves. The row editor's rules stay as they are:
- validation
- the close-outcome rules
- the audit reason for a name correction
- the 409 refresh path

**One Activity timeline (SNX-98).** Emails and meetings appear in one list, newest first, with All · Emails · Meetings chips.
- **Emails:** a direction icon (inbound ↙, outbound ↗) and a coloured left edge per direction. Direction is also written in text. "Source evidence" stays collapsed.
- **Meetings:** a calendar icon. Cancelled meetings are greyed and struck through.
- **Paging:** each list keeps its own "load more".

**Unsaved changes (SNX-99).** If a form has unsaved changes, Esc, a click outside or the close button shows a prompt inside the dialog: "Discard your changes?" with Keep editing and Discard. There is no browser pop-up, because it would block the page. With no changes, the dialog closes at once.

### PR 2: other forms into dialogs (SNX-100, SNX-101)

**Add clinic (SNX-100).**
- It opens as a dialog over the dashboard, using `?new=clinic` the way the lead dialog uses `?lead=`, so Back closes it.
- Old `/leads/new` links redirect.
- After saving, the dialog switches to the new clinic's lead dialog.
- Fields and validation stay as they are (FR-20).

**Forms that open inside tables (SNX-101).**
- Edit row opens the lead dialog with its left pane already editing.
- Reopen and Accept suggestion open small dialogs with their existing forms.
- No form expands inside a table any more.

The unsaved-changes prompt applies to every one of these forms.

### Left to the builder

- **Dialog width.** As wide as the two panes need at laptop widths. The width where it drops to one column is also the builder's call.
- **Edit mode from a table.** How Edit row tells the dialog to open in edit mode, for example a URL parameter next to `?lead=`.
- **Paging the merged timeline.** How the emails list and the meetings list combine into one timeline while each keeps paging.

## Dashboard: left to the builder (SNX-87)

- Exact column widths, as long as all four tables use the same shared definition and nothing scrolls sideways at 768px.
- Exact pill shades, as long as every pill meets WCAG AA contrast. The app has no dark mode toggle, so the colours are designed for light only.
- Whether to build the calendar grid by hand or with a library. Prefer composing existing shadcn/ui primitives over a new dependency.
- Test layout, following `web/README.md`. Each PR runs the frontend checks; PR 4 also runs backend `pytest`.

## Delivery

Four PRs on `feat/snx-87-…` branches, in order. Each is usable on its own:
1. PR 1 fixes most of the HCI findings and is the smallest.
2. PR 3 depends on PR 2's card headers.
3. PR 4 is the only PR that touches the API, so it goes last.

SNX-95 then ships two PRs on `feat/snx-95-…` branches, after SNX-87's PR 1. The order across both stories is:
1. SNX-87 PR 1
2. SNX-95 PR 1
3. SNX-95 PR 2
4. SNX-87 PRs 2 to 4

SNX-87's PRs 2 to 4 may be built in parallel with SNX-95, because they touch different files.

Each PR updates `web/README.md` for what it changes. JM confirms priority for both stories (labelled P2 for now).
