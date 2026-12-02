"""The calendar store against a real PostgreSQL (services.calendar_store, SNX-72).

Integration: needs SOLNEXUS_TEST_DATABASE_URL (a *_ingest_test database migrated to head). Versions are built by the
real parser from events in Google's wire shape, with synthetic people (example.test). Bronze is append-only, so each
test uses its own account and invitee instead of cleaning up.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Any

import pytest

from services.calendar_parsing import (
    CalendarEventUnusable,
    CalendarEventVersion,
    parse_calendar_event,
    quarantine_record,
)
from services.calendar_store import store_calendar_page
from services.checkpoints import Checkpoint, load_checkpoint
from tests.integration.conftest import STAFF_USER_ID

INTERNAL = frozenset({"soltech.example.test"})


@pytest.fixture
def people() -> dict[str, str]:
    """An account and an invitee no other test uses."""
    tag = uuid.uuid4().hex[:10]
    return {"account": f"sales-{tag}@soltech.example.test", "invitee": f"owner-{tag}@clinic.example.test"}


def event(people: dict[str, str], event_id: str = "evt-demo", etag: str = '"1"', **changes) -> dict[str, Any]:
    """A Calendly-style booking in Google's wire shape."""
    body = {
        "kind": "calendar#event",
        "id": event_id,
        "etag": etag,
        "status": "confirmed",
        "updated": "2026-12-01T02:00:00Z",
        "summary": "30 Minute Meeting",
        "organizer": {"email": people["account"]},
        "attendees": [
            {"email": people["account"], "organizer": True, "responseStatus": "accepted"},
            {"email": people["invitee"], "responseStatus": "accepted"},
        ],
        "start": {"dateTime": "2026-12-10T10:00:00+08:00", "timeZone": "Asia/Manila"},
        "end": {"dateTime": "2026-12-10T10:30:00+08:00", "timeZone": "Asia/Manila"},
    }
    return {**body, **changes}


def version(people: dict[str, str], **changes) -> CalendarEventVersion:
    return parse_calendar_event(event(people, **changes), people["account"], "primary", "Asia/Manila", INTERNAL)


def cancellation(event_id: str = "evt-demo", etag: str = '"3"') -> dict[str, Any]:
    """Google's minimal cancelled form: ID and status (and here an etag), nothing else."""
    return {"kind": "calendar#event", "id": event_id, "etag": etag, "status": "cancelled"}


def store(db, *items, checkpoint: Checkpoint | None = None):
    return store_calendar_page(db, items, job_run_id="scan:test", checkpoint=checkpoint)


def query(db, sql: str, *params) -> list[tuple]:
    with db.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall()
    db.commit()
    return rows


def versions_of(db, people, event_id: str = "evt-demo") -> int:
    return query(
        db,
        "SELECT count(*) FROM bronze.raw_calendar_events WHERE source_account_id = %s AND source_event_id = %s",
        people["account"],
        event_id,
    )[0][0]


def resolution_of(db, people, event_id: str = "evt-demo") -> tuple | None:
    rows = query(
        db,
        """
        SELECT r.resolution_status, r.review_reason, r.clinic_id::text, b.external_participant_id,
               (SELECT count(*) FROM app.calendar_event_resolution_events e
                 WHERE e.source_account_id = r.source_account_id AND e.source_event_id = r.source_event_id)
        FROM app.calendar_event_resolutions r
        JOIN bronze.raw_calendar_events b ON b.raw_calendar_event_id = r.basis_raw_calendar_event_id
        WHERE r.source_account_id = %s AND r.source_event_id = %s
        """,
        people["account"],
        event_id,
    )
    return rows[0] if rows else None


def open_inquiries(db, people) -> list[tuple]:
    return query(
        db,
        """
        SELECT origin_raw_message_id IS NOT NULL, origin_raw_calendar_event_id IS NOT NULL
        FROM app.lead_inquiries
        WHERE source_channel = 'gmail' AND source_account_id = %s AND external_participant_id = %s AND state = 'open'
        """,
        people["account"],
        people["invitee"],
    )


