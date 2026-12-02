"""The scan runner end to end against a real PostgreSQL, with an in-memory Gmail in place of Google.

Integration: needs SOLNEXUS_TEST_DATABASE_URL. Each test uses its own mailbox (the `parties` fixture), so its
scan rows and bronze rows never meet another test's.
"""

from __future__ import annotations

import os
import threading
import time
from pathlib import Path

import pytest

from master_database import DatabaseUnavailable, MasterDatabase
from services import scan_records
from services.google_api import GoogleAuthError
from services.scan_records import ActiveScanExists
from services.scan_runner import CalendarScanConfig, GmailScanConfig, ScanRunner, ScanSourceNotImplemented
from tests.fake_calendar import FakeCalendar
from tests.fake_gmail import FakeMailbox
from tests.gmail_messages import api_message, inbound, rfc822


@pytest.fixture
def database(db):
    """A real connection pool. Depends on `db` so it skips (rather than errors) without a test database."""
    database = MasterDatabase(os.environ["SOLNEXUS_TEST_DATABASE_URL"], pool_size=4)
    yield database
    database.close()


@pytest.fixture
def mailbox(db, parties) -> FakeMailbox:
    """A mailbox with one inbound message, at the test's own address; its scan rows are removed afterwards."""
    box = FakeMailbox(parties.mailbox)
    box.add(inbound("m1", sender=parties.lead, mailbox=parties.mailbox))
    yield box
    with db.cursor() as cur:
        cur.execute("DELETE FROM app.ingestion_scans WHERE source_account_id = %s", (parties.mailbox,))
    db.commit()


def make_runner(database, account: str, client_factory, **selection) -> ScanRunner:
    """selection: GmailScanConfig's selection settings (internal_domains, excluded_senders, include_label_id)."""
    config = GmailScanConfig(
        token_file=Path("/unused"),
        token_uri="http://unused/token",
        api_root="http://unused/gmail",
        account=account,
        label_id=None,
        backfill_query=None,
        **selection,
    )
    return ScanRunner(database, config, max_concurrent_scans=2, gmail_client_factory=client_factory)


def scan_row(db, scan_id: str) -> scan_records.ScanRecord:
    return scan_records.get_scan(db, scan_id)


def test_a_scan_runs_in_the_background_and_records_success(database, db, mailbox, parties):
    runner = make_runner(database, parties.mailbox, lambda _config: mailbox)

    queued = runner.start_scan("gmail", requested_by="airflow:test-run")
    runner.wait_for_scan(queued.scan_id, timeout=30)

    assert queued.status == "queued"  # returned at once, before the work ran
    finished = scan_row(db, queued.scan_id)
    assert finished.status == "succeeded" and finished.mode == "full"
    assert finished.counts["inserted"] == 1 and "mode" not in finished.counts
    assert finished.started_at and finished.finished_at and finished.error_code is None
    runner.shutdown()


def test_a_gmail_scan_selects_with_the_configured_settings_and_records_the_counts(database, db, mailbox, parties):
    vendor = rfc822(sender="billing@vendor.example.test", to=parties.mailbox)
    mailbox.add(api_message("invoice", vendor, thread_id="thr-invoice"))
    runner = make_runner(
        database,
        parties.mailbox,
        lambda _config: mailbox,
        internal_domains=frozenset({"soltech.example.test"}),
        excluded_senders=frozenset({"vendor.example.test"}),
    )

    queued = runner.start_scan("gmail", requested_by="airflow:test-run")
    runner.wait_for_scan(queued.scan_id, timeout=30)

    counts = scan_row(db, queued.scan_id).counts
    assert (counts["included_external_contact"], counts["skipped_excluded_sender"]) == (1, 1)
    assert "invoice" not in mailbox.fetched
    runner.shutdown()


