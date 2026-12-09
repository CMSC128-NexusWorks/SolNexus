"""Gmail -> bronze ingestion for the connected SolTech mailbox (SNX-32, scheduled in SNX-33, over HTTP since SNX-70).

The Google Workspace master (data-ingestion/google-workspace/google-workspace-master-service) does the work: it
holds the Google credentials, reads the mailbox from its checkpoint and writes bronze. This DAG asks it for a
scan through its scan API and waits for the outcome (solnexus_ingest.master_scans). Airflow keeps what
orchestration owns: the schedule, retries, the run record in app.pipeline_runs, and on success the GMAIL_BRONZE
dataset event that starts transform_bronze_to_silver. It runs hourly (Manila time, GMAIL_SYNC_SCHEDULE) once
unpaused. Airflow needs only the master's address and API token, never a Google token.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from airflow.decorators import dag, task
from airflow.operators.python import get_current_context
from airflow.timetables.trigger import CronTriggerTimetable

from solnexus_ingest.core.orchestration import GMAIL_BRONZE, SCHEDULE_TIMEZONE
from solnexus_ingest.core.runs import (
    GMAIL_INGEST,
    airflow_dag_failure_callback,
    airflow_failure_callbacks,
)

# Hourly is the data/API contract's proposed default, pending team approval and quota validation.
SCHEDULE = os.environ.get("GMAIL_SYNC_SCHEDULE") or "0 * * * *"


@dag(
    dag_id="ingest_email",
    description="Incrementally ingest the connected Gmail mailbox into bronze.raw_messages.",
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    # CronTriggerTimetable runs at the cron time itself, not at the end of the interval.
    schedule=CronTriggerTimetable(SCHEDULE, timezone=SCHEDULE_TIMEZONE),
    # No backfill of missed hours: one run resumes from the checkpoint and catches up on its own.
    catchup=False,
    # The master also refuses a second scan per account; this keeps Airflow from queueing runs into that 409.
    max_active_runs=1,
    # SNX-80: a task hung in a blocking call never fails, so a stuck run would block every later one with no alert.
    # The limit sits above the worst case with every retry used (its slowest healthy run is about 2 h, checked in
    # tests/test_dags.py), so it only ends a stuck run. The callback then marks the run failed and sends one alert.
    dagrun_timeout=timedelta(hours=3),
    on_failure_callback=airflow_dag_failure_callback(GMAIL_INGEST),
    default_args={
        # Covers failures that clear with time (used-up quota, the master briefly down). Safe because a
        # rerun resumes from the master's last committed checkpoint and bronze ignores replays.
        "retries": 2,
        "retry_delay": timedelta(minutes=5),
        "retry_exponential_backoff": True,
    },
    tags=["phase1", "ingestion", "gmail"],
    doc_md=__doc__,
)
def ingest_email():
    @task(
        execution_timeout=timedelta(minutes=30),
        # Emitted even when no new mail arrived: app tables (imports, staff edits) may still have
        # changed, and the silver build is cheap.
        outlets=[GMAIL_BRONZE],
        # Record 'retrying' / 'failed' in app.pipeline_runs, so the failure reaches the dashboard.
        **airflow_failure_callbacks(GMAIL_INGEST),
    )
    def sync_gmail() -> dict[str, int | str]:
        """Run one Gmail scan on the master and return its counts (no addresses or content, so safe in XCom)."""
        # Imported inside the task so the scheduler's frequent DAG-file parsing stays fast.
        from solnexus_ingest.ingest_tasks import run_master_scan

        return run_master_scan("gmail", GMAIL_INGEST, "Gmail", get_current_context())

    sync_gmail()


ingest_email()
