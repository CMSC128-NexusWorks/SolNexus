"""Unit tests for the Calendar client's events.list, using a fake HTTP session.

Retries and error classification are the shared layer's job (test_google_api.py)."""

from __future__ import annotations

import pytest
import requests

from services.calendar_client import PAGE_SIZE, CalendarClient, EventsPage, SyncTokenExpired
from services.google_api import GoogleGone, RetryPolicy


def response(status: int, body: dict | None = None) -> requests.Response:
    resp = requests.Response()
    resp.status_code = status
    resp._content = requests.compat.json.dumps(body or {}).encode()
    return resp


def error(status: int, reason: str) -> requests.Response:
    return response(status, {"error": {"code": status, "errors": [{"reason": reason}]}})


class FakeSession:
    """Returns the queued responses in order and records each request's URL and parameters."""

    def __init__(self, *outcomes):
        self.outcomes = list(outcomes)
        self.requests: list[tuple[str, dict]] = []

    def get(self, url, params=None, timeout=None):
        assert timeout is not None, "every call must set a timeout"
        self.requests.append((url, dict(params or {})))
        return self.outcomes.pop(0)


def client(*outcomes, api_root: str = "https://calendar.test/calendar/v3"):
    session = FakeSession(*outcomes)
    return CalendarClient(session, RetryPolicy(max_retries=2), sleep=lambda _s: None, api_root=api_root), session


PAGE = {
    "kind": "calendar#events",
    "summary": "sales@soltech.example.test",
    "timeZone": "Asia/Manila",
    "items": [{"id": "evt-1", "status": "confirmed"}, {"id": "evt-2", "status": "cancelled"}],
    "nextPageToken": "page-2",
}


def test_a_page_returns_events_cursor_tokens_and_the_calendars_time_zone():
    calendar, _ = client(response(200, PAGE))

    page = calendar.list_events("primary")

    assert page == EventsPage(
        events=PAGE["items"],
        next_page_token="page-2",
        next_sync_token=None,
        calendar_summary="sales@soltech.example.test",
        calendar_time_zone="Asia/Manila",
    )


def test_the_last_page_carries_the_sync_token():
    calendar, _ = client(response(200, {"items": [], "nextSyncToken": "sync-1"}))

    page = calendar.list_events("primary", page_token="page-2")

    assert page.next_page_token is None and page.next_sync_token == "sync-1"


def test_every_listing_expands_recurrences_and_includes_cancellations():
    calendar, session = client(response(200, {"items": []}))

    calendar.list_events("primary", time_min="2026-09-01T00:00:00+08:00")

    url, params = session.requests[0]
    assert url == "https://calendar.test/calendar/v3/calendars/primary/events"
    assert params == {
        "singleEvents": "true",
        "showDeleted": "true",  # a cancellation must be seen on a full sync too
        "maxResults": PAGE_SIZE,
        "timeMin": "2026-09-01T00:00:00+08:00",
    }


def test_an_incremental_listing_sends_only_the_token_and_the_page():
    calendar, session = client(response(200, {"items": []}))

    calendar.list_events("primary", sync_token="sync-1", page_token="page-3")

    params = session.requests[0][1]
    assert params["syncToken"] == "sync-1" and params["pageToken"] == "page-3" and "timeMin" not in params


def test_a_time_bound_is_refused_alongside_a_token():
    calendar, session = client()

    with pytest.raises(ValueError, match="time_min"):
        calendar.list_events("primary", sync_token="sync-1", time_min="2026-09-01T00:00:00+08:00")
    assert session.requests == []  # refused before any request


def test_an_expired_token_is_reported_distinctly():
    calendar, _ = client(error(410, "fullSyncRequired"))

    with pytest.raises(SyncTokenExpired):
        calendar.list_events("primary", sync_token="sync-old")


def test_a_410_without_a_token_is_not_mistaken_for_an_expired_cursor():
    calendar, _ = client(error(410, "deleted"))

    with pytest.raises(GoogleGone) as exc_info:
        calendar.list_events("primary")
    assert not isinstance(exc_info.value, SyncTokenExpired)


def test_shared_calendar_ids_stay_one_path_segment():
    calendar, session = client(response(200, {"items": []}))

    calendar.list_events("bookings#team@group.calendar.google.com")

    assert session.requests[0][0].endswith("/calendars/bookings%23team%40group.calendar.google.com/events")


def test_api_root_is_configurable_so_the_client_can_target_the_mock():
    calendar, session = client(response(200, {"items": []}), api_root="http://google-workspace-mock:8090/calendar/v3/")

    calendar.list_events("primary")

    assert session.requests[0][0] == "http://google-workspace-mock:8090/calendar/v3/calendars/primary/events"