def test_a_second_scan_while_one_is_active_is_refused_with_the_active_one(database, db, mailbox, parties):
    release = threading.Event()

    class SlowMailbox(FakeMailbox):
        def get_profile(self):
            release.wait(timeout=30)  # hold the first scan in "running"
            return super().get_profile()

    slow = SlowMailbox(parties.mailbox)
    runner = make_runner(database, parties.mailbox, lambda _config: slow)
    first = runner.start_scan("gmail", requested_by="airflow:run-1")

    with pytest.raises(ActiveScanExists) as exc_info:
        runner.start_scan("gmail", requested_by="airflow:run-2")

    release.set()
    runner.wait_for_scan(first.scan_id, timeout=30)
    assert exc_info.value.existing.scan_id == first.scan_id
    assert scan_row(db, first.scan_id).status == "succeeded"
    runner.shutdown()


def test_a_wrong_token_file_fails_the_scan_as_account_mismatch_without_storing_mail(database, db, mailbox, parties):
    other = FakeMailbox("someone-else@soltech.example.test")
    runner = make_runner(database, parties.mailbox, lambda _config: other)

    scan = runner.start_scan("gmail", requested_by="airflow:test-run")
    runner.wait_for_scan(scan.scan_id, timeout=30)

    failed = scan_row(db, scan.scan_id)
    assert failed.status == "failed" and failed.error_code == "account_mismatch"
    assert "someone-else" not in failed.error_summary and parties.mailbox not in failed.error_summary
    runner.shutdown()


def test_google_failures_are_recorded_with_their_error_code(database, db, mailbox, parties):
    class RevokedMailbox(FakeMailbox):
        def get_profile(self):
            raise GoogleAuthError("OAuth refresh failed; re-authorize the account")

    runner = make_runner(database, parties.mailbox, lambda _config: RevokedMailbox(parties.mailbox))

    scan = runner.start_scan("gmail", requested_by="airflow:test-run")
    runner.wait_for_scan(scan.scan_id, timeout=30)

    failed = scan_row(db, scan.scan_id)
    assert (failed.status, failed.error_code) == ("failed", "auth_required")
    assert failed.error_summary == "GoogleAuthError: OAuth refresh failed; re-authorize the account"
    runner.shutdown()


def test_a_master_without_a_calendar_configuration_refuses_calendar_scans(database, parties):
    runner = make_runner(database, parties.mailbox, lambda _config: None)  # Gmail only: the API answers 501

    with pytest.raises(ScanSourceNotImplemented):
        runner.start_scan("google_calendar", requested_by="airflow:test-run")
    runner.shutdown()


def test_startup_recovery_fails_scans_a_dead_process_left_behind(database, db, mailbox, parties):
    leftover = scan_records.create_scan(db, "gmail", parties.mailbox, "airflow:before-the-crash")
    scan_records.mark_running(db, leftover.scan_id)
    runner = make_runner(database, parties.mailbox, lambda _config: mailbox)

    recovered = runner.recover_interrupted_scans()

    failed = scan_row(db, leftover.scan_id)
    assert recovered >= 1 and (failed.status, failed.error_code) == ("failed", "interrupted")
    # The account is free again: a new scan can start.
    runner.wait_for_scan(runner.start_scan("gmail", requested_by="airflow:after").scan_id, timeout=30)
    runner.shutdown()


class DownAtFirst:
    """The real pool, except that the first `failures` borrows fail as if Postgres were still starting."""

    def __init__(self, database: MasterDatabase, failures: int) -> None:
        self._database = database
        self._failures_left = failures

    def connection(self):
        if self._failures_left > 0:
            self._failures_left -= 1
            raise DatabaseUnavailable("OperationalError")
        return self._database.connection()


def test_recovery_that_failed_at_startup_runs_before_the_first_scan(database, db, mailbox, parties):
    leftover = scan_records.create_scan(db, "gmail", parties.mailbox, "airflow:before-the-crash")
    scan_records.mark_running(db, leftover.scan_id)
    runner = make_runner(DownAtFirst(database, failures=1), parties.mailbox, lambda _config: mailbox)
    with pytest.raises(DatabaseUnavailable):
        runner.recover_interrupted_scans()  # what the lifespan hit while Postgres was down

    # Without the retry this is ActiveScanExists for the dead process's scan, on every run until a restart.
    scan = runner.start_scan("gmail", requested_by="airflow:after-the-outage")
    runner.wait_for_scan(scan.scan_id, timeout=30)

    assert (scan_row(db, leftover.scan_id).status, scan_row(db, leftover.scan_id).error_code) == (
        "failed",
        "interrupted",
    )
    assert scan_row(db, scan.scan_id).status == "succeeded"
    runner.shutdown()


