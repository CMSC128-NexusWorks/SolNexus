"""Incremental Gmail sync for one mailbox: list -> select -> fetch -> store, page by page.

Cursor: Gmail's historyId, stored in app.ingestion_checkpoints.

* No checkpoint yet: full sync of messages matching the backfill query. The mailbox historyId is read
  BEFORE listing, so mail arriving during the backfill is picked up by the next incremental run.
* Checkpoint present: users.history.list returns only messages added since that historyId.
* Checkpoint too old (Gmail drops history after about a week): fall back to a full sync. Replays are
  no-ops in bronze, so re-listing already stored mail is safe, only slower.

Messages already in bronze are not downloaded again: each page's IDs are checked against bronze
first, so a resync costs one cheap query per page instead of a full download per stored message.
Gmail's RFC 822 bytes never change, so skipping the re-download loses no evidence; the replay
discrepancy check still applies to every message that is fetched.

Selection (SNX-77, docs/contracts/gmail-selection-v1.md): each listed message is first fetched as metadata only
(labels and a few headers) and decided by services.gmail_selection. Only included messages are downloaded in full
and stored, with their rule in parsed_payload["selection"]; skipped ones leave a content-free row in
app.message_selection_skips. Skipped messages are not in bronze, so a later resync decides them again (a thread
that has since become known includes them then); the skip table keeps one row per rules version.

Rule 1 (known thread) needs a thread's first message decided before its replies. Gmail lists messages newest
first, so a full sync lists every page before deciding anything and then works oldest first; history.list is
already oldest first. Threads included earlier in the run count as known, across pages too.

The checkpoint is written in the same transaction as the LAST page of a run. If a run dies midway,
the pages it committed stay (bronze dedupes them next time) and the next run restarts from the old
cursor, so no page is ever skipped.
"""

from __future__ import annotations

import itertools
import logging
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, replace

from psycopg2.extensions import connection as Connection

from services.checkpoints import Checkpoint, load_checkpoint
from services.gmail_client import GmailClient, HistoryExpired
from services.gmail_parsing import SOURCE_CHANNEL, canonical_address, decode_raw, parse_gmail_message
from services.gmail_selection import (
    METADATA_HEADERS,
    RULES_VERSION,
    Decision,
    KnownFacts,
    MessageMetadata,
    SelectionSettings,
    decide,
    is_internal,
)
from services.message_envelope import MessageEnvelope, QuarantinedMessage, SelectionSkip
from services.message_store import store_page, stored_message_ids
from services.selection_lookup import known_facts

log = logging.getLogger(__name__)

# Pages yield (message_ids, is_last_page, cursor_to_save_after_last_page).
PageSource = Iterator[tuple[list[str], bool, str]]
# What a page hands to store_page: stored messages, quarantined ones, and selection's skip records.
PageItem = MessageEnvelope | QuarantinedMessage | SelectionSkip


@dataclass(frozen=True)
class SyncSettings:
    # Optional Gmail label that marks lead-related mail (e.g. one applied by a Gmail filter). Set, only that label
    # is listed and selection runs in label-only mode (rule 0 alone). None lists the whole mailbox and selection's
    # rules decide. Applies to every run.
    label_id: str | None = None
    # Gmail search query bounding the FIRST (and any recovery) full sync, e.g. "newer_than:30d".
    # Incremental runs ignore it: the History API cannot filter by query.
    backfill_query: str | None = None
    # Selection settings (contract, Configuration): SolTech's own domains (GOOGLE_INTERNAL_DOMAINS), senders that
    # are never client communication (GMAIL_EXCLUDED_SENDERS) and the staff's include label (GMAIL_INCLUDE_LABEL_ID).
    internal_domains: frozenset[str] = frozenset()
    excluded_senders: frozenset[str] = frozenset()
    include_label_id: str | None = None

    def selection_for(self, account: str) -> SelectionSettings:
        """The selection settings for this mailbox. The mailbox's own address is always internal, whatever
        GOOGLE_INTERNAL_DOMAINS says: mail between it and SolTech staff is never client communication."""
        return SelectionSettings(
            internal_domains=self.internal_domains | {account},
            excluded_senders=self.excluded_senders,
            include_label_id=self.include_label_id,
            label_only=self.label_id is not None,
        )


