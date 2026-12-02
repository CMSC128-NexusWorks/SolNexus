"""Per-event calendar resolution and its audit enforce their rules in PostgreSQL itself (SNX-71, migration 0027).

Integration: needs SOLNEXUS_TEST_DATABASE_URL (a *_ingest_test database migrated to head). The audit table is
append-only and references the resolutions and bronze, so rows stay behind: each test uses its own account.
Statements that must be refused run in a transaction that is rolled back.
"""

from __future__ import annotations

import json
import uuid

import pytest
from psycopg2 import errors

from tests.integration.conftest import STAFF_USER_ID


@pytest.fixture
def account() -> str:
    return f"sales-{uuid.uuid4().hex[:10]}@soltech.example.test"


def store_version(db, account: str, event_id: str = "evt-demo-001", etag: str = '"1"', attendee: str | None = None):
    """Store one synthetic event version in bronze; returns its raw_calendar_event_id."""
    with db.cursor() as cur:
        cur.execute(
            """
            INSERT INTO bronze.raw_calendar_events (
                source_account_id, source_calendar_id, source_event_id, source_etag, event_status,
                external_participant_id, starts_at, ends_at, raw_payload
            )
            VALUES (%s, 'primary', %s, %s, 'confirmed', %s, '2026-12-10T02:00:00Z', '2026-12-10T02:30:00Z', %s)
            RETURNING raw_calendar_event_id::text
            """,
            (
                account,
                event_id,
                etag,
                attendee or "owner@bright-smile-dental.example.test",
                json.dumps({"id": event_id, "status": "confirmed"}),
            ),
        )
        version_id = cur.fetchone()[0]
    db.commit()
    return version_id


def a_clinic(db) -> str:
    with db.cursor() as cur:
        cur.execute(
            "INSERT INTO app.clinics (clinic_name, origin) VALUES ('Bright Smile Dental', 'manual') "
            "RETURNING clinic_id::text"
        )
        clinic_id = cur.fetchone()[0]
    db.commit()
    return clinic_id


def resolve(db, account: str, basis: str, event_id: str = "evt-demo-001", **columns) -> None:
    """Insert the event's resolution (needs_review / no_match unless overridden) and commit."""
    values = {
        "source_account_id": account,
        "source_calendar_id": "primary",
        "source_event_id": event_id,
        "basis_raw_calendar_event_id": basis,
        "resolution_status": "needs_review",
        "review_reason": "no_match",
        **columns,
    }
    names = ", ".join(values)
    with db.cursor() as cur:
        cur.execute(
            f"INSERT INTO app.calendar_event_resolutions ({names}) VALUES ({', '.join(['%s'] * len(values))})",
            list(values.values()),
        )
    db.commit()


def record_event(db, account: str, new_basis: str, event_id: str = "evt-demo-001", **columns) -> None:
    """Insert one audit event for the resolution (a first resolution by a system job unless overridden)."""
    values = {
        "source_account_id": account,
        "source_calendar_id": "primary",
        "source_event_id": event_id,
        "new_basis_raw_calendar_event_id": new_basis,
        "new_status": "needs_review",
        "reason": "no_match",
        "job_run_id": "scan:test",
        **columns,
    }
    names = ", ".join(values)
    with db.cursor() as cur:
        cur.execute(
            f"INSERT INTO app.calendar_event_resolution_events ({names}) VALUES ({', '.join(['%s'] * len(values))})",
            list(values.values()),
        )
    db.commit()


# --- app.calendar_event_resolutions ---


def test_a_resolution_is_based_on_a_version_of_its_own_event(db, account):
    version = store_version(db, account)

    resolve(db, account, version)  # no error: the basis belongs to this event


def test_a_basis_from_another_event_is_refused(db, account):
    other_event_version = store_version(db, account, event_id="evt-other-002")

    with pytest.raises(errors.ForeignKeyViolation) as exc_info:
        resolve(db, account, other_event_version, event_id="evt-demo-001")
    db.rollback()

    assert exc_info.value.diag.constraint_name == "calendar_event_resolutions_basis_fkey"


