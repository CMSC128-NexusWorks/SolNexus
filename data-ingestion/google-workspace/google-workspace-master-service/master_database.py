"""The master's PostgreSQL connections: one thread-safe pool shared by scans and API requests.

Why a pool: FastAPI runs plain `def` routes on a thread pool, and scans run on background threads, so many
threads need connections at once. Opening a new connection per request is slow and can exhaust Postgres's
connection limit; a bounded pool reuses a few (MASTER_DB_POOL_SIZE) and makes extra callers wait their turn.

psycopg2's pool does not wait: getconn raises PoolError the moment every connection is out. A semaphore with one
slot per pooled connection does the waiting instead, so a burst of polls queues for a few seconds rather than
getting 503 "database unavailable" while Postgres is healthy. Each running scan holds one connection for its whole
run, which is why the settings also require headroom beyond MASTER_MAX_CONCURRENT_SCANS.

The pool connects lazily (minconn=0): the service starts and answers liveness checks even while Postgres is down,
and readiness reports the database instead of the process crashing at boot. A connection that came back broken is
discarded rather than returned to the pool, so one network blip cannot poison later requests.
"""

from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager

import psycopg2
from psycopg2.extensions import connection as Connection
from psycopg2.pool import PoolError, ThreadedConnectionPool


class DatabaseUnavailable(Exception):
    """No connection could be had: Postgres is down or unreachable, or no pooled connection freed up in time."""


# How long a caller waits for a free pooled connection before giving up with DatabaseUnavailable. Below Airflow's
# 30 s read timeout, so a poll still gets an answer (503) rather than timing out on its own.
DEFAULT_CONNECTION_WAIT_SECONDS = 10.0


class MasterDatabase:
    """A bounded, lazily filled connection pool. Use `with database.connection() as conn:` and never close conn."""

    def __init__(
        self, database_url: str, pool_size: int, wait_seconds: float = DEFAULT_CONNECTION_WAIT_SECONDS
    ) -> None:
        self._database_url = database_url
        self._pool_size = pool_size
        # One slot per pooled connection: holding a slot guarantees getconn has a connection to give.
        self._slots = threading.BoundedSemaphore(pool_size)
        self._wait_seconds = wait_seconds
        self._pool: ThreadedConnectionPool | None = None
        # Set by close(). A scan thread still finishing at shutdown must not quietly build a fresh pool that nobody
        # will ever close; it gets DatabaseUnavailable instead.
        self._closed = False
        # Guards creating the pool once, even if the first requests arrive on several threads together.
        self._pool_lock = threading.Lock()

    def _get_pool(self) -> ThreadedConnectionPool:
        with self._pool_lock:
            if self._closed:
                raise DatabaseUnavailable("PoolClosed")
            if self._pool is None:
                # minconn=0 opens nothing yet; connections are made on first use, up to pool_size.
                self._pool = ThreadedConnectionPool(0, self._pool_size, self._database_url, connect_timeout=5)
            return self._pool

    @contextmanager
    def connection(self) -> Iterator[Connection]:
        """Borrow a connection for the duration of a `with` block; it goes back to the pool afterwards.

        Waits up to wait_seconds when every connection is in use. Any open transaction is rolled back on return,
        so one caller's half-finished work never leaks into the next. Connection failures surface as
        DatabaseUnavailable, without the URL (it holds the password).
        """
        if not self._slots.acquire(timeout=self._wait_seconds):
            raise DatabaseUnavailable("PoolTimeout")
        try:
            pool = self._get_pool()
            try:
                conn = pool.getconn()
            except (psycopg2.OperationalError, PoolError) as exc:
                raise DatabaseUnavailable(type(exc).__name__) from exc
            broken = False
            try:
                yield conn
            except (psycopg2.OperationalError, psycopg2.InterfaceError):
                broken = True
                raise
            finally:
                if not broken and not conn.closed:
                    conn.rollback()
                # close=True drops a broken connection instead of handing it to the next caller.
                pool.putconn(conn, close=broken or bool(conn.closed))
        finally:
            self._slots.release()

    def check_reachable(self) -> None:
        """Run `SELECT 1`; raises DatabaseUnavailable if Postgres cannot answer. Used by the readiness check."""
        try:
            with self.connection() as conn, conn.cursor() as cur:
                cur.execute("SELECT 1")
                cur.fetchone()
        except psycopg2.Error as exc:
            raise DatabaseUnavailable(type(exc).__name__) from exc

    def close(self) -> None:
        """Close every pooled connection (at shutdown), including ones still borrowed; no new pool after this."""
        with self._pool_lock:
            self._closed = True
            if self._pool is not None:
                self._pool.closeall()
                self._pool = None