def sync_mailbox(
    client: GmailClient, conn: Connection, settings: SyncSettings, job_run_id: str
) -> dict[str, int | str]:
    """Bring bronze up to date with the mailbox. Returns counts only (safe for logs and XCom)."""
    profile = client.get_profile()
    account = canonical_address(profile["emailAddress"])
    run = _Run(client, conn, account, settings.selection_for(account), job_run_id)
    cursor = load_checkpoint(conn, SOURCE_CHANNEL, account)

    if cursor is not None:
        try:
            # Materialize the first page now so an expired cursor is detected before anything is stored.
            pages = _history_pages(client, cursor, settings)
            first = next(pages)
            return run.over(itertools.chain([first], pages), mode="incremental")
        except HistoryExpired:
            log.warning("Stored Gmail historyId expired; running a full resync")
            return run.over(_full_pages(client, profile["historyId"], settings), mode="full_resync")

    return run.over(_full_pages(client, profile["historyId"], settings), mode="full")


# Every summary has all of these keys (0 when nothing happened), so monitoring can rely on its shape. The
# selection keys are Decision.count_key's, one per rule (contract, Scan counts); skipped_by_label is rule 0.
SUMMARY_COUNTS = (
    "pages",
    "inserted",
    "already_stored",
    "duplicate",
    "discrepancy",
    "quarantined",
    "inquiries_opened",
    "skipped_by_label",
    "deleted_before_fetch",
    "included_known_thread",
    "included_known_participant",
    "included_include_label",
    "included_external_contact",
    "included_label_only",
    "skipped_internal_only",
    "skipped_automated",
    "skipped_gmail_category",
    "skipped_excluded_sender",
)


class _Run:
    """One sync run over a sequence of pages: its counts, and the threads it has included so far."""

    def __init__(
        self, client: GmailClient, conn: Connection, account: str, selection: SelectionSettings, job_run_id: str
    ):
        self.client = client
        self.conn = conn
        self.account = account
        self.selection = selection
        self.job_run_id = job_run_id
        self.counts: Counter[str] = Counter(dict.fromkeys(SUMMARY_COUNTS, 0))
        # Threads this run has included: rule 1 treats them as known before their messages' page has committed.
        self.included_threads: set[str] = set()

    def over(self, pages: PageSource, mode: str) -> dict[str, int | str]:
        for message_ids, is_last, cursor in pages:
            stored = stored_message_ids(self.conn, SOURCE_CHANNEL, self.account, message_ids)
            self.counts["already_stored"] += len(stored)
            items = list(self._select_and_fetch([m for m in message_ids if m not in stored]))
            checkpoint = Checkpoint(SOURCE_CHANNEL, self.account, cursor) if is_last else None
            self.counts.update(store_page(self.conn, items, self.job_run_id, checkpoint))
            self.counts["pages"] += 1
        summary: dict[str, int | str] = {"mode": mode, **self.counts}
        log.info("Gmail sync finished: %s", summary)
        return summary

    def _select_and_fetch(self, message_ids: list[str]) -> Iterator[PageItem]:
        """Decide each message from its metadata, in list order; download and parse only the included ones.

        Gmail API errors propagate (the client already retried what is retryable). A message that fetched fine but
        cannot be parsed becomes a QuarantinedMessage instead of failing the page.
        """
        candidates = self._metadata(message_ids)
        known = self._known_facts(candidates)
        for message in candidates:
            decision = decide(message, self.selection, known)
            if not decision.include:
                self.counts[decision.count_key] += 1
                yield SelectionSkip(
                    SOURCE_CHANNEL,
                    self.account,
                    message.message_id,
                    message.thread_id,
                    decision.rule,
                    RULES_VERSION,
                )
                continue
            raw = self.client.get_raw_message(message.message_id)
            if raw is None:  # deleted between the metadata and the full download
                self.counts["deleted_before_fetch"] += 1
                continue
            self.counts[decision.count_key] += 1
            if message.thread_id is not None:
                self.included_threads.add(message.thread_id)
                known = replace(known, threads=known.threads | {message.thread_id})
            yield _parse_or_quarantine(raw, self.account, decision)

    def _metadata(self, message_ids: list[str]) -> list[MessageMetadata]:
        """format=metadata for each message: what selection reads, without bodies or attachments."""
        found = []
        for message_id in message_ids:
            item = self.client.get_message_metadata(message_id, METADATA_HEADERS)
            if item is None:
                self.counts["deleted_before_fetch"] += 1
            else:
                found.append(MessageMetadata.from_gmail(item))
        return found

    def _known_facts(self, candidates: list[MessageMetadata]) -> KnownFacts:
        """The page's known threads and people (two queries), plus the threads this run has already included."""
        if not candidates:
            return KnownFacts(threads=frozenset(self.included_threads))
        external = [
            address
            for message in candidates
            for address in message.participants()
            if not is_internal(address, self.selection.internal_domains)
        ]
        found = known_facts(self.conn, self.account, [m.thread_id for m in candidates if m.thread_id], external)
        return replace(found, threads=found.threads | self.included_threads)


