"""Reading and writing scan rows in app.ingestion_scans (migration 0024): the scan's state machine in SQL.

    queued -> running -> succeeded
         \\-> failed  <-/

Every function takes a connection and commits its own short transaction, so a scan's state is visible to Airflow
the moment it changes. The database enforces the rules (one active scan per source and account, consistent
finished/failed columns); this module turns its refusals into clear exceptions and never trusts the caller to
have checked first.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal

from psycopg2 import errors
from psycopg2.extensions import connection as Connection
from psycopg2.extras import Json

ScanSource = Literal["gmail", "google_calendar"]
ScanStatus = Literal["queued", "running", "succeeded", "failed"]
# The fixed vocabulary of migration 0024; Airflow maps each to "retry later" or "a person must act".
ScanErrorCode = Literal[
    "auth_required",
    "permission_denied",
    "quota_exhausted",
    "retries_exhausted",
    "account_mismatch",
    "interrupted",
    "internal_error",
]
ACTIVE_STATUSES = ("queued", "running")

_SCAN_COLUMNS = (
    "scan_id::text, source, source_account_id, status, requested_by, mode, counts, error_code, error_summary, "
    "created_at, started_at, finished_at"
)


@dataclass(frozen=True)
class ScanRecord:
    """One row of app.ingestion_scans, as the API will return it."""

    scan_id: str
    source: ScanSource
    source_account_id: str
    status: ScanStatus
    requested_by: str
    mode: str | None
    counts: dict[str, Any]
    error_code: ScanErrorCode | None
    error_summary: str | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None

    @property
    def is_active(self) -> bool:
        return self.status in ACTIVE_STATUSES


class ActiveScanExists(Exception):
    """A queued or running scan already exists for this source and account; it carries that scan."""

    def __init__(self, existing: ScanRecord) -> None:
        super().__init__(f"scan {existing.scan_id} is already {existing.status} for {existing.source}")
        self.existing = existing


class ScanStartContended(Exception):
    """Starting a scan kept colliding with another scan for the same account that finished at that very moment.
    Nothing is wrong; the caller should simply try again."""


def _row_to_record(row: tuple) -> ScanRecord:
    return ScanRecord(*row)


def create_scan(conn: Connection, source: ScanSource, account: str, requested_by: str) -> ScanRecord:
    """Insert a queued scan, or raise ActiveScanExists with the scan already active for this source and account.

    The database's partial unique index decides, not a check beforehand: two requests racing each other cannot
    both get past an INSERT the way they could both get past a SELECT.

    If the conflicting scan finishes between the refused INSERT and the read that looks it up, the account is free
    again, so the INSERT is tried once more. Losing that race twice in a row raises ScanStartContended (the API
    answers 503, try again) rather than leaking the raw UniqueViolation as a 500.
    """
    for _attempt in range(2):
        try:
            with conn.cursor() as cur:
                cur.execute(
                    f"""
                    INSERT INTO app.ingestion_scans (source, source_account_id, requested_by)
                    VALUES (%s, %s, %s)
                    RETURNING {_SCAN_COLUMNS}
                    """,
                    (source, account, requested_by),
                )
                record = _row_to_record(cur.fetchone())
            conn.commit()
            return record
        except errors.UniqueViolation as exc:
            conn.rollback()
            if exc.diag.constraint_name != "ingestion_scans_one_active_per_account":
                raise
            existing = find_active_scan(conn, source, account)
            if existing is not None:
                raise ActiveScanExists(existing) from exc
            # The active scan finished in between: loop and try the INSERT again.
    raise ScanStartContended(f"a {source} scan kept finishing as this one started; try again")


def find_active_scan(conn: Connection, source: ScanSource, account: str) -> ScanRecord | None:
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT {_SCAN_COLUMNS} FROM app.ingestion_scans
            WHERE source = %s AND source_account_id = %s AND status IN ('queued', 'running')
            """,
            (source, account),
        )
        row = cur.fetchone()
    conn.commit()
    return _row_to_record(row) if row else None


def get_scan(conn: Connection, scan_id: str) -> ScanRecord | None:
    with conn.cursor() as cur:
        cur.execute(f"SELECT {_SCAN_COLUMNS} FROM app.ingestion_scans WHERE scan_id = %s", (scan_id,))
        row = cur.fetchone()
    conn.commit()
    return _row_to_record(row) if row else None


def list_recent_scans(conn: Connection, source: ScanSource | None, limit: int) -> list[ScanRecord]:
    """Newest first, optionally for one source (served by ingestion_scans_recent_idx)."""
    with conn.cursor() as cur:
        cur.execute(
            f"""
            SELECT {_SCAN_COLUMNS} FROM app.ingestion_scans
            WHERE %(source)s::text IS NULL OR source = %(source)s
            ORDER BY created_at DESC, scan_id
            LIMIT %(limit)s
            """,
            {"source": source, "limit": limit},
        )
        rows = cur.fetchall()
    conn.commit()
    return [_row_to_record(row) for row in rows]


def mark_running(conn: Connection, scan_id: str) -> bool:
    """Queued -> running. False if the scan was no longer queued (already failed by recovery or by hand): the
    caller must then not run it, or it would ingest under a row that already reports another outcome."""
    return _update_from_status(conn, scan_id, "queued", "status = 'running', started_at = now()")


def mark_succeeded(conn: Connection, scan_id: str, mode: str, counts: dict[str, Any]) -> bool:
    """Running -> succeeded. False if the scan had already been given another outcome, which is then kept."""
    return _update_from_status(
        conn,
        scan_id,
        "running",
        "status = 'succeeded', finished_at = now(), mode = %s, counts = %s",
        (mode, Json(counts)),
    )


def mark_failed(conn: Connection, scan_id: str, error_code: ScanErrorCode, error_summary: str) -> None:
    """Fail a queued or running scan. A scan that already finished keeps its outcome (no rewriting history)."""
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE app.ingestion_scans
            SET status = 'failed', finished_at = now(), error_code = %s, error_summary = %s
            WHERE scan_id = %s AND status IN ('queued', 'running')
            """,
            (error_code, error_summary, scan_id),
        )
    conn.commit()


def fail_interrupted_scans(conn: Connection) -> int:
    """At startup: every scan still queued or running belonged to a master process that has died.

    They are marked failed with error_code "interrupted" so Airflow stops waiting and its retry starts a fresh
    scan; the scan's own checkpoint was never advanced past stored data, so nothing is lost. Assumes a single
    master instance, which is how SolNexus runs it (two would fail each other's live scans).
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE app.ingestion_scans
            SET status = 'failed', finished_at = now(), error_code = 'interrupted',
                error_summary = 'the master restarted while this scan was in progress'
            WHERE status IN ('queued', 'running')
            """
        )
        failed = cur.rowcount
    conn.commit()
    return failed


def _update_from_status(
    conn: Connection, scan_id: str, expected_status: ScanStatus, assignments: str, params: tuple = ()
) -> bool:
    """Move a scan on only from the status it should be in, so a late or repeated update cannot undo a transition
    (e.g. a scan already failed as interrupted is never turned back into succeeded). Returns whether it moved:
    a refused transition is not an error here, but the caller has to know it happened."""
    with conn.cursor() as cur:
        cur.execute(
            f"UPDATE app.ingestion_scans SET {assignments} WHERE scan_id = %s AND status = %s",
            (*params, scan_id, expected_status),
        )
        moved = cur.rowcount == 1
    conn.commit()
    return moved
