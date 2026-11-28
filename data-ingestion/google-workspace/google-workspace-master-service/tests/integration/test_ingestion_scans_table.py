"""app.ingestion_scans enforces its rules in PostgreSQL itself (migration 0024), whatever the master's code does.

Integration: needs SOLNEXUS_TEST_DATABASE_URL (a *_ingest_test database migrated to head). Each test uses its own
account and deletes its rows afterwards; unlike bronze, this table is not append-only.
"""

from __future__ import annotations

import uuid

import psycopg2
import pytest
from psycopg2 import errors


@pytest.fixture
def account(db) -> str:
    """An account no other test uses, removed with its scans after the test."""
    address = f"scan-{uuid.uuid4().hex[:10]}@soltech.example.test"
    yield address
    db.rollback()
    with db.cursor() as cur:
        cur.execute("DELETE FROM app.ingestion_scans WHERE source_account_id = %s", (address,))
    db.commit()


def insert_scan(db, account: str, source: str = "gmail", status: str = "queued", **columns) -> str:
    """Insert one scan row and commit; returns its scan_id. Extra columns are passed straight through."""
    values = {"source": source, "source_account_id": account, "status": status, "requested_by": "test", **columns}
    names = ", ".join(values)
    placeholders = ", ".join(["%s"] * len(values))
    with db.cursor() as cur:
        cur.execute(
            f"INSERT INTO app.ingestion_scans ({names}) VALUES ({placeholders}) RETURNING scan_id::text",
            list(values.values()),
        )
        scan_id = cur.fetchone()[0]
    db.commit()
    return scan_id


def test_a_second_active_scan_for_the_same_source_and_account_is_refused(db, account):
    insert_scan(db, account, status="queued")

    with pytest.raises(errors.UniqueViolation) as exc_info:
        insert_scan(db, account, status="running", started_at="2026-11-28T00:00:00Z")

    assert exc_info.value.diag.constraint_name == "ingestion_scans_one_active_per_account"


def test_other_sources_and_finished_scans_do_not_block_a_new_one(db, account):
    insert_scan(db, account, status="succeeded", started_at="2026-11-28T00:00:00Z", finished_at="2026-11-28T00:05:00Z")
    insert_scan(db, account, status="failed", finished_at="2026-11-28T01:00:00Z", error_code="quota_exhausted")
    insert_scan(db, account, source="google_calendar")  # a different source may run at the same time

    insert_scan(db, account)  # so a new Gmail scan is still allowed


@pytest.mark.parametrize(
    ("columns", "constraint"),
    [
        ({"status": "failed", "finished_at": "2026-11-28T01:00:00Z"}, "ingestion_scans_failed_has_error_check"),
        ({"status": "succeeded", "started_at": "2026-11-28T00:00:00Z"}, "ingestion_scans_finished_check"),
        ({"status": "running"}, "ingestion_scans_started_check"),
        ({"status": "queued", "error_code": "internal_error"}, "ingestion_scans_failed_has_error_check"),
        ({"status": "paused"}, "ingestion_scans_status_check"),
        ({"mode": "partial"}, "ingestion_scans_mode_check"),
        (
            {"error_code": "it_broke", "status": "failed", "finished_at": "2026-11-28T01:00:00Z"},
            "ingestion_scans_error_code_check",
        ),
    ],
)
def test_inconsistent_rows_are_refused_by_check_constraints(db, account, columns, constraint):
    with pytest.raises(errors.CheckViolation) as exc_info:
        insert_scan(db, account, **columns)

    assert exc_info.value.diag.constraint_name == constraint


def test_account_must_be_the_lowercase_canonical_address(db, account):
    with pytest.raises(errors.CheckViolation) as exc_info:
        insert_scan(db, account.upper())

    assert exc_info.value.diag.constraint_name == "ingestion_scans_account_check"


def test_unknown_sources_are_refused(db, account):
    with pytest.raises(errors.CheckViolation):
        insert_scan(db, account, source="facebook")  # out of scope for this delivery


def test_updated_at_moves_on_every_update(db, account):
    scan_id = insert_scan(db, account)
    with db.cursor() as cur:
        cur.execute("SELECT updated_at FROM app.ingestion_scans WHERE scan_id = %s", (scan_id,))
        before = cur.fetchone()[0]
        cur.execute(
            "UPDATE app.ingestion_scans SET status = 'running', started_at = now() WHERE scan_id = %s", (scan_id,)
        )
        cur.execute("SELECT updated_at FROM app.ingestion_scans WHERE scan_id = %s", (scan_id,))
        after = cur.fetchone()[0]
    db.commit()

    assert after > before


def test_psycopg2_errors_module_has_the_classes_these_tests_rely_on():
    # Guards the imports above: a psycopg2 upgrade renaming them would otherwise surface as confusing failures.
    assert issubclass(errors.UniqueViolation, psycopg2.IntegrityError)
    assert issubclass(errors.CheckViolation, psycopg2.IntegrityError)
