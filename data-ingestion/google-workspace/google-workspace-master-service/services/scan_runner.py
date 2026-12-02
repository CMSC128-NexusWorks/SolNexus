"""Runs scans in the background and records their outcome in app.ingestion_scans.

Starting a scan is fast and synchronous: a queued row is inserted (or ActiveScanExists is raised) and the work is
handed to a small thread pool, so the HTTP request that asked for it returns at once with a scan_id to poll.
The background job then, for either source:

1. marks the scan running,
2. checks the token file's account is the configured one (a wrong token file must not ingest another mailbox or
   calendar),
3. runs that source's sync (Gmail: gmail_sync; Google Calendar: calendar_sync, SNX-72), which fetches, parses,
   stores to bronze and advances the checkpoint page by page,
4. marks it succeeded with the sync's counts, or failed with an error_code from a fixed vocabulary and a
   redacted summary.

Both sources share that lifecycle (_run_scan); only step 3 and how step 2 is checked differ. A Gmail scan and a
calendar scan of the same account may run at the same time: the database allows one active scan per source.

Every failure is recorded, never raised into the void: a background thread has nobody to report to except the
scan row that Airflow is polling.
"""

from __future__ import annotations

import logging
import re
import threading
from collections.abc import Callable
from concurrent.futures import Future, ThreadPoolExecutor, wait
from contextlib import AbstractContextManager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol

import psycopg2

from services import scan_records
from services.calendar_client import CalendarClient
from services.calendar_sync import CalendarAccountMismatch, CalendarSyncSettings, sync_calendar
from services.gmail_client import GmailClient
from services.gmail_parsing import canonical_address
from services.gmail_sync import SyncSettings, sync_mailbox
from services.google_api import (
    GoogleAuthError,
    GooglePolicyError,
    GoogleQuotaExhausted,
    GoogleRetriesExhausted,
)
from services.scan_records import ScanErrorCode, ScanRecord, ScanSource

log = logging.getLogger(__name__)

ERROR_SUMMARY_MAX = 300
# Grace period for running scans at shutdown. Short enough to fit, with marking the rest, inside Docker's default
# 10 s stop timeout before it sends SIGKILL.
SHUTDOWN_WAIT_SECONDS = 5.0
# A single- or double-quoted span: the usual way exception messages quote the value they choke on.
_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")


class AccountMismatch(Exception):
    """The token file reaches a different mailbox than the one this master is configured for."""


class TokenFileUnusable(Exception):
    """The Google token file is missing, unreadable or malformed. Waiting will not fix it: a person must
    re-authorize the account or fix the file's mount, so it is classified with revoked consent (auth_required)."""


class ScanSourceNotImplemented(Exception):
    """A source the API knows about but this master is not configured to scan (the API answers 501)."""


@dataclass(frozen=True)
class GmailScanConfig:
    """Everything a Gmail scan needs, passed in so the runner does not depend on how the master is configured."""

    token_file: Path
    token_uri: str
    api_root: str
    account: str
    label_id: str | None
    backfill_query: str | None
    # Gmail selection (SNX-77). Defaults select by the rules alone, with only the mailbox itself internal.
    internal_domains: frozenset[str] = frozenset()
    excluded_senders: frozenset[str] = frozenset()
    include_label_id: str | None = None


@dataclass(frozen=True)
class CalendarScanConfig:
    """Everything a calendar scan needs. Same token file and account as Gmail: one consent covers both."""

    token_file: Path
    token_uri: str
    api_root: str
    account: str
    calendar_id: str
    internal_domains: frozenset[str]
    backfill_days: int | None


class ConnectionSource(Protocol):
    """What the runner needs from the database: a pooled connection as a context manager (MasterDatabase)."""

    def connection(self) -> AbstractContextManager[Any]: ...


