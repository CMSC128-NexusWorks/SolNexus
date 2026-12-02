"""Incremental Google Calendar sync for one calendar: list -> parse -> store, page by page (SNX-72).

Cursor: Calendar's nextSyncToken, stored in app.ingestion_checkpoints under (google_calendar, account, calendar ID).

* No cursor yet: a full sync of the calendar, bounded to events from `backfill_days` ago (timeMin), then save the
  sync token from the last page.
* Cursor present: events.list with the token returns only events changed since, cancellations included.
* Token expired (410), at the first page or mid-listing: start over with a full sync. Pages already stored are
  harmless, because bronze ignores versions it holds (same etag).

The cursor is saved in the same transaction as the LAST page (calendar_store), so a failed run restarts from the old
cursor and no change is ever skipped. Whether Google returns a sync token for a full sync bounded by timeMin is an
open question for the live check (calendar contract): if the last page carries none, no cursor is saved, the next run
is a full sync again (slower, never wrong), and the summary counts it as `full_sync_without_token`.

Before anything is written, the primary calendar's summary (Google sets it to the owner's address) must be the
configured account: a token file for another account must not ingest that account's calendar.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Protocol

from psycopg2.extensions import connection as Connection

from services.calendar_client import EventsPage, SyncTokenExpired
from services.calendar_parsing import (
    SOURCE_CHANNEL,
    CalendarEventUnusable,
    CalendarEventVersion,
    QuarantinedCalendarEvent,
    parse_calendar_event,
    quarantine_record,
)
from services.calendar_store import store_calendar_page
from services.checkpoints import Checkpoint, load_checkpoint
from services.gmail_parsing import canonical_address

log = logging.getLogger(__name__)

PRIMARY_CALENDAR = "primary"


class CalendarAccountMismatch(Exception):
    """The token reaches a different account's primary calendar than the configured one. Names no address."""


class EventLister(Protocol):
    """What the sync needs from CalendarClient (tests pass an in-memory fake)."""

    def list_events(
        self,
        calendar_id: str,
        sync_token: str | None = None,
        page_token: str | None = None,
        time_min: str | None = None,
    ) -> EventsPage: ...


@dataclass(frozen=True)
class CalendarSyncSettings:
    # SolTech's own domains: attendees there are not external (GOOGLE_INTERNAL_DOMAINS).
    internal_domains: frozenset[str]
    # Which calendar to read (GOOGLE_CALENDAR_ID). "primary" is the connected account's own calendar.
    calendar_id: str = PRIMARY_CALENDAR
    # Bounds the first (and any recovery) full sync to events from this many days ago; None reads the whole
    # calendar. The contract's proposed default is 90.
    backfill_days: int | None = 90


# Every summary has all of these keys (0 when nothing happened), so monitoring can rely on its shape.
SUMMARY_COUNTS = (
    "pages",
    "inserted",
    "already_stored",
    "skipped_not_selected",
    "quarantined",
    "unidentifiable",
    "inquiries_opened",
    "re_resolved",
    "full_sync_without_token",
)


def sync_calendar(
    client: EventLister,
    conn: Connection,
    account_email: str,
    settings: CalendarSyncSettings,
    job_run_id: str,
    now: Callable[[], datetime] = lambda: datetime.now(UTC),
) -> dict[str, int | str]:
    """Bring bronze up to date with one calendar. Returns counts only (safe for logs, XCom and the scan row)."""
    account = canonical_address(account_email)
    counts: Counter[str] = Counter(dict.fromkeys(SUMMARY_COUNTS, 0))
    cursor = load_checkpoint(conn, SOURCE_CHANNEL, account, settings.calendar_id)
    if cursor is not None:
        try:
            _run(client, conn, account, settings, _pages(client, settings, sync_token=cursor), job_run_id, counts)
            return _summary("incremental", counts)
        except SyncTokenExpired:
            log.warning("Stored Calendar sync token expired; running a full resync")
            mode = "full_resync"
    else:
        mode = "full"
    time_min = _time_min(settings, now)
    _run(client, conn, account, settings, _pages(client, settings, time_min=time_min), job_run_id, counts)
    return _summary(mode, counts)


def _run(
    client: EventLister,
    conn: Connection,
    account: str,
    settings: CalendarSyncSettings,
    pages: Iterator[EventsPage],
    job_run_id: str,
    counts: Counter[str],
) -> None:
    for index, page in enumerate(pages):
        if index == 0:
            _check_account(page, account, settings.calendar_id)
        items = list(_parse(page, account, settings, counts))
        checkpoint = None
        if page.next_page_token is None:  # the last page
            if page.next_sync_token:
                checkpoint = Checkpoint(SOURCE_CHANNEL, account, page.next_sync_token, settings.calendar_id)
            else:
                log.warning("Calendar returned no sync token for this full sync; the next run is a full sync again")
                counts["full_sync_without_token"] += 1
        counts.update(store_calendar_page(conn, items, job_run_id, checkpoint))
        counts["pages"] += 1


def _pages(
    client: EventLister, settings: CalendarSyncSettings, sync_token: str | None = None, time_min: str | None = None
) -> Iterator[EventsPage]:
    """events.list pages, following nextPageToken with the same arguments until the last page."""
    page_token = None
    while True:
        page = client.list_events(settings.calendar_id, sync_token=sync_token, page_token=page_token, time_min=time_min)
        yield page
        page_token = page.next_page_token
        if page_token is None:
            return


def _parse(
    page: EventsPage, account: str, settings: CalendarSyncSettings, counts: Counter[str]
) -> Iterator[CalendarEventVersion | QuarantinedCalendarEvent]:
    for event in page.events:
        try:
            yield parse_calendar_event(
                event, account, settings.calendar_id, page.calendar_time_zone, settings.internal_domains
            )
        except CalendarEventUnusable as exc:
            record = quarantine_record(event, account, settings.calendar_id, exc)
            if record is None:
                counts["unidentifiable"] += 1  # no event ID: nothing to key a quarantine row by
            else:
                yield record


def _check_account(page: EventsPage, account: str, calendar_id: str) -> None:
    """On the primary calendar, Google's summary is normally the owner's address; it must be the configured account.

    Only an address can be compared: if the summary is a display name instead (to confirm in the live check), the
    check is skipped rather than failing every scan as a mismatch. The Gmail scan of the same token still checks
    the account through the mailbox profile.
    """
    if calendar_id != PRIMARY_CALENDAR or not page.calendar_summary or "@" not in page.calendar_summary:
        return
    if canonical_address(page.calendar_summary) != account:
        raise CalendarAccountMismatch("the token file reaches a different calendar than GOOGLE_ACCOUNT_EMAIL")


def _time_min(settings: CalendarSyncSettings, now: Callable[[], datetime]) -> str | None:
    """RFC 3339 with an offset, as Google requires; None for an unbounded full sync."""
    if settings.backfill_days is None:
        return None
    return (now() - timedelta(days=settings.backfill_days)).astimezone(UTC).isoformat()


def _summary(mode: str, counts: Counter[str]) -> dict[str, int | str]:
    summary: dict[str, int | str] = {"mode": mode, **counts}
    log.info("Calendar sync finished: %s", summary)
    return summary