def test_polling_a_dead_processes_scan_after_a_failed_recovery_sees_it_failed(database, db, mailbox, parties):
    leftover = scan_records.create_scan(db, "gmail", parties.mailbox, "airflow:before-the-crash")
    runner = make_runner(DownAtFirst(database, failures=1), parties.mailbox, lambda _config: mailbox)
    with pytest.raises(DatabaseUnavailable):
        runner.recover_interrupted_scans()

    polled = runner.get_scan(leftover.scan_id)

    assert (polled.status, polled.error_code) == ("failed", "interrupted")
    runner.shutdown()


def test_shutdown_marks_a_still_running_scan_interrupted_and_never_reopens_the_pool(database, db, mailbox, parties):
    release = threading.Event()

    class SlowMailbox(FakeMailbox):
        def get_profile(self):
            release.wait(timeout=30)  # a long sync, still running when the master is told to stop
            return super().get_profile()

    runner = make_runner(database, parties.mailbox, lambda _config: SlowMailbox(parties.mailbox))
    scan = runner.start_scan("gmail", requested_by="airflow:during-a-restart")

    runner.shutdown(wait_seconds=0.2)  # what the lifespan does, before closing the pool
    database.close()
    release.set()  # the scan thread carries on into the closed pool
    runner.wait_for_scan(scan.scan_id, timeout=30)

    row = scan_row(db, scan.scan_id)
    assert (row.status, row.error_code) == ("failed", "interrupted")  # not internal_error from the closed pool
    assert row.error_summary == "the master shut down while this scan was in progress"
    with pytest.raises(DatabaseUnavailable, match="PoolClosed"), database.connection():
        pass  # the thread's failure handling could not have built a new, never-closed pool either


@pytest.mark.parametrize(
    ("contents", "cause"),
    [
        (None, "FileNotFoundError"),  # deleted or rotated away after startup
        ("not json", "JSONDecodeError"),
        ('{"client_id": "id"}', "ValueError"),  # google-auth: required fields missing
    ],
)
def test_an_unusable_token_file_needs_a_person(tmp_path, database, db, mailbox, parties, contents, cause):
    # `mailbox` is unused by the scan itself; it removes this test's scan rows afterwards.
    token_file = tmp_path / "google-token.json"
    if contents is not None:
        token_file.write_text(contents)
    config = GmailScanConfig(token_file, "http://unused/token", "http://unused/gmail", parties.mailbox, None, None)
    runner = ScanRunner(database, config)  # the production client factory, reading the real file

    scan = runner.start_scan("gmail", requested_by="airflow:test-run")
    runner.wait_for_scan(scan.scan_id, timeout=30)

    failed = scan_row(db, scan.scan_id)
    assert (failed.status, failed.error_code) == ("failed", "auth_required")  # not a retryable internal_error
    assert cause in failed.error_summary and str(tmp_path) not in failed.error_summary
    runner.shutdown()


def test_a_scan_whose_row_was_already_failed_is_not_run(database, db, mailbox, parties):
    # E.g. a second master's startup recovery, or an operator, failed the row before this thread picked it up.
    calls = []
    runner = make_runner(database, parties.mailbox, lambda _config: calls.append("client") or mailbox)
    scan = scan_records.create_scan(db, "gmail", parties.mailbox, "airflow:test-run")
    scan_records.mark_failed(db, scan.scan_id, "interrupted", "failed by someone else")

    runner._run_scan(scan.scan_id, runner._gmail_work)  # the background job, run inline

    row = scan_row(db, scan.scan_id)
    assert calls == [] and mailbox.fetched == []  # never touched Google, never stored mail
    assert (row.status, row.error_summary) == ("failed", "failed by someone else")  # its outcome stands
    runner.shutdown()


