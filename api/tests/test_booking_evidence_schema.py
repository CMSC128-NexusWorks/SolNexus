"""Migration 0032 (SNX-74): booking evidence on audit events and the calendar phase of replay jobs.

The rules live in PostgreSQL itself, so these tests write rows directly and expect the database to refuse the bad
ones. Each test runs in a transaction that is rolled back, so the append-only audit table keeps nothing.
"""

from uuid import uuid4

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError

from app.db import engine


@pytest.fixture
def conn():
    with engine.connect() as connection:
        transaction = connection.begin()
        yield connection
        transaction.rollback()


def clinic(conn) -> str:
    return str(
        conn.execute(
            text("INSERT INTO app.clinics (clinic_name, origin) VALUES ('Schema Test Clinic', 'manual') RETURNING clinic_id")
        ).scalar_one()
    )


def name_event(conn, staff, **evidence):
    """A clinic-name audit event with the given evidence columns."""
    conn.execute(
        text(
            """INSERT INTO app.clinic_field_events
               (clinic_id, field_name, old_value, new_value, changed_by, reason,
                evidence_message_ids, evidence_calendar_event_ids)
               VALUES (:clinic, 'clinic_name', 'null'::jsonb, '"Schema Test Clinic"'::jsonb, :actor, 'reviewed',
                       :messages, :bookings)"""
        ),
        dict(
            clinic=clinic(conn),
            actor=staff["user_id"],
            messages=evidence.get("messages"),
            bookings=evidence.get("bookings"),
        ),
    )


def test_a_name_confirmation_may_cite_a_booking_as_its_evidence(conn, staff):
    name_event(conn, staff, bookings=[uuid4()])

    stored = conn.execute(
        text("SELECT cardinality(evidence_calendar_event_ids) FROM app.clinic_field_events")
    ).scalar_one()
    assert stored == 1


def test_a_confirmation_rests_on_one_kind_of_evidence_only(conn, staff):
    with pytest.raises(IntegrityError, match="clinic_field_events_one_evidence_kind_check"):
        name_event(conn, staff, messages=[uuid4(), uuid4()], bookings=[uuid4()])


def replay_job(conn, staff, **columns):
    mapping = conn.execute(
        text(
            """INSERT INTO app.clinic_source_identities
               (source_channel, source_account_id, external_participant_id, clinic_id, confirmed_by, reason)
               VALUES ('gmail', 'synthetic-mailbox', :participant, :clinic, :actor, 'reviewed')
               RETURNING mapping_id"""
        ),
        dict(participant=f"{uuid4().hex[:8]}@example.test", clinic=clinic(conn), actor=staff["user_id"]),
    ).scalar_one()
    names = ", ".join(["mapping_id", "changed_by", *columns])
    values = ", ".join([":mapping_id", ":changed_by", *(f":{name}" for name in columns)])
    return conn.execute(
        text(f"INSERT INTO app.identity_replay_jobs ({names}) VALUES ({values}) RETURNING phase"),
        dict(columns, mapping_id=mapping, changed_by=staff["user_id"]),
    ).scalar_one()


def test_a_new_replay_job_starts_with_the_messages_phase(conn, staff):
    assert replay_job(conn, staff) == "messages"


def test_a_replay_job_in_its_calendar_phase_keeps_a_calendar_event_cursor(conn, staff):
    phase = replay_job(conn, staff, phase="calendar", after_calendar_id="primary", after_event_id="evt-1")

    assert phase == "calendar"


@pytest.mark.parametrize(
    ("columns", "constraint"),
    [
        ({"phase": "bookings"}, "identity_replay_jobs_phase_check"),
        ({"phase": "calendar", "after_calendar_id": "primary"}, "identity_replay_jobs_calendar_cursor_check"),
        ({"phase": "calendar", "after_event_id": "evt-1"}, "identity_replay_jobs_calendar_cursor_check"),
    ],
)
def test_a_replay_job_refuses_an_unknown_phase_or_half_a_cursor(conn, staff, columns, constraint):
    with pytest.raises(IntegrityError, match=constraint):
        replay_job(conn, staff, **columns)