def _full_pages(client: GmailClient, start_history_id: str, settings: SyncSettings) -> PageSource:
    """messages.list pages, oldest first; the cursor saved at the end is the historyId read before listing began.

    Gmail lists newest first, so every page is listed (IDs only, cheap) before the first is processed, then the
    pages are replayed in reverse with their order reversed: a thread's first message is decided before its
    replies (see the module docstring). A failure while listing stores nothing; the next run lists again.
    """
    listed: list[list[str]] = []
    page_token = None
    while True:
        ids, page_token = client.list_message_ids(settings.backfill_query, settings.label_id, page_token)
        listed.append(ids)
        if page_token is None:
            break
    for position, ids in enumerate(reversed(listed), start=1):
        yield list(reversed(ids)), position == len(listed), start_history_id


def _history_pages(client: GmailClient, start_history_id: str, settings: SyncSettings) -> PageSource:
    """history.list pages; the cursor saved at the end is the newest historyId Gmail reported."""
    page_token = None
    while True:
        ids, page_token, latest_history_id = client.list_history(start_history_id, settings.label_id, page_token)
        yield ids, page_token is None, latest_history_id
        if page_token is None:
            return


def _parse_or_quarantine(message: dict, account: str, decision: Decision) -> MessageEnvelope | QuarantinedMessage:
    """Parse one included message, recording its selection rule. Any parser exception quarantines it, so the
    cursor can move past it.

    The catch is deliberately broad: malformed MIME can raise many exception types from the email
    package. A parser bug would also land here, so a non-zero "quarantined" count needs checking.
    """
    try:
        envelope = parse_gmail_message(message, account)
        return replace(envelope, parsed_payload={**envelope.parsed_payload, "selection": decision.payload})
    except Exception as exc:  # noqa: BLE001 - see docstring
        return QuarantinedMessage(
            SOURCE_CHANNEL,
            account,
            message["id"],
            f"parse_error:{type(exc).__name__}",
            _raw_bytes_or_none(message),
        )


def _raw_bytes_or_none(message: dict) -> bytes | None:
    """The message's RFC 822 bytes for the quarantine record, if they decode at all."""
    try:
        return decode_raw(message["raw"])
    except Exception:  # noqa: BLE001 - evidence is best-effort; the quarantine row matters more
        return None
