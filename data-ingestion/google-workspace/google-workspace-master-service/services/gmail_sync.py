"""Incremental Gmail sync for one mailbox: list -> fetch -> store, page by page.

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
from dataclasses import dataclass

from psycopg2.extensions import connection as Connection

from services.checkpoints import Checkpoint, load_checkpoint
from services.gmail_client import GmailClient, HistoryExpired
from services.gmail_parsing import (
    SOURCE_CHANNEL,
    canonical_address,
    decode_raw,
    parse_gmail_message,
    should_ingest,
)
from services.message_envelope import MessageEnvelope, QuarantinedMessage
from services.message_store import store_page, stored_message_ids

log = logging.getLogger(__name__)

# Pages yield (message_ids, is_last_page, cursor_to_save_after_last_page).
PageSource = Iterator[tuple[list[str], bool, str]]


@dataclass(frozen=True)
class SyncSettings:
    # Optional Gmail label that marks lead-related mail (e.g. one applied by a Gmail filter). None
    # ingests the whole mailbox apart from drafts/spam/trash/chats. Applies to every run.
    label_id: str | None = None
    # Gmail search query bounding the FIRST (and any recovery) full sync, e.g. "newer_than:30d".
    # Incremental runs ignore it: the History API cannot filter by query.
    backfill_query: str | None = None


def sync_mailbox(
    client: GmailClient, conn: Connection, settings: SyncSettings, job_run_id: str
) -> dict[str, int | str]:
    """Bring bronze up to date with the mailbox. Returns counts only (safe for logs and XCom)."""
    profile = client.get_profile()
    account = canonical_address(profile["emailAddress"])
    cursor = load_checkpoint(conn, SOURCE_CHANNEL, account)

    if cursor is not None:
        try:
            # Materialize the first page now so an expired cursor is detected before anything is stored.
            pages = _history_pages(client, cursor, settings)
            first = next(pages)
            return _run(client, conn, account, itertools.chain([first], pages), job_run_id, mode="incremental")
        except HistoryExpired:
            log.warning("Stored Gmail historyId expired; running a full resync")
            return _run(
                client,
                conn,
                account,
                _full_pages(client, profile["historyId"], settings),
                job_run_id,
                mode="full_resync",
            )

    return _run(client, conn, account, _full_pages(client, profile["historyId"], settings), job_run_id, mode="full")


# Every summary has all of these keys (0 when nothing happened), so monitoring can rely on its shape.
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
)


def _run(
    client: GmailClient, conn: Connection, account: str, pages: PageSource, job_run_id: str, mode: str
) -> dict[str, int | str]:
    counts: Counter[str] = Counter(dict.fromkeys(SUMMARY_COUNTS, 0))
    for message_ids, is_last, cursor in pages:
        known = stored_message_ids(conn, SOURCE_CHANNEL, account, message_ids)
        counts["already_stored"] += len(known)
        items = list(_fetch(client, account, [m for m in message_ids if m not in known], counts))
        checkpoint = Checkpoint(SOURCE_CHANNEL, account, cursor) if is_last else None
        counts.update(store_page(conn, items, job_run_id, checkpoint))
        counts["pages"] += 1
    summary: dict[str, int | str] = {"mode": mode, **counts}
    log.info("Gmail sync finished: %s", summary)
    return summary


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


def _fetch(
    client: GmailClient, account: str, message_ids: list[str], counts: Counter[str]
) -> Iterator[MessageEnvelope | QuarantinedMessage]:
    """Fetch and parse each listed message, counting the ones that are not stored and why.

    Gmail API errors propagate (the client already retried what is retryable). A message that fetched
    fine but cannot be parsed becomes a QuarantinedMessage instead of failing the page.
    """
    for message_id in message_ids:
        message = client.get_raw_message(message_id)
        if message is None:
            counts["deleted_before_fetch"] += 1
        elif not should_ingest(message.get("labelIds")):
            counts["skipped_by_label"] += 1
        else:
            yield _parse_or_quarantine(message, account)


def _parse_or_quarantine(message: dict, account: str) -> MessageEnvelope | QuarantinedMessage:
    """Parse one message. Any parser exception quarantines it, so the cursor can move past it.

    The catch is deliberately broad: malformed MIME can raise many exception types from the email
    package. A parser bug would also land here, so a non-zero "quarantined" count needs checking.
    """
    try:
        return parse_gmail_message(message, account)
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