def error_code_for(exc: BaseException) -> ScanErrorCode:
    """Which of the fixed error codes describes this failure. Airflow decides "retry or alert" from it."""
    if isinstance(exc, (GoogleAuthError, TokenFileUnusable)):
        return "auth_required"  # consent revoked or expired, or no usable token file: a person must re-authorize
    if isinstance(exc, GooglePolicyError):
        return "permission_denied"  # admin policy, missing scope, bad request: a person must act
    if isinstance(exc, GoogleQuotaExhausted):
        return "quota_exhausted"  # daily quota: clears with time
    if isinstance(exc, GoogleRetriesExhausted):
        return "retries_exhausted"  # a transient failure outlasted the backoff: retry later
    if isinstance(exc, (AccountMismatch, CalendarAccountMismatch)):
        return "account_mismatch"  # wrong token file: a person must fix the configuration
    return "internal_error"


def summarize_scan_error(exc: BaseException) -> str:
    """A one-line summary safe to store and show: never message content, addresses or tokens.

    A PostgreSQL error keeps only its class, SQLSTATE and constraint (its message can quote the rejected value).
    Anything else keeps its class and first line with quoted text masked. Google errors are written with status
    codes and reasons only, so they read as they are.
    """
    name = type(exc).__name__
    if isinstance(exc, psycopg2.Error):
        parts = [f"SQLSTATE {exc.pgcode}"] if exc.pgcode else []
        constraint = getattr(getattr(exc, "diag", None), "constraint_name", None)
        if constraint:
            parts.append(f"constraint {constraint}")
        return f"{name} ({', '.join(parts)})" if parts else name
    first_line = (str(exc).strip().splitlines() or [""])[0]
    first_line = _QUOTED.sub("<redacted>", first_line)
    return (f"{name}: {first_line}" if first_line else name)[:ERROR_SUMMARY_MAX]


