"""The calendar evidence tables enforce their rules in PostgreSQL itself (SNX-71), whatever the connector does.

Integration: needs SOLNEXUS_TEST_DATABASE_URL (a *_ingest_test database migrated to head). Bronze is append-only, so
rows cannot be deleted afterwards: each test uses its own account and calendar instead. Statements that must be
refused run inside a transaction that is rolled back, so even a broken guard could not damage the shared database.
"""

from __future__ import annotations

import json
import uuid

import psycopg2
import pytest
from psycopg2 import errors


@pytest.fixture
def account() -> str:
    """An account no other test uses (canonical lowercase, as the connector stores it)."""
    return f"sales-{uuid.uuid4().hex[:10]}@soltech.example.test"


def event_version(account: str, **changes) -> dict:
    """One synthetic event version: a Calendly booking with one external attendee."""
    version = {
        "source_account_id": account,
        "source_calendar_id": "primary",
        "source_event_id": "evt-demo-001",
        "source_etag": '"3423000000000000"',
        "source_updated_at": "2026-11-20T02:00:00Z",
        "event_status": "confirmed",
        "external_participant_id": "owner@bright-smile-dental.example.test",
        "starts_at": "2026-11-27T02:00:00Z",
        "ends_at": "2026-11-27T02:30:00Z",
        "event_timezone": "Asia/Manila",
        "raw_payload": json.dumps({"kind": "calendar#event", "id": "evt-demo-001", "status": "confirmed"}),
        "parsed_payload": json.dumps({"title": "SolTech EMR demo", "all_day": False}),
    }
    return {**version, **changes}


def insert_version(db, version: dict) -> int:
    """Insert as the connector will (ON CONFLICT DO NOTHING) and commit; returns how many rows were stored."""
    names = ", ".join(version)
    placeholders = ", ".join(["%s"] * len(version))
    with db.cursor() as cur:
        cur.execute(
            f"""
            INSERT INTO bronze.raw_calendar_events ({names}) VALUES ({placeholders})
            ON CONFLICT ON CONSTRAINT raw_calendar_events_version_key DO NOTHING
            """,
            list(version.values()),
        )
        stored = cur.rowcount
    db.commit()
    return stored


def stored_versions(db, account: str) -> int:
    with db.cursor() as cur:
        cur.execute("SELECT count(*) FROM bronze.raw_calendar_events WHERE source_account_id = %s", (account,))
        count = cur.fetchone()[0]
    db.commit()
    return count


def test_a_replayed_version_stores_nothing_and_a_new_etag_stores_a_new_version(db, account):
    first = insert_version(db, event_version(account))
    replay = insert_version(db, event_version(account))  # a retried page returns the same version
    moved = insert_version(
        db,
        event_version(
            account,
            source_etag='"3423000000000001"',
            starts_at="2026-11-28T02:00:00Z",
            ends_at="2026-11-28T02:30:00Z",
            source_updated_at="2026-11-21T02:00:00Z",
        ),
    )

    assert (first, replay, moved) == (1, 0, 1)
    assert stored_versions(db, account) == 2  # both versions kept: the reschedule is evidence too


def test_a_cancellation_in_googles_minimal_form_is_stored_as_one_more_version(db, account):
    insert_version(db, event_version(account))
    # Google guarantees only id and status on a cancelled event; times and attendees are left out.
    cancelled = event_version(
        account,
        source_etag='"3423000000000002"',
        event_status="cancelled",
        source_updated_at=None,
        external_participant_id=None,
        starts_at=None,
        ends_at=None,
        event_timezone=None,
        parsed_payload=None,
        raw_payload=json.dumps({"kind": "calendar#event", "id": "evt-demo-001", "status": "cancelled"}),
    )

    assert insert_version(db, cancelled) == 1
    assert stored_versions(db, account) == 2


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE bronze.raw_calendar_events SET event_status = 'cancelled' WHERE source_account_id = %s",
        "DELETE FROM bronze.raw_calendar_events WHERE source_account_id = %s",
        "TRUNCATE bronze.raw_calendar_events",
    ],
)
def test_stored_versions_cannot_be_changed_deleted_or_truncated(db, account, statement):
    insert_version(db, event_version(account))

    # UPDATE and DELETE hit the append-only trigger. TRUNCATE is refused even earlier once app tables reference
    # bronze by foreign key (migration 0027): PostgreSQL will not truncate a referenced table. Either way, refused.
    refusals = (errors.RestrictViolation, errors.FeatureNotSupported)
    with pytest.raises(refusals), db.cursor() as cur:
        cur.execute(statement, (account,) if "%s" in statement else None)
    db.rollback()

    assert stored_versions(db, account) == 1


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"source_channel": "gmail"}, "raw_calendar_events_source_channel_check"),
        ({"event_status": "deleted"}, "raw_calendar_events_status_check"),
        ({"source_event_id": "  "}, "raw_calendar_events_source_ids_check"),
        ({"source_etag": ""}, "raw_calendar_events_source_ids_check"),
        ({"external_participant_id": ""}, "raw_calendar_events_participant_check"),
        (
            {"external_participant_id": "Owner@Bright-Smile-Dental.example.test"},
            "raw_calendar_events_participant_check",
        ),
        ({"starts_at": None, "ends_at": None}, "raw_calendar_events_start_check"),  # a live event needs a start
        ({"ends_at": "2026-11-27T01:00:00Z"}, "raw_calendar_events_span_check"),
        ({"raw_payload": json.dumps(["not", "an", "event"])}, "raw_calendar_events_raw_payload_check"),
        ({"parsed_payload": json.dumps("text")}, "raw_calendar_events_parsed_payload_check"),
    ],
)
def test_malformed_versions_are_refused(db, account, changes, constraint):
    with pytest.raises(errors.CheckViolation) as exc_info:
        insert_version(db, event_version(account, **changes))
    db.rollback()

    assert exc_info.value.diag.constraint_name == constraint


