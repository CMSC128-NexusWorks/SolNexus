# Gmail message selection contract — v1

Status: **decided by the Product Owner on November 29, 2026**; implemented in
[SNX-77](https://jemarcobriz123-1788442076746.atlassian.net/browse/SNX-77) and proven against the mock Google server.
The live category check (rule 6) is still open (see [Open items](#open-items)). Two points the first draft left open
were settled during implementation, before v1 shipped, so they are part of v1: [label-only mode's rule
code](#label-only-mode) and [a message with no participant](#rules-v1) (rule 4).

## Why selection

The connected mailbox is a working SolTech inbox. Besides lead and client conversations, it receives newsletters,
SaaS notifications, Calendly booking emails, vendor invoices and staff-to-staff mail. Ingesting everything stores mail
that has nothing to do with lead management, some of it possibly personal. It also turns every unknown sender into a
**Clinic name unknown** inquiry that staff must dismiss by hand.

Selection decides, per message and **before anything is stored**, whether a message is client communication. Selected
messages are stored and resolved exactly as before. Skipped messages are never downloaded in full and never stored;
only a content-free record of the decision is kept.

```
Gmail history / listing ──▶ metadata (headers + labels) ──▶ rules 0-8 ──▶ include ──▶ format=raw ──▶ bronze + resolution
                                                                     └──▶ skip    ──▶ app.message_selection_skips (no content)
```

## Principles

- **Minimize what is stored.** A skipped message's body, subject and addresses are never downloaded in full, stored or
  logged. SolTech is a healthcare-software company, and unrelated mail has no place in its lead pipeline.
- **Never lose a lead.** A message from an unknown external person is *included* unless a rule positively identifies
  it as noise. One unwanted inquiry costs a staff click; a missed lead costs a client.
- **Known conversations stay whole.** Once a conversation or a person is known, their messages are included even if
  they look automated, so a lead's history has no holes.
- **Deterministic and explainable.** Rules use headers, labels and configuration only, so the same message and
  rules version always get the same decision. Every decision has a rule code. No LLM decides selection: that would
  send non-client mail to a third party and make bronze depend on model output. The Phase 2 LLM sees selected
  messages only, and may *suggest* that an inquiry is not a lead.
- **Selection is not resolution.** Including a message because an address matches a clinic's email (rule 2) does
  **not** link it to that clinic. Linking still requires a staff-confirmed identity
  ([identity contract](phase1-identity-v1.md)).

## How it is read

Incremental sync uses `users.history.list`, which accepts a label filter but **no search query**, so selection cannot
be a Gmail search. Instead, for each listed message the master first fetches `format=metadata` with only these
headers: `From`, `To`, `Cc`, `Bcc`, `List-Unsubscribe`, `List-Id`, `Precedence`, `Auto-Submitted`. It applies the
rules, and only an included message is then fetched with `format=raw` and stored. The full sync (`messages.list` with
`GMAIL_BACKFILL_QUERY`) uses the same per-message path, so both modes select identically.

**Order.** Rule 1 needs a thread's first message decided before its replies. `history.list` is already oldest first;
`messages.list` is newest first, so a full sync lists every page (IDs only) before deciding anything, then decides
oldest first. A failure while listing therefore stores nothing, and the next run lists again.

**Participants** are the addresses in `From`, `To`, `Cc` and, when present on mail SolTech sent, `Bcc`, compared in
canonical lowercase. A participant is **internal** when its domain is in `GOOGLE_INTERNAL_DOMAINS` (the same setting
the [calendar contract](google-calendar-v1.md#selection-decided) uses), or when it is the connected mailbox's own
address whatever that setting says, and **external** otherwise.

## Rules (v1)

Rules are evaluated in order; **the first rule that matches decides**. Rule codes are stable and appear in skip
records, scan counts and the selected message's `parsed_payload`.

| # | Code | Matches when | Decision |
|---|---|---|---|
| 0 | `not_exchanged_mail` | The message has a `DRAFT`, `SPAM`, `TRASH` or `CHAT` label (existing behavior) | Skip |
| 1 | `known_thread` | `bronze.raw_messages` already holds a message with this `(account, thread ID)`, or this run has already included one | Include |
| 2 | `known_participant` | An external participant is the identity of an active staff-confirmed mapping, or of an open inquiry, or equals a clinic's email in `app.clinics` (canonical comparison) for this account | Include |
| 3 | `include_label` | `GMAIL_INCLUDE_LABEL_ID` is set and the message carries that label | Include |
| 4 | `internal_only` | Every participant is internal, or the message has no participant at all | Skip |
| 5 | `automated` | Any of: a `List-Unsubscribe` or `List-Id` header; `Precedence` is `bulk`, `list` or `junk`; `Auto-Submitted` is present and not `no`; the sender's local part is `noreply`, `no-reply`, `donotreply`, `do-not-reply`, `mailer-daemon` or `postmaster` | Skip |
| 6 | `gmail_category` | The message has a `CATEGORY_PROMOTIONS`, `CATEGORY_SOCIAL`, `CATEGORY_UPDATES` or `CATEGORY_FORUMS` label | Skip |
| 7 | `excluded_sender` | Every external participant matches `GMAIL_EXCLUDED_SENDERS` | Skip |
| 8 | `external_contact` | Anything else: at least one external participant remains | Include |

Notes on the order:

- Rules 1 to 3 come **before** the noise rules on purpose. A known clinic's out-of-office reply (`Auto-Submitted`), a
  client writing from a mailing tool, or a known person's mail that Gmail filed under Updates is still included.
- Rule 1 adds later messages to a conversation that is already stored. Incremental sync does not go back for earlier
  messages of that thread that were skipped, for example the newsletter a clinic replied to. A later full sync
  decides them again (skipped mail is not in bronze), and then rule 1 includes them.
- Rule 4 also skips a message without a single address in `From`, `To`, `Cc` or `Bcc`: with nobody to talk to, it
  cannot be client communication.
- Calendly booking emails are skipped by rule 5 (sent from a no-reply address with automation headers).
  [Calendar ingestion](google-calendar-v1.md) already records the booking itself, including the form answers, *if*
  Calendly writes them into the Google event (verified in SNX-72). If it does not, those notification emails become
  the booking evidence and a rule before rule 5 includes them; that is a new rules version.
- Inquiries are unchanged: only an included **inbound** first contact can open one. Outbound mail to an unknown
  address (sales outreach) is stored without an inquiry.

**Gmail categories (rule 6) need live verification.** Whether Google Workspace applies `CATEGORY_*` labels when the
inbox's category tabs are turned off must be checked on the live synthetic account. If it does not, rule 6 never
matches and the other rules still apply. Record the result as evidence in the implementation ticket.

## Label-only mode

`GMAIL_LABEL_ID`, when set, keeps its existing meaning: **only messages carrying that label are candidates** (passed
as the label filter to both listing calls). In this mode a candidate is included unless rule 0 skips it, and rules 1
to 8 are not applied: staff labelled it deliberately. An included candidate records the rule code `label_only` and
counts as `included_label_only`. It is off by default.

## Configuration

| Setting | Default | Meaning |
|---|---|---|
| `GOOGLE_INTERNAL_DOMAINS` | required outside `local`/`ci`/`dev` | Comma-separated SolTech domains. Shared with calendar selection |
| `GMAIL_EXCLUDED_SENDERS` | empty | Comma-separated entries: a full address (`billing@vendor.example.test`) or a domain (`vendor.example.test`, which also matches its subdomains) |
| `GMAIL_INCLUDE_LABEL_ID` | empty | A Gmail label **ID** (e.g. `Label_12`) that always includes (rule 3) |
| `GMAIL_LABEL_ID` | empty | Label-only mode (above) |

Settings are validated at startup with the master's other settings: malformed domains or addresses are reported
together, and a missing `GOOGLE_INTERNAL_DOMAINS` stops a production-like master, because rule 4 could otherwise
never match.

**The rules version** (`v1` for this document) is a constant in the master's code, not a setting. Changing a rule,
its order or its header list is a new version, documented in a new revision of this contract.

## Recording decisions

**Included messages** record their rule in `parsed_payload.selection`: `{"rule": "<code>", "rules_version": "v1"}`.
Like the rest of `parsed_payload`, this is a query aid, not evidence.

**Skipped messages**, rule 0 included, get one row in `app.message_selection_skips`, append-only, written in the
same transaction as the page they were listed on:

| Column | Meaning |
|---|---|
| `source_channel` | `gmail` |
| `source_account_id` | Connected account, canonical lowercase |
| `source_message_id`, `source_thread_id` | Gmail IDs, so a later re-selection or an audit can find the message in Gmail |
| `rule_code` | The skipping rule's code |
| `rules_version` | e.g. `v1` |
| `job_run_id` | The scan that decided it |
| `decided_at` | When |

It is unique on `(source_account_id, source_message_id, rules_version)`, so replays under the same version add
nothing. There are **no addresses, subjects, snippets or bodies** in this table, or in logs.

**Scan counts** add one flat key per rule, alongside the existing counts: `included_known_thread`,
`included_known_participant`, `included_include_label`, `included_external_contact`, `included_label_only`,
`skipped_internal_only`,
`skipped_automated`, `skipped_gmail_category`, `skipped_excluded_sender`. The existing `skipped_by_label` keeps its
meaning (rule 0), and `deleted_before_fetch` also counts a message deleted between its metadata and its download.
Skipped messages are decided again by every full sync (they are not in bronze), so their counts repeat; the skip table
keeps one row per rules version. The counts reach `app.ingestion_scans`, `app.pipeline_runs` and the dashboard's run status.

## Changing the rules later

Gmail keeps the mail, and bronze ignores replays, so selection can be re-run safely:

1. Release the new rules version.
2. Force a full sync for the account, by removing its row in `app.ingestion_checkpoints`, the existing operator
   procedure.
3. The full sync re-evaluates every message in the backfill window. Newly included messages are stored, and newly
   skipped ones get a skip row under the new version.

A message that an earlier version **included** stays in bronze, which is append-only. If one must be removed (for
example, personal mail included by mistake), that is a reviewed maintenance migration, not a rule change. This is why
the noise rules are deliberately conservative.

## Test data

The [mock Google server's](../../data-ingestion/google-workspace/google-workspace-mock-server/README.md) synthetic
dataset has these cases, all with invented names and `example.test` addresses
([datasets/README.md](../../data-ingestion/google-workspace/google-workspace-mock-server/datasets/README.md) lists them
by message ID). The contract tests (`contract-tests/test_gmail_sync_against_mock.py`) check each one over HTTP; the
known clinic under Updates arrives as a new message through the mock's controls, after a first sync made her known:

| Case | Expected |
|---|---|
| Newsletter with `List-Unsubscribe` | Skip, `automated` |
| Calendly booking notification from a no-reply address | Skip, `automated` |
| Staff-to-staff thread | Skip, `internal_only` |
| Vendor invoice from a domain in `GMAIL_EXCLUDED_SENDERS` | Skip, `excluded_sender` |
| Promotions-category mail from an unknown sender | Skip, `gmail_category` |
| First email from an unknown clinic | Include, `external_contact`; opens an inquiry |
| Out-of-office auto-reply in an already-stored thread | Include, `known_thread` |
| Known clinic's mail filed under Updates | Include, `known_participant` |
| Staff-labelled message that would otherwise be skipped | Include, `include_label` |
| SolTech outreach to an unknown address | Include, `external_contact`; no inquiry |

## Open items

| Item | Owner |
|---|---|
| Live check: are `CATEGORY_*` labels applied with inbox tabs off? Run the SNX-21 probe's `--category-check` ([api/spikes/README.md](../../api/spikes/README.md#gmail-category-live-check-snx-77)) | SNX-77, on the live synthetic account |
| Do Calendly's form answers reach the Google event? If not, include Calendly notification emails | SNX-72 live check |
| SolTech's real `GOOGLE_INTERNAL_DOMAINS` and first `GMAIL_EXCLUDED_SENDERS` list (set per environment, never committed) | Product Owner, with SolTech |
| Whether a staff-editable exclusion list is needed (only if the settings change often) | Revisit after a month of skip counts |
