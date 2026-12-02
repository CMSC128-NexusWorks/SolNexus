"""Inquiries opened by an email or by a calendar booking (SNX-71, migration 0028), enforced in PostgreSQL.

SolTech's two lead journeys: an unknown person emails to ask for details, or books a demo through Calendly. Either
opens a "Clinic name unknown" inquiry; the same person doing both shares one inquiry, because a booking resolves
through the Gmail identity key of the same account.

Integration: needs SOLNEXUS_TEST_DATABASE_URL (a *_ingest_test database migrated to head). Bronze rows cannot be
deleted, so each test uses its own account; refused statements are rolled back.
"""

from __future__ import annotations

import json
import uuid

import pytest
from psycopg2 import errors

PROSPECT = "owner@bright-smile-dental.example.test"


@pytest.fixture
def account() -> str:
    return f"sales-{uuid.uuid4().hex[:10]}@soltech.example.test"


def store_message(db, account: str) -> str:
    """One synthetic inbound inquiry email in bronze; returns its raw_message_id."""
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO bronze.raw_messages (
                source_channel, source_account_id, source_message_id, direction, external_participant_id,
                raw_payload_bytes
            )
            VALUES ('gmail', %s, %s, 'inbound', %s, %s)
            RETURNING raw_message_id::text
            """,
            (account, f"msg-{uuid.uuid4().hex[:8]}", PROSPECT, b"Subject: Magkano po?\r\n\r\nDetails please."),
        )
        message_id = cur.fetchone()[0]
    db.commit()
    return message_id


def store_booking(db, account: str) -> str:
    """One synthetic Calendly booking version in bronze; returns its raw_calendar_event_id."""
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO bronze.raw_calendar_events (
                source_account_id, source_calendar_id, source_event_id, source_etag, event_status,
                external_participant_id, starts_at, ends_at, raw_payload
            )
            VALUES (%s, 'primary', %s, '"1"', 'confirmed', %s, '2026-12-10T02:00:00Z', '2026-12-10T02:30:00Z', %s)
            RETURNING raw_calendar_event_id::text
            """,
            (account, f"evt-{uuid.uuid4().hex[:8]}", PROSPECT, json.dumps({"status": "confirmed"})),
        )
        version_id = cur.fetchone()[0]
    db.commit()
    return version_id


def open_inquiry(db, account: str, message: str | None = None, booking: str | None = None) -> str:
    """Open an inquiry under the Gmail identity key, as the connector does; returns its inquiry_id."""
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO app.lead_inquiries (
                source_channel, source_account_id, external_participant_id,
                origin_raw_message_id, origin_raw_calendar_event_id
            )
            VALUES ('gmail', %s, %s, %s, %s)
            RETURNING inquiry_id::text
            """,
            (account, PROSPECT, message, booking),
        )
        inquiry_id = cur.fetchone()[0]
    db.commit()
    return inquiry_id


def test_a_booking_by_an_unknown_person_opens_an_inquiry(db, account):
    assert open_inquiry(db, account, booking=store_booking(db, account))


def test_an_email_inquiry_still_opens_one_as_before(db, account):
    assert open_inquiry(db, account, message=store_message(db, account))


def test_an_email_then_a_booking_from_the_same_person_share_one_inquiry(db, account):
    # Journey 2 then journey 1: they asked for details, then booked a demo. Same Gmail identity key, so the
    # booking joins the open inquiry instead of opening a second "Clinic name unknown" row.
    open_inquiry(db, account, message=store_message(db, account))

    with pytest.raises(errors.UniqueViolation) as exc_info:
        open_inquiry(db, account, booking=store_booking(db, account))
    db.rollback()

    assert exc_info.value.diag.constraint_name == "lead_inquiries_open_source_identity_key"


@pytest.mark.parametrize("origins", ["neither", "both"])
def test_an_inquiry_has_exactly_one_origin(db, account, origins):
    message = store_message(db, account) if origins == "both" else None
    booking = store_booking(db, account) if origins == "both" else None

    with pytest.raises(errors.CheckViolation) as exc_info:
        open_inquiry(db, account, message=message, booking=booking)
    db.rollback()

    assert exc_info.value.diag.constraint_name == "lead_inquiries_one_origin_check"


def test_the_origin_booking_must_be_stored_evidence(db, account):
    with pytest.raises(errors.ForeignKeyViolation) as exc_info:
        open_inquiry(db, account, booking=str(uuid.uuid4()))
    db.rollback()

    assert exc_info.value.diag.constraint_name == "lead_inquiries_origin_raw_calendar_event_id_fkey"


def test_one_booking_opens_at_most_one_inquiry(db, account):
    booking = store_booking(db, account)
    open_inquiry(db, account, booking=booking)
    # Close it, so the open-identity rule is out of the way and only the origin rule can refuse the second one.
    with db.cursor() as cur:
        cur.execute(
            # Versioned edit (migration 0005): every update must bump version, as the API's row editor does.
            "UPDATE app.lead_inquiries SET state = 'closed', closed_at = now(), version = version + 1 "
            "WHERE source_account_id = %s",
            (account,),
        )
    db.commit()

    with pytest.raises(errors.UniqueViolation) as exc_info:
        open_inquiry(db, account, booking=booking)
    db.rollback()

    assert exc_info.value.diag.constraint_name == "lead_inquiries_origin_raw_calendar_event_id_key"
