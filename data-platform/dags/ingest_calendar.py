"""Google Calendar -> bronze ingestion for SolTech's bookings (SNX-72; FR-22).

SolTech's demo bookings go from its website through Calendly into Google Calendar. The Google Workspace master reads
the calendar incrementally and writes bronze.raw_calendar_events (one row per event version), the per-event
resolution and booking inquiries; this DAG only asks it for a scan and waits (solnexus_ingest.ingest_tasks), as
ingest_email does for Gmail.

It is its own DAG, not a task in ingest_email (architecture decision 3): a Gmail outage does not stop bookings, and
each source keeps its own schedule, retries and run status (pipeline calendar_ingest in app.pipeline_status). It runs
hourly at :15 Manila time by default (CALENDAR_SYNC_SCHEDULE), a quarter hour after Gmail so the two scans do not
start together, once unpaused. On success it emits CALENDAR_BRONZE, which starts transform_bronze_to_silver.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from airflow.decorators import dag, task
from airflow.operators.python import get_current_context
from airflow.timetables.trigger import CronTriggerTimetable

from solnexus_ingest.core.orchestration import CALENDAR_BRONZE, SCHEDULE_TIMEZONE
from solnexus_ingest.core.runs import (
    CALENDAR_INGEST,
    airflow_dag_failure_callback,
    airflow_failure_callbacks,
)

SCHEDULE = os.environ.get("CALENDAR_SYNC_SCHEDULE") or "15 * * * *"


@dag(
    dag_id="ingest_calendar",
    description="Incrementally ingest SolTech's Google Calendar bookings into bronze.raw_calendar_events.",
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    schedule=CronTriggerTimetable(SCHEDULE, timezone=SCHEDULE_TIMEZONE),
    # No backfill of missed hours: one run resumes from the sync token and catches up on its own.
    catchup=False,
    # The master refuses a second calendar scan per account; this keeps Airflow from queueing runs into that 409.
    max_active_runs=1,
    # SNX-80: a task hung in a blocking call never fails, so a stuck run would block every later one with no alert.
    # The limit sits above the worst case with every retry used (its slowest healthy run is about 2 h, checked in
    # tests/test_dags.py), so it only ends a stuck run. The callback then marks the run failed and sends one alert.
    dagrun_timeout=timedelta(hours=3),
    on_failure_callback=airflow_dag_failure_callback(CALENDAR_INGEST),
    default_args={
        # Covers failures that clear with time (used-up quota, the master briefly down). Safe because a rerun
        # resumes from the master's last committed sync token and bronze ignores versions it holds.
        "retries": 2,
        "retry_delay": timedelta(minutes=5),
        "retry_exponential_backoff": True,
    },
    tags=["phase1", "ingestion", "calendar"],
    doc_md=__doc__,
)
def ingest_calendar():
    @task(
        execution_timeout=timedelta(minutes=30),
        # Emitted even when nothing changed: app tables may have, and the silver build is cheap.
        outlets=[CALENDAR_BRONZE],
        # Record 'retrying' / 'failed' in app.pipeline_runs, so a failing calendar ingest reaches the dashboard.
        **airflow_failure_callbacks(CALENDAR_INGEST),
    )
    def sync_calendar() -> dict[str, int | str]:
        """Run one calendar scan on the master and return its counts (no addresses or content, so safe in XCom)."""
        from solnexus_ingest.ingest_tasks import run_master_scan

        return run_master_scan("google_calendar", CALENDAR_INGEST, "Calendar", get_current_context())

    sync_calendar()


ingest_calendar()
