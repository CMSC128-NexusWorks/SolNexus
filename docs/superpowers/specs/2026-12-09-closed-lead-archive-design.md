# Closed leads stay findable and can be reopened (SNX-83)

Short design. Approved approach: JP, December 9, 2026.

## Intent

In SolTech's spreadsheet a finished lead keeps its row: staff can find it later and contact the prospect again. The
dashboard already does this for clinics (a won or lost clinic stays in All leads, and the status filter's **Closed**
option lists them). An inquiry closed as lost does not: it leaves every list, and its page answers "Lead not found".

- **Goal:** every closed lead, clinic or inquiry, stays in All leads, and staff can reopen it.
- **Non-goals:** a separate archive page; changing how a lead closes; showing a closed inquiry's messages (see below).
- **Anti-goal:** a closed lead reaching Due today, Needs clinic name or Suggested follow-ups.

## Approaches

1. **Closed leads stay in All leads, with a Reopen action (chosen).** Matches the spreadsheet, and the Closed filter
   already exists.
2. **Put closed inquiries in `silver.leads`.** Touches dbt and the gold funnel for no gain: a closed lead gets no
   suggestion, and the API reads `app.lead_inquiries` live anyway.
3. **A separate Archive page.** Duplicates All leads and its filters.

## What staff see

1. **A lost inquiry stays listed.** All leads (All statuses, and the Closed filter) and search include inquiries closed
   as lost. The status cell reads "Closed · Lost (No response)"; a closed clinic reads "Closed · Won" or
   "Closed · Lost (reason)". An inquiry **confirmed** as a clinic never shows: it lives on as that clinic.
2. **Due today, Needs clinic name and Suggested follow-ups stay open-only.**
3. **Reopen on every closed lead**, on its row and so on its page (the page shows the same row). The form shows the
   change before saving: status **Follow-up needed** and **Follow up on** today (Manila), both editable, and a reason
   prefilled "Reopened". The lead lands in Due today.
4. **A closed inquiry's page opens** instead of "Lead not found". It is read-only: no Edit, Email to ask or confirm
   actions, only Reopen. Its message history stays empty until it is reopened, because messages link to open inquiries
   only (silver and the API both match an inquiry's sender only while it is open).
5. **One open inquiry per sender.** If the prospect wrote again after the close, the sync already opened a new inquiry
   for them. Reopening the old one is then refused (`409 open_inquiry_exists`) with the open inquiry's id, and the
   dashboard links to it.

## API

- **Reads (`repository.effective_sql`):** the inquiry branch lists `state='open'`, plus `state='closed'` with no
  `confirmed_clinic_id`, and returns its `close_outcome` and `lost_reason`. A closed inquiry has no `next_action`.
  Needs clinic name adds `status_code IS DISTINCT FROM 'closed'`; Due today and Suggested already exclude closed.
- **Editing a closed inquiry:** `PATCH /inquiries/{id}` and `POST .../close` answer `409 inquiry_closed` ("Reopen it
  first"). A confirmed inquiry still answers `404`.
- **`POST /api/v1/inquiries/{id}/reopen`** with `version`, `reason` (required), optional `status_code` (any open status;
  default `follow_up_needed`) and optional `next_action_date` (default: today, Manila). In one transaction it sets
  `state='open'`, `closed_at=NULL`, clears `close_outcome` and `lost_reason`, audits every changed field, and writes one
  status event (`closed` to the new status) with the new origin `inquiry_reopen` (migration 0036). Returns the lead row.
- **Clinics** reopen through the existing `PATCH /clinics/{id}`: a status other than closed already clears the outcome
  (`apply_close_rules`). No new endpoint.

## Analytics

A reopened lead is open again and its next close decides the outcome (gold-analytics-v1.md, "Closing"). Gold already
does this: an inquiry with no `closed_at` is open, and a reopen event is the latest status event, so it is not a close.
No dbt change.

## Spreadsheet download

`GET /leads/export` is in the contract but not built yet (SNX-53). When it is, it should read the same rows as All leads, closed
inquiries included.

## Tests

- **API:** a lost inquiry appears under All leads and the Closed filter and in search, but not in Due today, Needs
  clinic name or Suggested; a confirmed inquiry appears nowhere; PATCH and close on a closed inquiry answer 409;
  reopen restores the open state, clears the outcome, audits, writes one `inquiry_reopen` event and checks the version;
  reopen is refused while another open inquiry has the same sender.
- **Dashboard:** a closed row reads "Closed · Lost (reason)"; Reopen on a closed inquiry and on a closed clinic sends
  the right request and the lead returns to the open lists; the open-inquiry-exists refusal links to the open inquiry.
