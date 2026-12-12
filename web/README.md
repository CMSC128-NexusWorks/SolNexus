# SolNexus frontend

React 19 + TypeScript, built with Vite. UI components come from [shadcn/ui](https://ui.shadcn.com) (Radix base, Tailwind CSS v4).

## Run it

With Docker (from the repo root): `docker compose up web`, then open http://localhost:5173.

Without Docker (from `web/`):

```bash
npm install
VITE_USE_MOCKS=true npm run dev
```

`VITE_USE_MOCKS=true` serves synthetic API data from `src/mocks/`. The development sign-in page shows the synthetic credentials. Set `VITE_USE_MOCKS=false` and `VITE_API_URL=http://localhost:8000` to use the authenticated backend; restart Vite after changing environment variables. See [SNX-30/SNX-31 handoff](../docs/snx-30-snx-31-handoff.md) for migrations, staff account setup and verification.

In mock mode, **Mock scenario** selects loading, empty due, no search results (enter a search), API failure, expired session, failed/stale pipeline, and field validation. It remains accessible on sign-in for recovery and is absent with mocks disabled. Pipeline warnings use `/pipeline/status`; `published_at` belongs to Airflow's last successful swap. The UI exposes search and a single status filter, with no advanced date-filter control. A row's suggested interaction topic and operational next step have separate columns.

**Lead tables (SNX-87).** Due today, Needs clinic name, Suggested follow-ups and All leads share one layout (`features/leads/lead-cells.tsx`, widths in `lead-columns.ts`): five grouped columns (Clinic / contact · Status or Suggestion · Next · Last contact · Actions) that fit down to 768px without sideways scrolling. Inside a grouped cell every line except the clinic name has a muted icon (person, phone, email; follow-up date, next step, next meeting), and every line always shows, so a gap reads "No email" or "No phone" instead of disappearing. Status is a coloured pill with an icon and its words (`status-pill.tsx`), so colour is never the only signal; the AI urgency pill sits on its own line in the second column of every table. Design: [dashboard HCI fixes](../docs/superpowers/specs/2026-12-13-dashboard-hci-design.md).

**Meetings, booking inquiries and suggested follow-ups (SNX-75).**

- Lead rows show **Next meeting**, and the suggested follow-up under the status.
- A booking inquiry shows the clinic name its booking form proposed, labelled "Proposed · from booking form", with **Confirm proposed name** instead of "Email to ask". Email-only inquiries keep the email flow.
- **Suggested follow-ups** sits beside Due today. **Accept suggestion** opens the proposed edit (status, next-action date, reason), which staff review before it is saved as a normal audited row edit.
- A lead's details list its **Meetings**: upcoming first, then past and cancelled. Statuses are written out, a cancellation is also struck through, and reschedules are spelled out, so nothing depends on colour.
- A booking inquiry's details confirm the clinic from the booking. Matching existing clinics are offered first; linking keeps that clinic's name; a new clinic starts from the proposed name, which staff may correct. The email-reply confirmation stays available below.

The mock serves all of it, and its confirmation follows the API's evidence rules: a booking from that inquiry's meetings confirms it; email evidence is never faked into a success. Shapes: [calendar contract, API and dashboard](../docs/contracts/google-calendar-v1.md#api-and-dashboard) and [lead follow-up contract](../docs/contracts/lead-follow-up-v1.md#api-and-dashboard).

**Closed leads (SNX-83).** A closed lead stays in All leads (All statuses, and the **Closed** filter), its status reading "Closed · Won" or "Closed · Lost (reason)". **Reopen** on its row (and in its details) shows the change before saving: status Follow-up needed and **Follow up on** today, both editable, and a required reason prefilled "Reopened". A closed inquiry is read-only until reopened: no Edit row, Email to ask or confirm forms, and no history. If its sender already has an open inquiry, the refusal links to it. The mock serves a closed inquiry (`quietlead@example.test`) and follows the API's reopen rules, matching senders by email. Design: [closed lead archive](../docs/superpowers/specs/2026-12-09-closed-lead-archive-design.md).

**Lead details open in a dialog.** Clicking a clinic or contact anywhere (lead tables, suggested follow-ups, analytics, import results) opens its details over the current page instead of navigating away. The open lead is the `?lead=<id>` search parameter, so it survives a refresh, can be linked, and Back or Close returns to the same list with its filters. Old `/leads/<id>` links redirect to `/?lead=<id>`. Links use `LeadLink` (`features/leads/lead-link.tsx`); the dialog is mounted once in the app shell.

**Download leads** (above All leads) saves `GET /leads/export` as `solnexus-leads-<Manila date>.xlsx`, or `.csv` if the API sends CSV. It always exports every current lead; search and the status filter don't apply. The mock serves a synthetic CSV with the contract's columns; the real endpoint (SNX-53) sends `.xlsx`.

> After pulling changes to `package.json`, Docker keeps old packages in the `web_node_modules` volume. Run `docker compose run --rm web npm install` to refresh it.

## Scripts

| Command                       | What it does                                 |
| ----------------------------- | -------------------------------------------- |
| `npm run dev`                 | Dev server with hot reload                   |
| `npm run build`               | Type-check, then production build to `dist/` |
| `npm run typecheck`           | TypeScript only                              |
| `npm run lint`                | ESLint                                       |
| `npm run format`              | Prettier (also sorts Tailwind classes)       |
| `npm run test` / `test:watch` | Vitest + React Testing Library               |

Run `typecheck`, `lint` and `test` before opening a PR.

## Where things go

```
src/
  app/              router, providers, app-level pages
  components/
    ui/             shadcn components (generated; add with the CLI, don't hand-edit unless needed)
    layout/         app shell and top bar
  features/
    auth/           auth context, route guard, login page
    leads/          dashboard, lead detail, data hooks (queries.ts)
    imports/        workbook upload, import results and staff review
  lib/
    api/            typed API client: types.ts mirrors docs/contracts/phase1-data-api-v1.md
    format.ts       date helpers (Asia/Manila business dates)
  mocks/            mock API (MSW) with synthetic data only
  test/             test setup and renderApp() helper
```

## Conventions

- **Fetch data through hooks in `features/*/queries.ts`**, never `fetch` directly in a component. Hooks give you `isPending`, `isError` and `data`.
- **API shapes live in `src/lib/api/types.ts`.** If the contract changes, update the types and `src/mocks/` together.
- **Use shadcn components before writing custom markup.** Add one with `npx shadcn@latest add <name>`. Already installed: button, badge, card, input, label, field, table, skeleton, empty, alert, separator, avatar, spinner, toggle-group, dialog, select, sonner, dropdown-menu.
- **Use semantic colours** (`bg-muted`, `text-muted-foreground`), not raw ones like `bg-gray-500`. Use `flex` + `gap-*` for spacing, not `space-y-*`.
- **Mock data must be synthetic.** Never copy real client rows into `src/mocks/` or tests.
- **Screen placeholders** (`<TicketPlaceholder ticket="SNX-57" …>`) mark what each Jira ticket builds. Replace the placeholder when you take the ticket.
- Branch as `feat/snx-<number>-short-name` and open a PR into `main` (1 approval required).

## Screens and tickets

| Route               | Screen                         | Wireframe | Ticket         |
| ------------------- | ------------------------------ | --------- | -------------- |
| `/login`            | Sign-in                        | 01        | SNX-56         |
| `/`                 | Due today + All leads          | 02, 03    | SNX-57, SNX-58 |
| `?lead=<id>`        | Lead detail + history (dialog) | 04        | SNX-59         |
| all                 | Loading / empty / error states | 08        | SNX-60         |
| `/imports`          | Upload the lead workbook       | none      | SNX-62         |
| `/imports/:batchId` | Import results and review      | none      | SNX-62, SNX-66 |
| `/analytics`        | Analytics (How are we doing?)  | none      | SNX-40, SNX-41 |

Analytics has no wireframe: its sections and rules come from `docs/contracts/gold-analytics-v1.md`, and its charts are plain SVG/HTML (no chart library) so they render and test in jsdom. Lead detail also shows the AI summary (SNX-38), labelled as an unverified suggestion.

Wireframes are in `docs/wireframes/` and in the Figma file "SolTech Leads — Phase 1 Wireframes".
