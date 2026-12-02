"""An in-memory stand-in for CalendarClient that follows Google's sync-token protocol, for sync tests.

Unit and integration tests use it; the contract tests use the mock Google server instead. Every change bumps a
sequence number: a full listing returns the latest version of every event and a token for the current sequence; an
incremental listing returns the events changed since the token's sequence. Tokens carry a generation, so tokens
issued after an expiry are new strings (Google's are opaque and never reused); older ones raise SyncTokenExpired.
"""

from __future__ import annotations

from typing import Any

from services.calendar_client import EventsPage, SyncTokenExpired
from services.google_api import GoogleRetriesExhausted


class FakeCalendar:
    """Implements CalendarClient.list_events over an in-memory calendar.

    page_size makes multi-page listings; fail_on_list_call injects a failure on that call number; expire_tokens
    makes every token issued so far invalid; sync_token_on_full=False simulates a bounded full sync without a token.
    """

    def __init__(self, owner: str, time_zone: str = "Asia/Manila", page_size: int = 2):
        self.owner = owner
        self.time_zone = time_zone
        self.page_size = page_size
        self.events: dict[str, dict[str, Any]] = {}
        self.changed_at: dict[str, int] = {}
        self.sequence = 0
        self.generation = 0
        self.fail_on_list_call: int | None = None
        self.sync_token_on_full = True
        self.calls: list[dict[str, Any]] = []

    def put(self, event: dict[str, Any]) -> None:
        """Create or change an event (a new etag each time, as Google does)."""
        self.sequence += 1
        self.events[event["id"]] = {**event, "etag": f'"{self.sequence}"'}
        self.changed_at[event["id"]] = self.sequence

    def cancel(self, event_id: str) -> None:
        """Cancel it; listings then return Google's minimal cancelled form."""
        self.sequence += 1
        self.events[event_id] = {
            "kind": "calendar#event",
            "id": event_id,
            "etag": f'"{self.sequence}"',
            "status": "cancelled",
        }
        self.changed_at[event_id] = self.sequence

    def expire_tokens(self) -> None:
        self.generation += 1  # every token issued so far is now expired

    def list_events(self, calendar_id, sync_token=None, page_token=None, time_min=None) -> EventsPage:
        self.calls.append(
            {"calendar_id": calendar_id, "sync_token": sync_token, "page_token": page_token, "time_min": time_min}
        )
        if len(self.calls) == self.fail_on_list_call:
            raise GoogleRetriesExhausted("injected failure")
        if sync_token is not None:
            generation, since = (int(part) for part in sync_token.removeprefix("tok-").split("-"))
            if generation != self.generation:
                raise SyncTokenExpired("expired")
            ids = [i for i in self.events if self.changed_at[i] > since]
        else:
            ids = list(self.events)
        start = int(page_token or 0)
        end = start + self.page_size
        last = end >= len(ids)
        token = None
        if last and (sync_token is not None or self.sync_token_on_full):
            token = f"tok-{self.generation}-{self.sequence}"
        return EventsPage(
            events=[self.events[i] for i in ids[start:end]],
            next_page_token=None if last else str(end),
            next_sync_token=token,
            calendar_summary=self.owner,
            calendar_time_zone=self.time_zone,
        )