def confirm_identity(db, people) -> str:
    """Staff confirmed this invitee's email as a clinic (the Gmail identity key); returns the clinic_id."""
    clinic_id = query(
        db,
        "INSERT INTO app.clinics (clinic_name, origin) VALUES ('Bright Smile Dental', 'manual') "
        "RETURNING clinic_id::text",
    )[0][0]
    query(
        db,
        """
        INSERT INTO app.clinic_source_identities
            (source_channel, source_account_id, external_participant_id, clinic_id, confirmed_by)
        VALUES ('gmail', %s, %s, %s, %s) RETURNING mapping_id
        """,
        people["account"],
        people["invitee"],
        clinic_id,
        STAFF_USER_ID,
    )
    return clinic_id


# --- the ticket's acceptance scenarios ---


def test_create_reschedule_and_cancel_give_three_versions_and_one_resolution(db, people):
    created = store(db, version(people, etag='"1"'))
    moved = store(
        db,
        version(
            people,
            etag='"2"',
            start={"dateTime": "2026-12-11T15:00:00+08:00"},
            end={"dateTime": "2026-12-11T15:30:00+08:00"},
        ),
    )
    cancelled = store(db, parse_calendar_event(cancellation(), people["account"], "primary", "Asia/Manila", INTERNAL))

    assert (created["inserted"], moved["inserted"], cancelled["inserted"]) == (1, 1, 1)
    assert versions_of(db, people) == 3
    # One decision, made on the first version: neither the reschedule nor the cancellation re-resolved it.
    assert resolution_of(db, people) == ("needs_review", "no_match", None, people["invitee"], 1)


def test_a_replayed_page_stores_nothing_new(db, people):
    first = store(db, version(people))
    replay = store(db, version(people))

    assert first["inserted"] == 1 and replay == {"already_stored": 1}
    assert versions_of(db, people) == 1 and resolution_of(db, people)[4] == 1  # still one audit event


def test_an_email_inquiry_and_a_booking_from_the_same_person_share_one_inquiry(db, people):
    # Journey 2 then journey 1: the person emailed first (an open inquiry from that message), then booked.
    message_id = query(
        db,
        """
        INSERT INTO bronze.raw_messages (source_channel, source_account_id, source_message_id, direction,
                                         external_participant_id, raw_payload_bytes)
        VALUES ('gmail', %s, %s, 'inbound', %s, 'Subject: Magkano po?') RETURNING raw_message_id
        """,
        people["account"],
        f"msg-{uuid.uuid4().hex[:8]}",
        people["invitee"],
    )[0][0]
    query(
        db,
        """
        INSERT INTO app.lead_inquiries (source_channel, source_account_id, external_participant_id,
                                        origin_raw_message_id, email)
        VALUES ('gmail', %s, %s, %s, %s) RETURNING inquiry_id
        """,
        people["account"],
        people["invitee"],
        message_id,
        people["invitee"],
    )

    counts = store(db, version(people))

    assert counts["inquiries_opened"] == 0
    assert open_inquiries(db, people) == [(True, False)]  # one inquiry: the email's


# --- selection ---


def test_a_booking_from_an_unknown_invitee_opens_a_booking_inquiry(db, people):
    counts = store(db, version(people))

    assert counts == {"inserted": 1, "inquiries_opened": 1}
    assert open_inquiries(db, people) == [(False, True)]  # origin: the calendar event


def test_internal_events_are_not_stored(db, people):
    internal = version(people, attendees=[{"email": people["account"]}, {"email": "dev@soltech.example.test"}])

    assert store(db, internal) == {"skipped_not_selected": 1}
    assert versions_of(db, people) == 0


def test_a_cancellation_of_an_event_never_stored_is_skipped(db, people):
    never_stored = parse_calendar_event(
        cancellation("evt-unknown"), people["account"], "primary", "Asia/Manila", INTERNAL
    )

    assert store(db, never_stored) == {"skipped_not_selected": 1}


# --- resolution ---


