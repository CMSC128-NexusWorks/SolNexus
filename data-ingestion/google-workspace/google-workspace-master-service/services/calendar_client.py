"""Thin, read-only Google Calendar REST client: the one Calendar call the connector needs (events.list).

Retries, OAuth and error classification come from google_api, shared with the Gmail client. This module only knows
Calendar's endpoint and what its errors mean: a 410 on events.list means the sync token expired
(fullSyncRequired), so the caller must run a full sync again (docs/contracts/google-calendar-v1.md, Incremental sync).

Every listing asks for:

- singleEvents=true: recurring series come back as their occurrences, each with a stable ID, so a moved or
  cancelled occurrence is tracked like any single event.
- showDeleted=true: cancelled events come back too, in Google's minimal form (ID and status guaranteed), on full
  syncs as well as incremental ones. A full sync after an expired token must still see a booking that was
  cancelled in the meantime, or silver would keep showing it as scheduled.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any
from urllib.parse import quote

import requests

from services.google_api import (
    DEFAULT_RETRY_POLICY,
    GOOGLE_TOKEN_URI,
    GoogleApi,
    GoogleApiError,
    GoogleGone,
    RetryPolicy,
    authorized_session,
)

# Where Calendar lives: Google by default, the mock Google server in local runs and contract tests
# (e.g. "http://google-workspace-mock:8090/calendar/v3"). An ordinary configurable address, like a database URL.
API_ROOT = "https://www.googleapis.com/calendar/v3"
# Least privilege that can read events: no write scope, ever (calendar contract, Source and access).
READONLY_SCOPE = "https://www.googleapis.com/auth/calendar.events.readonly"
# Events per page. Google's default is 250 and its maximum 2,500; a page is stored in one transaction, so a
# moderate size keeps transactions short.
PAGE_SIZE = 250


class SyncTokenExpired(GoogleApiError):
    """The stored sync token is no longer valid (410 fullSyncRequired); the caller must run a full sync."""


@dataclass(frozen=True)
class EventsPage:
    """One page of events.list.

    next_sync_token is set only on the LAST page of a listing: it is the cursor to store once every page has been
    written. calendar_time_zone places all-day events, which carry a date but no time.
    """

    events: list[dict[str, Any]]
    next_page_token: str | None
    next_sync_token: str | None
    calendar_summary: str | None
    calendar_time_zone: str | None


class CalendarClient:
    def __init__(
        self,
        session: requests.Session,
        retry_policy: RetryPolicy = DEFAULT_RETRY_POLICY,
        sleep: Callable[[float], None] = time.sleep,
        api_root: str = API_ROOT,
    ) -> None:
        self._api = GoogleApi(session, api_root.rstrip("/"), "Calendar", retry_policy, sleep)

    @classmethod
    def from_token_file(cls, token_path: str, token_uri: str = GOOGLE_TOKEN_URI, **kwargs: Any) -> CalendarClient:
        """Client for the calendars of the account whose OAuth token is at token_path.

        The same authorized-user file as Gmail: one consent covers both scopes. As with Gmail, token_uri and
        api_root are configuration, Google's by default and the mock's in local runs; the client cannot tell them
        apart. Other keyword arguments (retry_policy, sleep, api_root) go to the constructor.
        """
        return cls(authorized_session(token_path, [READONLY_SCOPE], token_uri), **kwargs)

    def list_events(
        self,
        calendar_id: str,
        sync_token: str | None = None,
        page_token: str | None = None,
        time_min: str | None = None,
    ) -> EventsPage:
        """One page of events.list.

        Full sync: no sync_token; time_min (RFC 3339 with offset) may bound it. Incremental sync: the stored
        sync_token, and nothing else, because Google refuses time filters alongside a token. Follow
        next_page_token with the same arguments until a page carries next_sync_token.
        """
        if sync_token and time_min:
            # Caller error, caught here rather than as Google's 400: the token alone defines an incremental sync.
            raise ValueError("time_min cannot be combined with sync_token")
        params = {
            "singleEvents": "true",
            "showDeleted": "true",
            "maxResults": PAGE_SIZE,
            "syncToken": sync_token,
            "pageToken": page_token,
            "timeMin": time_min,
        }
        # Calendar IDs can contain "@" and "#" (e.g. shared calendars); quote them so they stay one path segment.
        path = f"/calendars/{quote(calendar_id, safe='')}/events"
        try:
            body = self._api.get(path, params)
        except GoogleGone as exc:
            if sync_token is None:
                raise  # a 410 without a token is not an expired cursor; let it surface as it is
            raise SyncTokenExpired("stored sync token is no longer valid; a full sync is required") from exc
        return EventsPage(
            events=body.get("items", []),
            next_page_token=body.get("nextPageToken"),
            next_sync_token=body.get("nextSyncToken"),
            calendar_summary=body.get("summary"),
            calendar_time_zone=body.get("timeZone"),
        )