def test_a_mixed_case_account_is_refused(db):
    # Upper case would never match the canonical address in app.clinic_source_identities.
    with pytest.raises(errors.CheckViolation) as exc_info:
        insert_version(db, event_version(f"Sales-{uuid.uuid4().hex[:8]}@SolTech.example.test"))
    db.rollback()

    assert exc_info.value.diag.constraint_name == "raw_calendar_events_account_canonical_check"


def test_event_ids_are_scoped_to_their_calendar_and_account(db, account):
    other_account = f"other-{uuid.uuid4().hex[:10]}@soltech.example.test"

    stored = [
        insert_version(db, event_version(account)),
        insert_version(db, event_version(account, source_calendar_id="bookings@group.calendar.google.com")),
        insert_version(db, event_version(other_account)),  # same event ID and etag, different account
    ]

    assert stored == [1, 1, 1]


def test_not_null_columns_are_required(db, account):
    with pytest.raises(psycopg2.errors.NotNullViolation):
        insert_version(db, event_version(account, source_etag=None))
    db.rollback()


# --- bronze.quarantined_calendar_events (migration 0026) ---


def quarantine(account: str, **changes) -> dict:
    """One quarantine record, as the connector will write it for a version it could not store."""
    record = {
        "source_account_id": account,
        "source_calendar_id": "primary",
        "source_event_id": "evt-broken-001",
        "source_etag": '"3423000000000009"',
        "reason": "parse_error:KeyError",
        "payload": json.dumps({"kind": "calendar#event", "id": "evt-broken-001", "status": "confirmed"}),
        "job_run_id": "scan:test",
    }
    return {**record, **changes}


def insert_quarantine(db, record: dict) -> int:
    """Insert as the connector will (ON CONFLICT DO NOTHING) and commit; returns how many rows were stored."""
    names = ", ".join(record)
    placeholders = ", ".join(["%s"] * len(record))
    with db.cursor() as cur:
        cur.execute(
            f"""
            INSERT INTO bronze.quarantined_calendar_events ({names}) VALUES ({placeholders})
            ON CONFLICT ON CONSTRAINT quarantined_calendar_events_source_key DO NOTHING
            """,
            list(record.values()),
        )
        stored = cur.rowcount
    db.commit()
    return stored


def quarantined(db, account: str) -> int:
    with db.cursor() as cur:
        cur.execute("SELECT count(*) FROM bronze.quarantined_calendar_events WHERE source_account_id = %s", (account,))
        count = cur.fetchone()[0]
    db.commit()
    return count


def test_a_resync_meeting_the_same_bad_version_keeps_only_the_first_record(db, account):
    first = insert_quarantine(db, quarantine(account))
    again = insert_quarantine(db, quarantine(account, reason="parse_error:ValueError", job_run_id="scan:next"))

    assert (first, again) == (1, 0)
    assert quarantined(db, account) == 1


def test_etagless_copies_of_one_event_collide_instead_of_piling_up(db, account):
    # A cancellation Google sent without an etag cannot enter raw_calendar_events; every resync meets it again.
    stored = [
        insert_quarantine(db, quarantine(account, source_etag=None, reason="parse_error:MissingEtag")) for _ in range(3)
    ]

    assert stored == [1, 0, 0]  # NULLS NOT DISTINCT: NULL etags count as the same version


def test_a_new_version_of_a_quarantined_event_is_recorded_separately(db, account):
    insert_quarantine(db, quarantine(account))

    assert insert_quarantine(db, quarantine(account, source_etag='"3423000000000010"')) == 1
    assert quarantined(db, account) == 2


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE bronze.quarantined_calendar_events SET reason = 'fixed' WHERE source_account_id = %s",
        "DELETE FROM bronze.quarantined_calendar_events WHERE source_account_id = %s",
        "TRUNCATE bronze.quarantined_calendar_events",
    ],
)
def test_quarantine_records_cannot_be_changed_deleted_or_truncated(db, account, statement):
    insert_quarantine(db, quarantine(account))

    with pytest.raises(errors.RestrictViolation, match="append-only"), db.cursor() as cur:
        cur.execute(statement, (account,) if "%s" in statement else None)
    db.rollback()

    assert quarantined(db, account) == 1


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"source_channel": "gmail"}, "quarantined_calendar_events_source_channel_check"),
        ({"source_event_id": " "}, "quarantined_calendar_events_source_ids_check"),
        ({"reason": ""}, "quarantined_calendar_events_reason_check"),
        ({"payload": json.dumps(["not", "an", "event"])}, "quarantined_calendar_events_payload_check"),
    ],
)
def test_malformed_quarantine_records_are_refused(db, account, changes, constraint):
    with pytest.raises(errors.CheckViolation) as exc_info:
        insert_quarantine(db, quarantine(account, **changes))
    db.rollback()

    assert exc_info.value.diag.constraint_name == constraint


def test_a_mixed_case_account_is_refused_in_quarantine_too(db):
    with pytest.raises(errors.CheckViolation) as exc_info:
        insert_quarantine(db, quarantine(f"Sales-{uuid.uuid4().hex[:8]}@SolTech.example.test"))
    db.rollback()

    assert exc_info.value.diag.constraint_name == "quarantined_calendar_events_account_canonical_check"
