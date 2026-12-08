# Sol dashboard design and lead table fit

## Goal

Apply the approved Sol concept C styling while preserving the existing dashboard wireframe and every value that staff previously saw in the nine-column lead list. The dashboard keeps Due today first, followed by suggested follow-ups, needs-name inquiries, filters, and All leads.

## Visual system

- Warm white page and card surfaces, dark indigo signed-in header, orange primary action, muted warm-gray borders, and 8px corner radius.
- Geist for interface text; Geist Mono (with system monospace fallback) for dates and operational values.
- Lucide icons only for navigation, search, the edit action, meeting dates, channel recognition, and overdue dates. Status badges and table headings remain text-only.
- Keep shadcn/ui primitives and semantic state colors.

## Lead list structure

The nine source fields are grouped into five visible columns:

| Column           | Values retained                                                                                  |
| ---------------- | ------------------------------------------------------------------------------------------------ |
| Clinic / contact | Clinic or proposed name, contact person, phone, email, booking-name evidence, pending-sync state |
| Status           | Status, suggested action, AI urgency, suggested topic                                            |
| Next             | Next step, follow-up date, next meeting                                                          |
| Last contact     | Last contact timestamp, channel, overdue marker                                                  |
| Actions          | Edit, confirm proposed name, email to ask, review reply                                          |

The suggested-follow-up list uses the same five-column pattern, grouping suggestion with waiting-on evidence and retaining next-step, meeting, follow-up date, last-contact timestamp, and channel.

## Responsive behavior

Tables use fixed layout with wrapping content and no minimum width. At a 1280px viewport, the 80px page gutters leave about 1200px for the table; its five columns are about 300px, 180px, 324px, 216px, and 180px. At 1024px, about 944px remains, so the columns are about 236px, 142px, 255px, 170px, and 141px. The same values remain present and wrap vertically, making rows taller at 1024px. Below laptop width the table stays available with wrapping rather than hiding fields.

The application shell no longer caps the page at 1280px. On a clinic page, the one-row lead table is replaced by a clinic header card with the identity, contact, status, follow-up, meeting, last-contact, channel, and address values; editing stays inline in the card.

## Interaction and accessibility

- Rename the editable next-action date to “Follow up on”.
- Keep action controls separate from clinic links so editing does not navigate.
- Icons are decorative where adjacent text names the action; icon-only information includes accessible text or an adjacent label.
- Preserve the existing inquiry confirmation and audit flows.

## Implementation plan

- [x] Add the Sol palette, typography, 8px radius, and indigo application header.
- [x] Merge lead-list values into five wrapping columns and keep the same values in the clinic header card.
- [x] Group suggested-follow-up evidence into five columns and rename the edit date label.
- [x] Run frontend checks and document responsive column widths.

## Verification

Typecheck, lint, targeted formatting, the full 96-test suite, and production build passed. The repository-wide Prettier check reports 77 untouched files; all changed files pass the check. A local browser preview was attempted, but the browser could not reach the Vite server, so the viewport widths are documented from the CSS layout calculation rather than a rendered browser inspection.
