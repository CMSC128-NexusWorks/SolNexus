"""Contract: the master's real Calendar client and sync (calendar_client, calendar_sync) against the mock.

What runs for real here (SNX-72): google-auth refreshing an access token from a token file, events.list over HTTP
with paging and sync tokens, 410 recovery, Google's minimal cancelled form, the Calendly description parser, the
per-event resolution and booking inquiries, and the bronze writes in Postgres. Only Google is replaced, by the mock
container, driven through its /_mock controls.

Dataset facts relied on (the mock's datasets/README.md): 13 seeded events (series expanded); 11 have an external
attendee and are stored, the internal stand-up and the personal block are not. Bronze is append-only and shared with
earlier runs, so assertions count what a sync did (inserted + already stored), never absolute row totals; new events
use IDs no earlier run used.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

import pytest
from conftest import MOCK_MAILBOX
from services.calendar_client import CalendarClient
from services.calendar_sync import CalendarSyncSettings, sync_calendar
from services.checkpoints import load_checkpoint
from services.gmail_client import GmailClient
from services.gmail_sync import SyncSettings, sync_mailbox
from services.google_api import GoogleAuthError, GoogleQuotaExhausted, RetryPolicy

SETTINGS = CalendarSyncSettings(internal_domains=frozenset({"soltech.example.test"}), backfill_days=90)
# The dataset's seed time: the mock's clock starts there, so measuring the 90-day window from it keeps every
# seeded booking inside the window whenever the tests run.
SEEDED_AT = datetime(2026, 11, 20, tzinfo=UTC)
SEEDED_EXTERNAL_EVENTS = 11


@pytest.fixture
def sleeps() -> list[float]:
    return []


@pytest.fixture
def calendar(token_file, mock_url, mock_token_uri, sleeps) -> CalendarClient:
    """The production client from a token file, as the master builds it; only its two addresses are the mock's."""
    return CalendarClient.from_token_file(
        token_file,
        token_uri=mock_token_uri,
        api_root=f"{mock_url}/calendar/v3",
        retry_policy=RetryPolicy(max_retries=3),
        sleep=sleeps.append,
    )


def sync(calendar, db, job_run_id):
    return sync_calendar(calendar, db, MOCK_MAILBOX, SETTINGS, job_run_id=job_run_id, now=lambda: SEEDED_AT)


def query(db, sql: str, *params) -> list[tuple]:
    with db.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
    db.commit()
    return rows


def latest_version(db, event_id: str) -> tuple:
    """(external_participant_id, starts_at, parsed_payload) of the event's newest stored version."""
    return query(
        db,
        """
        SELECT external_participant_id, starts_at, parsed_payload FROM bronze.raw_calendar_events
        WHERE source_account_id = %s AND source_event_id = %s
        ORDER BY ingested_at DESC LIMIT 1
        """,
        MOCK_MAILBOX,
        event_id,
    )[0]


def new_booking(invitee: str) -> dict:
    """A Calendly booking in the mock's dataset schema, with an ID no earlier run used."""
    event_id = f"evt-contract-{uuid.uuid4().hex[:10]}"
    return {
        "id": event_id,
        "summary": "30 Minute Meeting between SolTech Sales and a contract-test invitee",
        "description": f"Invitee: Test Invitee\nInvitee Email: {invitee}\n\nPowered by Calendly.com",
        "organizer": MOCK_MAILBOX,
        "attendees": [{"email": MOCK_MAILBOX, "response_status": "accepted"}, {"email": invitee}],
        "start": {"date_time": "2026-12-15T10:00:00", "time_zone": "Asia/Manila"},
        "end": {"date_time": "2026-12-15T10:30:00", "time_zone": "Asia/Manila"},
    }


# --- full and incremental sync ---


def test_a_full_sync_stores_every_external_event_and_saves_the_sync_token(calendar, db, job_run_id):
    summary = sync(calendar, db, job_run_id)

    assert summary["mode"] == "full"
    assert summary["inserted"] + summary["already_stored"] == SEEDED_EXTERNAL_EVENTS
    assert summary["skipped_not_selected"] == 2  # the internal stand-up and the personal block
    # The contract's open question, answered for the mock: a full sync bounded by timeMin still returns a token.
    # Google's own answer is part of the live check.
    assert summary["full_sync_without_token"] == 0
    assert load_checkpoint(db, "google_calendar", MOCK_MAILBOX, "primary")


def test_a_replayed_sync_stores_nothing_new(calendar, db, job_run_id):
    sync(calendar, db, job_run_id)

    summary = sync(calendar, db, job_run_id)

    assert (summary["mode"], summary["inserted"]) == ("incremental", 0)


def test_an_expired_token_triggers_a_full_resync_without_duplicates(calendar, db, job_run_id, mock_control):
    sync(calendar, db, job_run_id)
    mock_control("calendar/expire-sync-tokens")

    summary = sync(calendar, db, job_run_id)

    assert summary["mode"] == "full_resync"
    assert (summary["inserted"], summary["already_stored"]) == (0, SEEDED_EXTERNAL_EVENTS)


# --- the booking lifecycle (the ticket's first acceptance criterion) ---


