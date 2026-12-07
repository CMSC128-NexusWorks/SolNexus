"""The shared ingest task body (solnexus_ingest.ingest_tasks) against a real app.pipeline_runs, with a fake master.

Postgres-backed: needs SOLNEXUS_TEST_DATABASE_URL (see conftest.py). The master client is replaced by a fake, so no
network is used; the run record is real.
"""

from __future__ import annotations

import os
import uuid
from types import SimpleNamespace

import psycopg2
import pytest
from airflow.exceptions import AirflowFailException

from solnexus_ingest import ingest_tasks, master_scans
from solnexus_ingest.core import orchestration
from solnexus_ingest.core.runs import CALENDAR_INGEST


class FakeMasterClient:
    """Records the scan request and returns a finished scan, or raises the configured error."""

    requests: list[tuple[str, str]] = []
    outcome: dict | Exception = {}

    def __init__(self, settings) -> None:
        pass

    def run_scan(self, source: str, requested_by: str) -> dict:
        FakeMasterClient.requests.append((source, requested_by))
        if isinstance(FakeMasterClient.outcome, Exception):
            raise FakeMasterClient.outcome
        return FakeMasterClient.outcome


@pytest.fixture
def run_id(db) -> str:
    """A fresh Airflow run ID; its pipeline_runs row is removed afterwards."""
    value = f"manual__{uuid.uuid4().hex[:12]}"
    yield value
    db.rollback()
    with db.cursor() as cur:
        cur.execute("DELETE FROM app.pipeline_runs WHERE airflow_run_id = %s", (value,))
    db.commit()


@pytest.fixture(autouse=True)
def fake_master(monkeypatch, db):
    monkeypatch.setenv("GOOGLE_WORKSPACE_MASTER_URL", "http://master.test")
    monkeypatch.setenv("GOOGLE_WORKSPACE_MASTER_API_TOKEN", "test-token")
    monkeypatch.setattr(master_scans, "MasterScanClient", FakeMasterClient)
    # The task opens its own warehouse connection, as in Airflow; here it is the throwaway test database.
    monkeypatch.setattr(orchestration, "warehouse_conn", lambda: psycopg2.connect(os.environ["SOLNEXUS_TEST_DATABASE_URL"]))
    FakeMasterClient.requests = []


def context(run_id: str, dag_id: str = "ingest_calendar") -> dict:
    return {"dag": SimpleNamespace(dag_id=dag_id), "run_id": run_id, "ti": SimpleNamespace(try_number=1)}


def run_row(db, run_id: str) -> tuple:
    with db.cursor() as cur:
        cur.execute("SELECT pipeline, status, counts FROM app.pipeline_runs WHERE airflow_run_id = %s", (run_id,))
        row = cur.fetchone()
    db.commit()
    return row


def test_a_successful_scan_is_recorded_as_the_pipelines_run_with_its_counts(db, run_id):
    FakeMasterClient.outcome = {"scan_id": "s-1", "mode": "full", "counts": {"inserted": 3, "inquiries_opened": 1}}

    result = ingest_tasks.run_master_scan("google_calendar", CALENDAR_INGEST, "Calendar", context(run_id))

    assert result == {"scan_id": "s-1", "mode": "full", "inserted": 3, "inquiries_opened": 1}
    assert run_row(db, run_id) == ("calendar_ingest", "succeeded", {"mode": "full", "inserted": 3, "inquiries_opened": 1})


def test_the_scan_is_requested_with_the_run_id_so_a_retry_adopts_it(db, run_id):
    FakeMasterClient.outcome = {"scan_id": "s-1", "mode": "incremental", "counts": {}}

    ingest_tasks.run_master_scan("google_calendar", CALENDAR_INGEST, "Calendar", context(run_id))

    assert FakeMasterClient.requests == [("google_calendar", f"airflow:ingest_calendar:{run_id}")]


def test_a_failure_a_person_must_fix_fails_at_once_and_names_the_source(db, run_id):
    FakeMasterClient.outcome = master_scans.ScanNeedsOperator("scan s-2 failed and needs operator action (auth_required)")

    with pytest.raises(AirflowFailException, match="^Calendar needs operator action: .*auth_required"):
        ingest_tasks.run_master_scan("google_calendar", CALENDAR_INGEST, "Calendar", context(run_id))


def test_a_failure_that_clears_with_time_is_left_to_the_tasks_retries(db, run_id):
    FakeMasterClient.outcome = master_scans.ScanRetryLater("scan s-3 failed, retry later (quota_exhausted)")

    with pytest.raises(master_scans.ScanRetryLater):
        ingest_tasks.run_master_scan("google_calendar", CALENDAR_INGEST, "Calendar", context(run_id))

    assert run_row(db, run_id)[1] == "running"  # Airflow's retry callback records 'retrying', not this task