def test_a_booking_by_a_confirmed_person_is_linked_without_an_inquiry(db, people):
    clinic_id = confirm_identity(db, people)

    counts = store(db, version(people))

    assert "inquiries_opened" not in counts
    assert resolution_of(db, people)[:3] == ("linked", None, clinic_id)


def test_a_later_version_naming_a_different_invitee_is_resolved_again(db, people):
    store(db, version(people, etag='"1"'))
    other = f"manager-{uuid.uuid4().hex[:8]}@clinic.example.test"
    attendees = [{"email": people["account"], "organizer": True}, {"email": other}]

    counts = store(db, version(people, etag='"2"', attendees=attendees))

    assert counts["re_resolved"] == 1
    status, reason, _, basis_participant, events = resolution_of(db, people)
    assert (status, reason, basis_participant, events) == ("needs_review", "no_match", other, 2)


def test_a_live_version_without_an_invitee_keeps_the_events_link(db, people):
    # The organizer removed every external attendee: Google sends a confirmed version naming nobody. It is stored
    # (the event is already in bronze) but must not unlink the booking, nor make the invitee look new next time.
    clinic_id = confirm_identity(db, people)
    store(db, version(people, etag='"1"'))
    only_staff = [{"email": people["account"], "organizer": True}]

    emptied = store(db, version(people, etag='"2"', attendees=only_staff))
    restored = store(db, version(people, etag='"3"'))

    assert "re_resolved" not in emptied and "re_resolved" not in restored
    status, _, clinic, basis_participant, events = resolution_of(db, people)
    assert (status, clinic, basis_participant, events) == ("linked", clinic_id, people["invitee"], 1)
    assert versions_of(db, people) == 3


def test_a_staff_decision_is_not_overwritten_by_a_later_version(db, people):
    store(db, version(people, etag='"1"'))
    query(
        db,
        """
        UPDATE app.calendar_event_resolutions SET resolved_by = %s, resolved_at = now()
        WHERE source_account_id = %s AND source_event_id = 'evt-demo' RETURNING 1
        """,
        STAFF_USER_ID,
        people["account"],
    )
    attendees = [{"email": people["account"], "organizer": True}, {"email": "someone.else@clinic.example.test"}]

    counts = store(db, version(people, etag='"2"', attendees=attendees))

    assert "re_resolved" not in counts and resolution_of(db, people)[3] == people["invitee"]


# --- quarantine and the cursor ---


def test_a_version_postgres_rejects_is_quarantined_and_the_page_goes_on(db, people):
    good = version(people, event_id="evt-good")
    broken = version(people, event_id="evt-broken")
    # Bypass the parser's own check: an end before the start reaches PostgreSQL's CHECK constraint.
    broken = CalendarEventVersion(**{**broken.__dict__, "ends_at": datetime(2026, 12, 1, tzinfo=UTC)})

    counts = store(db, broken, good)

    assert counts["quarantined"] == 1 and counts["inserted"] == 1
    reasons = query(
        db,
        "SELECT reason FROM bronze.quarantined_calendar_events WHERE source_account_id = %s",
        people["account"],
    )
    assert reasons == [("db_rejected:CheckViolation",)]


def test_a_parser_quarantine_record_is_stored_once(db, people):
    unusable = event(people, event_id="evt-no-etag", etag=None)
    record = quarantine_record(unusable, people["account"], "primary", CalendarEventUnusable("event without an etag"))

    store(db, record)
    store(db, record)  # every resync meets it again

    rows = query(
        db,
        "SELECT reason, source_etag FROM bronze.quarantined_calendar_events WHERE source_account_id = %s",
        people["account"],
    )
    assert rows == [("parse_error:CalendarEventUnusable", None)]


def test_the_sync_token_is_saved_with_the_last_page(db, people):
    checkpoint = Checkpoint("google_calendar", people["account"], "sync-token-1", source_scope="primary")

    store(db, version(people), checkpoint=checkpoint)

    assert load_checkpoint(db, "google_calendar", people["account"], "primary") == "sync-token-1"