class ScanRunner:
    """Starts scans and runs them on a bounded thread pool. One instance per master process."""

    def __init__(
        self,
        database: ConnectionSource,
        gmail: GmailScanConfig,
        max_concurrent_scans: int = 2,
        gmail_client_factory: Callable[[GmailScanConfig], Any] | None = None,
        sync: Callable[..., dict[str, Any]] = sync_mailbox,
        calendar: CalendarScanConfig | None = None,
        calendar_client_factory: Callable[[CalendarScanConfig], Any] | None = None,
        calendar_sync: Callable[..., dict[str, Any]] = sync_calendar,
    ) -> None:
        self._database = database
        self._gmail = gmail
        # None: this master scans Gmail only, and calendar scan requests get 501.
        self._calendar = calendar
        # Injectable so tests can run real scans against an in-memory Gmail or calendar instead of Google.
        self._gmail_client_factory = gmail_client_factory or _gmail_client_from_config
        self._calendar_client_factory = calendar_client_factory or _calendar_client_from_config
        self._sync = sync
        self._calendar_sync = calendar_sync
        # Bounded: at most this many scans run at once; more requests queue in the pool, not in Postgres.
        self._executor = ThreadPoolExecutor(max_workers=max_concurrent_scans, thread_name_prefix="scan")
        # Scans this process is running or has queued, by scan_id. Finished ones are removed (see start_scan).
        self._futures: dict[str, Future[None]] = {}
        # Startup recovery must succeed once before this process reads or starts any scan. If Postgres was down at
        # startup, it is retried on the first request instead: otherwise a dead process's scan would stay "running"
        # forever, refusing every new scan for its account with 409 and keeping pollers waiting on it.
        self._recovered = False
        self._recovery_lock = threading.Lock()

    def recover_interrupted_scans(self) -> int:
        """Mark scans a previous master process left queued or running as failed (interrupted).

        Runs at startup, and again on the next request if the database was unavailable then. It runs at most once
        successfully per process, always before this process starts its first scan, so it can never fail a scan
        this process is running. Raises DatabaseUnavailable while Postgres cannot be reached.
        """
        with self._recovery_lock:
            if self._recovered:
                return 0
            with self._database.connection() as conn:
                failed = scan_records.fail_interrupted_scans(conn)
            self._recovered = True
        if failed:
            log.warning("Marked %d scan(s) interrupted by a master restart as failed", failed)
        return failed

    def _ensure_recovered(self) -> None:
        """Finish startup recovery first if it could not run at startup (cheap once it has run)."""
        if not self._recovered:
            self.recover_interrupted_scans()

    def start_scan(self, source: ScanSource, requested_by: str) -> ScanRecord:
        """Record a queued scan and start it in the background. Raises ActiveScanExists or ScanSourceNotImplemented."""
        if source == "gmail":
            work = self._gmail_work
        elif source == "google_calendar" and self._calendar is not None:
            work = self._calendar_work
        else:
            raise ScanSourceNotImplemented(f"{source} scans are not configured on this master")
        self._ensure_recovered()
        with self._database.connection() as conn:
            record = scan_records.create_scan(conn, source, self._gmail.account, requested_by)
        future = self._executor.submit(self._run_scan, record.scan_id, work)
        self._futures[record.scan_id] = future
        # Forget the scan once it finishes, so a master running for months does not keep every Future (and any
        # exception and traceback attached to it). Runs at once if the scan has already finished.
        future.add_done_callback(lambda _done, scan_id=record.scan_id: self._futures.pop(scan_id, None))
        log.info("Scan %s queued (source=%s)", record.scan_id, source)
        return record

    def get_scan(self, scan_id: str) -> ScanRecord | None:
        """One scan's current row, for status polling."""
        # A poller may be waiting on a scan the previous process left behind: recover first so it sees "failed".
        self._ensure_recovered()
        with self._database.connection() as conn:
            return scan_records.get_scan(conn, scan_id)

    def list_recent_scans(self, source: ScanSource | None, limit: int) -> list[ScanRecord]:
        """Recent scans, newest first, optionally for one source."""
        self._ensure_recovered()
        with self._database.connection() as conn:
            return scan_records.list_recent_scans(conn, source, limit)

    def wait_for_scan(self, scan_id: str, timeout: float | None = None) -> None:
        """Block until a scan this process started has finished (for tests); returns at once if it already has."""
        future = self._futures.get(scan_id)
        if future is not None:
            future.result(timeout=timeout)

    def shutdown(self, wait_seconds: float = SHUTDOWN_WAIT_SECONDS) -> None:
        """Stop taking work, give running scans a short grace period, and mark the rest interrupted.

        Called before the database pool closes. Queued scans are cancelled. Running scans get wait_seconds to
        finish; any still running after that is marked failed as "interrupted" (retryable) now, while the pool is
        still open, so its row is final and correct before the process exits. Its thread then fails on the closed
        pool, and the forward-only transitions keep the "interrupted" outcome. If marking fails too (database
        down), the next start's recovery marks those scans instead.
        """
        pending = dict(self._futures)  # before cancelling: cancelled futures count as done
        self._executor.shutdown(wait=False, cancel_futures=True)
        _done, still_running = wait(pending.values(), timeout=wait_seconds)
        unfinished = [scan_id for scan_id, future in pending.items() if future in still_running or future.cancelled()]
        if not unfinished:
            return
        try:
            with self._database.connection() as conn:
                for scan_id in unfinished:
                    scan_records.mark_failed(
                        conn, scan_id, "interrupted", "the master shut down while this scan was in progress"
                    )
            log.warning("Marked %d unfinished scan(s) interrupted at shutdown", len(unfinished))
        except Exception:  # noqa: BLE001 - shutdown must go on; startup recovery is the fallback
            log.exception("Could not mark %d unfinished scan(s) at shutdown; the next start will", len(unfinished))

    def _run_scan(self, scan_id: str, work: Callable[[Any, str], dict[str, Any]]) -> None:
        """The background job, for either source. Records success or failure on the scan row; never raises."""
        try:
            with self._database.connection() as conn:
                if not scan_records.mark_running(conn, scan_id):
                    # Its row already has an outcome (recovery by another master, or an operator failed it).
                    # Running anyway would ingest and advance the checkpoint behind a row that says otherwise.
                    log.warning("Scan %s is no longer queued; not running it", scan_id)
                    return
                summary = work(conn, f"scan:{scan_id}")
                counts = {key: value for key, value in summary.items() if key != "mode"}
                recorded = scan_records.mark_succeeded(conn, scan_id, str(summary["mode"]), counts)
            if not recorded:
                # The row was failed while the sync ran (e.g. marked interrupted at shutdown). Its stored pages are
                # safe (bronze ignores replays) and the next scan finds nothing new, but say so: the row now
                # understates what this scan ingested.
                log.warning("Scan %s finished after its row was given another outcome; kept it (%s)", scan_id, summary)
                return
            log.info("Scan %s succeeded (%s)", scan_id, summary)
        except Exception as exc:  # noqa: BLE001 - every failure must land on the scan row, see the module docstring
            self._record_failure(scan_id, exc)

    def _gmail_work(self, conn: Any, job_run_id: str) -> dict[str, Any]:
        """A Gmail scan: check the mailbox is the configured account, then sync it."""
        client = self._build_client(self._gmail_client_factory, self._gmail)
        reached = canonical_address(client.get_profile()["emailAddress"])
        if reached != self._gmail.account:
            # Addresses stay out of the summary (it reaches the dashboard); the log names neither either.
            raise AccountMismatch("the token file reaches a different mailbox than GOOGLE_ACCOUNT_EMAIL")
        config = self._gmail
        settings = SyncSettings(
            label_id=config.label_id,
            backfill_query=config.backfill_query,
            internal_domains=config.internal_domains,
            excluded_senders=config.excluded_senders,
            include_label_id=config.include_label_id,
        )
        return self._sync(client, conn, settings, job_run_id=job_run_id)

    def _calendar_work(self, conn: Any, job_run_id: str) -> dict[str, Any]:
        """A calendar scan. The account check is the sync's (on its first page, before any write)."""
        config = self._calendar
        assert config is not None  # start_scan only hands out this work when a calendar is configured
        client = self._build_client(self._calendar_client_factory, config)
        settings = CalendarSyncSettings(
            internal_domains=config.internal_domains,
            calendar_id=config.calendar_id,
            backfill_days=config.backfill_days,
        )
        return self._calendar_sync(client, conn, config.account, settings, job_run_id=job_run_id)

    @staticmethod
    def _build_client(factory: Callable[[Any], Any], config: Any) -> Any:
        """The source's client for this scan, read from the token file fresh each time (so a re-authorized file is
        used without a restart). A file that was deleted, made unreadable or corrupted after startup fails the scan
        as TokenFileUnusable instead of a retryable internal_error that would spend Airflow's retries first."""
        try:
            return factory(config)
        except (OSError, ValueError) as exc:
            # OSError: missing or unreadable file. ValueError: not JSON, or google-auth found required fields missing.
            # Only the exception class is kept: the path and the file's contents stay out of the summary.
            raise TokenFileUnusable(
                f"the Google token file is unusable ({type(exc).__name__}); re-authorize or check its mount"
            ) from exc

    def _record_failure(self, scan_id: str, exc: Exception) -> None:
        code = error_code_for(exc)
        log.warning("Scan %s failed (%s: %s)", scan_id, code, type(exc).__name__)
        if code == "internal_error":
            log.exception("Scan %s hit an unexpected error", scan_id)
        try:
            # A fresh connection: the scan's own may be the thing that broke.
            with self._database.connection() as conn:
                scan_records.mark_failed(conn, scan_id, code, summarize_scan_error(exc))
        except Exception:  # noqa: BLE001 - nothing else can record it; the next startup marks it interrupted
            log.exception("Scan %s failed and its failure could not be recorded", scan_id)


def _gmail_client_from_config(config: GmailScanConfig) -> GmailClient:
    """The production client: the token file plus Google's (or the mock's) two addresses."""
    return GmailClient.from_token_file(str(config.token_file), token_uri=config.token_uri, api_root=config.api_root)


def _calendar_client_from_config(config: CalendarScanConfig) -> CalendarClient:
    """The production calendar client: the same token file, Google's (or the mock's) Calendar and token addresses."""
    return CalendarClient.from_token_file(str(config.token_file), token_uri=config.token_uri, api_root=config.api_root)
