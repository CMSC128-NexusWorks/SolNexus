"""The master's connection pool against a real PostgreSQL (integration: needs SOLNEXUS_TEST_DATABASE_URL)."""

from __future__ import annotations

import os
import threading
import time

import pytest

from master_database import DatabaseUnavailable, MasterDatabase


@pytest.fixture
def database_url() -> str:
    url = os.environ.get("SOLNEXUS_TEST_DATABASE_URL")
    if not url:
        pytest.skip("SOLNEXUS_TEST_DATABASE_URL not set; skipping Postgres-backed test")
    return url


def test_reachable_database_passes_the_readiness_check(database_url):
    database = MasterDatabase(database_url, pool_size=2)
    try:
        database.check_reachable()
    finally:
        database.close()


def test_unreachable_database_is_reported_without_crashing():
    # Port 1 on localhost: nothing listens there, so the connection is refused quickly.
    database = MasterDatabase("postgresql://nobody:secret@127.0.0.1:1/none", pool_size=1)

    with pytest.raises(DatabaseUnavailable) as exc_info:
        database.check_reachable()

    assert "secret" not in str(exc_info.value)  # the URL (and its password) never reaches the error


def test_a_borrowed_connections_open_transaction_is_rolled_back_on_return(database_url):
    database = MasterDatabase(database_url, pool_size=1)
    try:
        with database.connection() as conn, conn.cursor() as cur:
            cur.execute("CREATE TEMP TABLE pool_probe (x int)")  # not committed

        with database.connection() as conn, conn.cursor() as cur:  # pool_size=1: the same connection again
            cur.execute("SELECT to_regclass('pg_temp.pool_probe')")
            assert cur.fetchone()[0] is None  # rolled back, so the next caller starts clean
    finally:
        database.close()


def test_a_caller_waits_for_a_busy_pool_instead_of_failing(database_url):
    database = MasterDatabase(database_url, pool_size=1, wait_seconds=10)
    borrowed, release = threading.Event(), threading.Event()

    def hold_the_only_connection():
        with database.connection():
            borrowed.set()
            release.wait(timeout=10)

    holder = threading.Thread(target=hold_the_only_connection)
    holder.start()
    try:
        borrowed.wait(timeout=10)
        threading.Timer(0.3, release.set).start()  # the scan-like holder lets go shortly
        started = time.monotonic()
        database.check_reachable()  # psycopg2's pool alone would raise PoolError here at once

        assert time.monotonic() - started >= 0.2
    finally:
        release.set()
        holder.join(timeout=10)
        database.close()


def test_a_pool_that_stays_busy_is_reported_unavailable_after_the_wait(database_url):
    database = MasterDatabase(database_url, pool_size=1, wait_seconds=0.2)
    try:
        with database.connection():
            with pytest.raises(DatabaseUnavailable, match="PoolTimeout"):
                database.check_reachable()
    finally:
        database.close()


def test_a_closed_database_refuses_to_build_a_new_pool():
    # No server needed: the refusal happens before any connection is attempted.
    database = MasterDatabase("postgresql://nobody:secret@127.0.0.1:1/none", pool_size=1)
    database.close()

    with pytest.raises(DatabaseUnavailable, match="PoolClosed"), database.connection():
        pass
