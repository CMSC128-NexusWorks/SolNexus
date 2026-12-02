"""Calendar sync end to end against a real PostgreSQL, with an in-memory calendar (tests/fake_calendar.py).

Integration: needs SOLNEXUS_TEST_DATABASE_URL. Each test uses its own account and invitees, so bronze rows (which
cannot be deleted) never meet another test's.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest

from services.calendar_sync import CalendarAccountMismatch, CalendarSyncSettings, sync_calendar
from services.checkpoints import load_checkpoint
from services.google_api import GoogleRetriesExhausted
from tests.fake_calendar import FakeCalendar

NOW = datetime(2026, 12, 2, 0, 0, tzinfo=UTC)
SETTINGS = CalendarSyncSettings(internal_domains=frozenset({"soltech.example.test"}), backfill_days=90)


@pytest.fixture
def account() -> str:
    return f"sales-{uuid.uuid4().hex[:10]}@soltech.example.test"


@pytest.fixture
def calendar(account) -> FakeCalendar:
    """A calendar with three bookings, an internal meeting and a page size of 2 (so listings span pages)."""
    fake = FakeCalendar(owner=account)
    for n in range(3):
        fake.put(booking(account, f"evt-demo-{n}", f"owner{n}-{uuid.uuid4().hex[:6]}@clinic.example.test"))
    fake.put(
        {
            "id": "evt-standup",
            "status": "confirmed",
            "attendees": [{"email": account}, {"email": "dev@soltech.example.test"}],
            "start": {"dateTime": "2026-12-09T09:00:00+08:00"},
            "end": {"dateTime": "2026-12-09T09:15:00+08:00"},
        }
    )
    return fake


def booking(account: str, event_id: str, invitee: str, day: int = 10) -> dict:
    return {
        "kind": "calendar#event",
        "id": event_id,
        "status": "confirmed",
        "organizer": {"email": account},
        "attendees": [{"email": account, "organizer": True}, {"email": invitee}],
        "start": {"dateTime": f"2026-12-{day}T10:00:00+08:00"},
        "end": {"dateTime": f"2026-12-{day}T10:30:00+08:00"},
    }


def sync(calendar, db, account, settings=SETTINGS):
    return sync_calendar(calendar, db, account, settings, job_run_id="scan:test", now=lambda: NOW)


def stored_versions(db, account) -> int:
    with db.cursor() as cur:
        cur.execute("SELECT count(*) FROM bronze.raw_calendar_events WHERE source_account_id = %s", (account,))
        count = cur.fetchone()[0]
    db.commit()
    return count


def test_first_run_is_a_bounded_full_sync_that_saves_the_token(db, account, calendar):
    summary = sync(calendar, db, account)

    assert summary["mode"] == "full" and summary["pages"] == 2
    assert (summary["inserted"], summary["skipped_not_selected"], summary["inquiries_opened"]) == (3, 1, 3)
    assert calendar.calls[0]["time_min"] == "2026-09-03T00:00:00+00:00"  # 90 days before NOW
    assert load_checkpoint(db, "google_calendar", account, "primary") == f"tok-0-{calendar.sequence}"


def test_the_next_run_reads_only_changes_without_a_time_bound(db, account, calendar):
    sync(calendar, db, account)
    calendar.put(booking(account, "evt-demo-0", calendar.events["evt-demo-0"]["attendees"][1]["email"], day=12))
    calendar.cancel("evt-demo-1")

    summary = sync(calendar, db, account)

    assert summary["mode"] == "incremental" and summary["inserted"] == 2  # the reschedule and the cancellation
    assert calendar.calls[-1]["sync_token"] and calendar.calls[-1]["time_min"] is None
    assert stored_versions(db, account) == 5


def test_a_rerun_with_nothing_new_changes_nothing(db, account, calendar):
    sync(calendar, db, account)

    summary = sync(calendar, db, account)

    assert summary["mode"] == "incremental" and summary["inserted"] == 0 and stored_versions(db, account) == 3


def test_an_expired_token_falls_back_to_a_full_resync_without_duplicates(db, account, calendar):
    sync(calendar, db, account)
    calendar.expire_tokens()

    summary = sync(calendar, db, account)

    assert summary["mode"] == "full_resync"
    assert summary["inserted"] == 0 and summary["already_stored"] == 3  # bronze ignored the versions it holds
    assert stored_versions(db, account) == 3
    assert load_checkpoint(db, "google_calendar", account, "primary") == f"tok-1-{calendar.sequence}"


def test_a_failure_mid_run_keeps_committed_pages_and_saves_no_token(db, account, calendar):
    calendar.fail_on_list_call = 2  # the second page

    with pytest.raises(GoogleRetriesExhausted):
        sync(calendar, db, account)

    assert stored_versions(db, account) == 2  # page 1 committed
    assert load_checkpoint(db, "google_calendar", account, "primary") is None  # so the next run starts over
    calendar.fail_on_list_call = None
    assert sync(calendar, db, account)["mode"] == "full" and stored_versions(db, account) == 3


def test_a_full_sync_without_a_token_saves_no_cursor_and_says_so(db, account, calendar):
    calendar.sync_token_on_full = False  # the contract's open question, answered "no"

    summary = sync(calendar, db, account)

    assert summary["full_sync_without_token"] == 1
    assert load_checkpoint(db, "google_calendar", account, "primary") is None


def test_an_unbounded_full_sync_sends_no_time_bound(db, account, calendar):
    sync(calendar, db, account, CalendarSyncSettings(internal_domains=SETTINGS.internal_domains, backfill_days=None))

    assert calendar.calls[0]["time_min"] is None


def test_unusable_events_are_quarantined_or_counted_and_the_token_still_moves(db, account, calendar):
    calendar.events["evt-demo-2"] = {**calendar.events["evt-demo-2"], "start": None}  # live event without a start
    calendar.events["no-id"] = {"status": "confirmed"}  # cannot even be keyed
    calendar.changed_at["no-id"] = calendar.sequence

    summary = sync(calendar, db, account)

    assert summary["quarantined"] == 1 and summary["unidentifiable"] == 1
    assert load_checkpoint(db, "google_calendar", account, "primary") is not None


def test_another_accounts_calendar_is_refused_before_anything_is_stored(db, account, calendar):
    calendar.owner = "someone.else@soltech.example.test"

    with pytest.raises(CalendarAccountMismatch) as exc_info:
        sync(calendar, db, account)

    assert stored_versions(db, account) == 0 and "someone.else" not in str(exc_info.value)


def test_the_summary_contains_no_addresses(db, account, calendar):
    summary = sync(calendar, db, account)

    assert all(isinstance(value, int) for key, value in summary.items() if key != "mode")


def test_a_primary_calendar_titled_with_a_name_is_not_mistaken_for_another_account(db, account, calendar):
    # Only an address can be compared; a display name (to confirm in the live check) must not fail every scan.
    calendar.owner = "SolTech Sales"

    assert sync(calendar, db, account)["inserted"] == 3
