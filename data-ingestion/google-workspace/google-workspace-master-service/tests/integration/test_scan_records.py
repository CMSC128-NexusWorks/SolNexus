"""Scan rows move only forward through their states, and list newest first (services.scan_records, real Postgres).

Integration: needs SOLNEXUS_TEST_DATABASE_URL. Each test uses its own account and removes its rows afterwards.
"""

from __future__ import annotations

import pytest

from services import scan_records


@pytest.fixture
def account(db, parties) -> str:
    yield parties.mailbox
    db.rollback()
    with db.cursor() as cur:
        cur.execute("DELETE FROM app.ingestion_scans WHERE source_account_id = %s", (parties.mailbox,))
    db.commit()


def test_a_finished_scan_cannot_be_moved_back(db, account):
    scan = scan_records.create_scan(db, "gmail", account, "airflow:test-run")
    scan_records.mark_running(db, scan.scan_id)
    scan_records.mark_failed(db, scan.scan_id, "interrupted", "restart")

    late_success = scan_records.mark_succeeded(db, scan.scan_id, "full", {"inserted": 1})  # from a dead thread
    restarted = scan_records.mark_running(db, scan.scan_id)

    # Transitions only move forward from the right state, and the caller learns that they were refused.
    assert scan_records.get_scan(db, scan.scan_id).status == "failed"
    assert (late_success, restarted) == (False, False)


def test_transitions_from_the_right_state_report_that_they_moved(db, account):
    scan = scan_records.create_scan(db, "gmail", account, "airflow:test-run")

    assert scan_records.mark_running(db, scan.scan_id) is True
    assert scan_records.mark_succeeded(db, scan.scan_id, "full", {"inserted": 1}) is True


def test_recent_scans_are_listed_newest_first(db, account):
    first = scan_records.create_scan(db, "gmail", account, "airflow:one")
    scan_records.mark_failed(db, first.scan_id, "internal_error", "boom")
    second = scan_records.create_scan(db, "gmail", account, "airflow:two")

    listed = [
        s.scan_id for s in scan_records.list_recent_scans(db, "gmail", limit=50) if s.source_account_id == account
    ]

    assert listed == [second.scan_id, first.scan_id]


def test_a_start_that_races_a_scan_finishing_tries_again_and_starts(db, account, monkeypatch):
    active = scan_records.create_scan(db, "gmail", account, "manual:someone")
    real_find = scan_records.find_active_scan

    def finishes_just_before_the_lookup(conn, source, account_id):
        # The race: the INSERT was refused because `active` was running, then it finished before this read.
        scan_records.mark_failed(conn, active.scan_id, "internal_error", "finished meanwhile")
        return real_find(conn, source, account_id)

    monkeypatch.setattr(scan_records, "find_active_scan", finishes_just_before_the_lookup)

    started = scan_records.create_scan(db, "gmail", account, "airflow:test-run")

    assert started.status == "queued" and started.scan_id != active.scan_id


def test_losing_that_race_twice_is_reported_as_contended_not_a_raw_database_error(db, account, monkeypatch):
    scan_records.create_scan(db, "gmail", account, "manual:someone")
    monkeypatch.setattr(scan_records, "find_active_scan", lambda *_args: None)  # always "just finished"

    with pytest.raises(scan_records.ScanStartContended):
        scan_records.create_scan(db, "gmail", account, "airflow:test-run")