def test_create_reschedule_and_cancel_give_three_versions_and_one_resolution(calendar, db, job_run_id, mock_control):
    invitee = f"owner-{uuid.uuid4().hex[:8]}@contract-clinic.example.test"
    booking = new_booking(invitee)
    sync(calendar, db, job_run_id)  # start from a cursor, so the lifecycle arrives incrementally

    mock_control("calendar/events", booking)
    created = sync(calendar, db, job_run_id)
    mock_control(
        f"calendar/events/{booking['id']}/reschedule",
        {
            "start": {"date_time": "2026-12-16T15:00:00", "time_zone": "Asia/Manila"},
            "end": {"date_time": "2026-12-16T15:30:00", "time_zone": "Asia/Manila"},
        },
    )
    moved = sync(calendar, db, job_run_id)
    mock_control(f"calendar/events/{booking['id']}/cancel")
    cancelled = sync(calendar, db, job_run_id)

    assert (created["inserted"], moved["inserted"], cancelled["inserted"]) == (1, 1, 1)
    versions = query(
        db,
        """
        SELECT event_status FROM bronze.raw_calendar_events
        WHERE source_account_id = %s AND source_event_id = %s ORDER BY ingested_at
        """,
        MOCK_MAILBOX,
        booking["id"],
    )
    assert [row[0] for row in versions] == ["confirmed", "confirmed", "cancelled"]
    resolutions = query(
        db,
        """
        SELECT r.review_reason, count(e.event_id)
        FROM app.calendar_event_resolutions r
        JOIN app.calendar_event_resolution_events e USING (source_account_id, source_calendar_id, source_event_id)
        WHERE r.source_account_id = %s AND r.source_event_id = %s GROUP BY r.review_reason
        """,
        MOCK_MAILBOX,
        booking["id"],
    )
    assert resolutions == [("no_match", 1)]  # one decision, made once: the reschedule and cancellation kept it


# --- what the real wire format carries ---


def test_a_booking_with_a_guest_is_keyed_by_the_invitee_with_the_forms_answers(calendar, db, job_run_id):
    sync(calendar, db, job_run_id)

    participant, _, parsed = latest_version(db, "evt-calendly-villanueva-demo")

    assert participant == "carlo.villanueva@villanuevamedical.example.test"  # not the guest
    assert parsed["calendly"]["clinic_name"] == "Villanueva Medical Clinic (Iloilo City)"
    assert parsed["calendly"]["guests"] == ["lisa.manager@villanuevamedical.example.test"]


def test_times_come_through_with_their_zones(calendar, db, job_run_id):
    sync(calendar, db, job_run_id)

    _, onboarding_start, onboarding = latest_version(db, "evt-northpoint-onboarding-day")
    _, us_demo_start, _ = latest_version(db, "evt-calendly-villanueva-demo")

    assert onboarding["all_day"] is True
    assert onboarding_start == datetime(2026, 12, 6, 16, 0, tzinfo=UTC)  # 2026-12-07 00:00 in Manila
    assert us_demo_start == datetime(2026, 12, 4, 1, 0, tzinfo=UTC)  # 17:00 Los Angeles on 12-03


# --- the two lead journeys meet (the ticket's third acceptance criterion) ---


def test_an_email_and_a_booking_from_the_same_unknown_person_share_one_inquiry(
    calendar, db, job_run_id, mock_control, token_file, mock_url, mock_token_uri
):
    # The dataset's scripted Sunrise lead: an email arrives (change 1), later she books a demo (change 6).
    for _ in range(6):
        mock_control("scripted-changes/next")
    gmail = GmailClient.from_token_file(
        token_file, token_uri=mock_token_uri, api_root=f"{mock_url}/gmail/v1/users/me", sleep=lambda _s: None
    )
    sync_mailbox(gmail, db, SyncSettings(backfill_query="newer_than:30d"), job_run_id=job_run_id)

    sync(calendar, db, job_run_id)

    inquiries = query(
        db,
        """
        SELECT count(*), bool_or(origin_raw_message_id IS NOT NULL) FROM app.lead_inquiries
        WHERE source_channel = 'gmail' AND source_account_id = %s AND state = 'open'
          AND external_participant_id = 'grace.tan@sunrisefamilyhealth.example.test'
        """,
        MOCK_MAILBOX,
    )
    assert inquiries == [(1, True)]  # one inquiry, opened by her email; the booking joined it


# --- failures ---


def test_a_used_up_daily_quota_stops_the_run_and_leaves_no_cursor(calendar, db, job_run_id, mock_control):
    mock_control("faults", {"target": "calendar", "kind": "daily_quota", "times": 1})

    with pytest.raises(GoogleQuotaExhausted):
        sync(calendar, db, job_run_id)

    assert load_checkpoint(db, "google_calendar", MOCK_MAILBOX, "primary") is None


def test_an_expired_access_token_is_refreshed_transparently(calendar, db, job_run_id, mock_control):
    sync(calendar, db, job_run_id)
    mock_control("oauth/expire-access-tokens")

    assert sync(calendar, db, job_run_id)["mode"] == "incremental"


def test_revoked_consent_is_an_auth_error_that_needs_a_person(calendar, db, job_run_id, mock_control):
    mock_control("oauth/revoke")

    with pytest.raises(GoogleAuthError):
        sync(calendar, db, job_run_id)