def test_finished_scans_are_not_kept_in_memory(database, db, mailbox, parties):
    runner = make_runner(database, parties.mailbox, lambda _config: mailbox)

    scan = runner.start_scan("gmail", requested_by="airflow:test-run")
    runner.wait_for_scan(scan.scan_id, timeout=30)
    # The done-callback runs just after the result is set, so allow it a moment.
    deadline = time.monotonic() + 5
    while scan.scan_id in runner._futures and time.monotonic() < deadline:
        time.sleep(0.01)

    assert runner._futures == {}
    runner.shutdown()


# --- calendar scans (SNX-72) ---


def calendar_runner(database, account: str, calendar: FakeCalendar, mailbox: FakeMailbox) -> ScanRunner:
    """A runner configured for both sources, with in-memory Google behind each."""
    config = CalendarScanConfig(
        token_file=Path("/unused"),
        token_uri="http://unused/token",
        api_root="http://unused/calendar",
        account=account,
        calendar_id="primary",
        internal_domains=frozenset({"soltech.example.test"}),
        backfill_days=90,
    )
    gmail = GmailScanConfig(Path("/unused"), "http://unused/token", "http://unused/gmail", account, None, None)
    return ScanRunner(
        database,
        gmail,
        gmail_client_factory=lambda _config: mailbox,
        calendar=config,
        calendar_client_factory=lambda _config: calendar,
    )


def a_booking(account: str, event_id: str = "evt-demo") -> dict:
    return {
        "id": event_id,
        "status": "confirmed",
        "attendees": [{"email": account, "organizer": True}, {"email": f"owner-{event_id}@clinic.example.test"}],
        "start": {"dateTime": "2026-12-10T10:00:00+08:00"},
        "end": {"dateTime": "2026-12-10T10:30:00+08:00"},
    }


def test_a_calendar_scan_runs_in_the_background_and_records_its_counts(database, db, mailbox, parties):
    calendar = FakeCalendar(owner=parties.mailbox)
    calendar.put(a_booking(parties.mailbox))
    runner = calendar_runner(database, parties.mailbox, calendar, mailbox)

    scan = runner.start_scan("google_calendar", requested_by="airflow:ingest_calendar:run-1")
    runner.wait_for_scan(scan.scan_id, timeout=30)

    finished = scan_row(db, scan.scan_id)
    assert (finished.source, finished.status, finished.mode) == ("google_calendar", "succeeded", "full")
    assert finished.counts["inserted"] == 1 and finished.counts["inquiries_opened"] == 1
    runner.shutdown()


def test_a_gmail_and_a_calendar_scan_of_one_account_may_run_together(database, db, mailbox, parties):
    release = threading.Event()

    class SlowMailbox(FakeMailbox):
        def get_profile(self):
            release.wait(timeout=30)  # hold the Gmail scan in "running"
            return super().get_profile()

    calendar = FakeCalendar(owner=parties.mailbox)
    runner = calendar_runner(database, parties.mailbox, calendar, SlowMailbox(parties.mailbox))
    gmail_scan = runner.start_scan("gmail", requested_by="airflow:ingest_email:run-1")

    calendar_scan = runner.start_scan("google_calendar", requested_by="airflow:ingest_calendar:run-1")
    runner.wait_for_scan(calendar_scan.scan_id, timeout=30)
    release.set()
    runner.wait_for_scan(gmail_scan.scan_id, timeout=30)

    assert scan_row(db, calendar_scan.scan_id).status == "succeeded"  # not refused: one active scan per *source*
    assert scan_row(db, gmail_scan.scan_id).status == "succeeded"
    runner.shutdown()


def test_another_accounts_calendar_fails_the_scan_as_account_mismatch(database, db, mailbox, parties):
    calendar = FakeCalendar(owner="someone.else@soltech.example.test")
    calendar.put(a_booking(parties.mailbox))
    runner = calendar_runner(database, parties.mailbox, calendar, mailbox)

    scan = runner.start_scan("google_calendar", requested_by="airflow:ingest_calendar:run-1")
    runner.wait_for_scan(scan.scan_id, timeout=30)

    failed = scan_row(db, scan.scan_id)
    assert (failed.status, failed.error_code) == ("failed", "account_mismatch")
    assert "someone.else" not in failed.error_summary
    runner.shutdown()