def test_one_resolution_per_event_however_many_versions(db, account):
    first = store_version(db, account, etag='"1"')
    store_version(db, account, etag='"2"')  # rescheduled: a second version of the same event
    resolve(db, account, first)

    with pytest.raises(errors.UniqueViolation):
        resolve(db, account, first)
    db.rollback()


def test_a_linked_resolution_names_its_clinic(db, account):
    resolve(
        db,
        account,
        store_version(db, account),
        resolution_status="linked",
        review_reason=None,
        clinic_id=a_clinic(db),
    )


@pytest.mark.parametrize(
    ("columns", "constraint"),
    [
        ({"resolution_status": "linked", "review_reason": None}, "calendar_event_resolutions_outcome_check"),
        ({"review_reason": None}, "calendar_event_resolutions_outcome_check"),
        ({"review_reason": "guessed_from_name"}, "calendar_event_resolutions_review_reason_check"),
        # An unknown status also breaks the outcome rule; PostgreSQL reports whichever check it evaluates first.
        (
            {"resolution_status": "maybe"},
            ("calendar_event_resolutions_status_check", "calendar_event_resolutions_outcome_check"),
        ),
        ({"resolved_by": STAFF_USER_ID}, "calendar_event_resolutions_resolved_check"),  # staff without a time
    ],
)
def test_inconsistent_resolutions_are_refused(db, account, columns, constraint):
    version = store_version(db, account)

    with pytest.raises(errors.CheckViolation) as exc_info:
        resolve(db, account, version, **columns)
    db.rollback()

    expected = constraint if isinstance(constraint, tuple) else (constraint,)
    assert exc_info.value.diag.constraint_name in expected


# --- app.calendar_event_resolution_events ---


def test_the_first_resolution_and_a_re_resolution_under_a_new_attendee_are_both_recorded(db, account):
    first = store_version(db, account, etag='"1"')
    new_attendee = store_version(db, account, etag='"2"', attendee="manager@bright-smile-dental.example.test")
    resolve(db, account, first)

    record_event(db, account, first)  # first resolution: no old values
    # The attendee changed, the outcome did not: still worth recording, because the basis moved.
    record_event(
        db,
        account,
        new_attendee,
        old_basis_raw_calendar_event_id=first,
        old_status="needs_review",
        reason="external_attendee_changed",
    )


def test_an_unchanged_re_evaluation_records_nothing(db, account):
    version = store_version(db, account)
    resolve(db, account, version)

    with pytest.raises(errors.CheckViolation) as exc_info:
        record_event(db, account, version, old_basis_raw_calendar_event_id=version, old_status="needs_review")
    db.rollback()

    assert exc_info.value.diag.constraint_name == "calendar_event_resolution_events_changed_check"


@pytest.mark.parametrize(
    "actor",
    [{"job_run_id": None}, {"changed_by": STAFF_USER_ID}],  # nobody, or a staff user and a job at once
)
def test_each_change_has_exactly_one_actor(db, account, actor):
    version = store_version(db, account)
    resolve(db, account, version)

    with pytest.raises(errors.CheckViolation) as exc_info:
        record_event(db, account, version, **actor)
    db.rollback()

    assert exc_info.value.diag.constraint_name == "calendar_event_resolution_events_actor_check"


def test_an_audit_basis_must_belong_to_the_same_event(db, account):
    version = store_version(db, account)
    other_event_version = store_version(db, account, event_id="evt-other-002")
    resolve(db, account, version)

    with pytest.raises(errors.ForeignKeyViolation) as exc_info:
        record_event(db, account, other_event_version)
    db.rollback()

    assert exc_info.value.diag.constraint_name == "calendar_event_resolution_events_new_basis_fkey"


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.calendar_event_resolution_events SET reason = 'edited' WHERE source_account_id = %s",
        "DELETE FROM app.calendar_event_resolution_events WHERE source_account_id = %s",
        "TRUNCATE app.calendar_event_resolution_events",
    ],
)
def test_the_audit_cannot_be_changed_deleted_or_truncated(db, account, statement):
    version = store_version(db, account)
    resolve(db, account, version)
    record_event(db, account, version)

    with pytest.raises(errors.RestrictViolation, match="append-only"), db.cursor() as cur:
        cur.execute(statement, (account,) if "%s" in statement else None)
    db.rollback()
