"""dbt bronze/app -> silver build and atomic publication (SNX-33).

Runs after every successful ingest_email or ingest_calendar run (GMAIL_BRONZE or CALENDAR_BRONZE dataset),
and also hourly at :30 Manila time (SILVER_REFRESH_SCHEDULE). The hourly run means spreadsheet imports and staff
edits in app.* reach silver even while both ingestions are down, e.g. waiting for re-consent.

build_silver runs `dbt build` into silver_build. publish_silver swaps that schema in and marks the run
'succeeded' in one transaction (solnexus_ingest.silver). A failed build or failed dbt test leaves the
previous silver tables and published_at as they were, and the run shows 'failed' in
app.pipeline_status and the Airflow UI.

A successful publish emits the SILVER_PUBLISHED dataset, which starts transform_silver_to_gold (gold analytics).
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from airflow.decorators import dag, task
from airflow.exceptions import AirflowFailException, AirflowSkipException
from airflow.operators.python import get_current_context
from airflow.timetables.datasets import DatasetOrTimeSchedule
from airflow.timetables.trigger import CronTriggerTimetable

from solnexus_ingest.core.orchestration import (
    CALENDAR_BRONZE,
    ENRICHMENT_UPDATED,
    GMAIL_BRONZE,
    SCHEDULE_TIMEZONE,
    SILVER_PUBLISHED,
    warehouse_conn,
)
from solnexus_ingest.core.runs import (
    SILVER_PUBLISH,
    airflow_dag_failure_callback,
    airflow_failure_callbacks,
)

DBT_PROJECT_DIR = os.environ.get("DBT_PROJECT_DIR") or "/opt/airflow/dbt"
# Offset from ingest_email's :00, so the fallback does not start next to a dataset-triggered run.
FALLBACK_SCHEDULE = os.environ.get("SILVER_REFRESH_SCHEDULE") or "30 * * * *"

callbacks = airflow_failure_callbacks(SILVER_PUBLISH)


@dag(
    dag_id="transform_bronze_to_silver",
    description="Build silver with dbt in a staging schema and publish it atomically.",
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    schedule=DatasetOrTimeSchedule(
        timetable=CronTriggerTimetable(FALLBACK_SCHEDULE, timezone=SCHEDULE_TIMEZONE),
        # `|`, not a list: a list waits until ALL datasets update, so a Gmail-only hour would never rebuild silver.
        # Silver rebuilds after either ingest (architecture decision 3: one ingest DAG per source).
        # New AI insights (ENRICHMENT_UPDATED, FR-13) also rebuild silver, so the dashboard shows them.
        datasets=(GMAIL_BRONZE | CALENDAR_BRONZE | ENRICHMENT_UPDATED),
    ),
    catchup=False,
    # Two runs would build into and swap the same staging schema. Later triggers queue instead.
    max_active_runs=1,
    # SNX-80: a task hung in a blocking call never fails, so a stuck run would block every later one with no alert.
    # The limit sits above the worst case with every retry used (its slowest healthy run is about 2¼ h, checked in
    # tests/test_dags.py), so it only ends a stuck run. The callback then marks the run failed and sends one alert.
    dagrun_timeout=timedelta(hours=3),
    on_failure_callback=airflow_dag_failure_callback(SILVER_PUBLISH),
    default_args={
        # For transient failures (database restart, lock timeout during the swap). A failed dbt test
        # fails at once instead (see build_silver), because rebuilding the same data cannot fix it.
        "retries": 2,
        "retry_delay": timedelta(minutes=2),
        "retry_exponential_backoff": True,
    },
    tags=["phase1", "transform", "dbt"],
    doc_md=__doc__,
)
def transform_bronze_to_silver():
    @task(execution_timeout=timedelta(minutes=30), **callbacks)
    def build_silver() -> dict[str, int]:
        """Run dbt build into silver_build; return dbt node counts by status."""
        from solnexus_ingest.core.runs import mark_running, succeeded_counts
        from solnexus_ingest.silver import DbtBuildError, build, run_dbt_build

        context = get_current_context()
        conn = warehouse_conn()
        try:
            if succeeded_counts(conn, SILVER_PUBLISH, context["run_id"]) is not None:
                # A cleared task on a run that already published: rebuilding would leave a build that
                # no publish may swap in, so skip (publish_silver is skipped with it).
                raise AirflowSkipException("this run already published silver")
            mark_running(conn, SILVER_PUBLISH, context["dag"].dag_id, context["run_id"], context["ti"].try_number)
            return build(conn, context["run_id"], lambda as_of: run_dbt_build(DBT_PROJECT_DIR, as_of))
        except DbtBuildError as exc:
            if exc.tests_only:
                # The data broke a silver contract test. Retrying rebuilds the same data, so fail now
                # and leave the run visibly failed for an operator (data-platform/README.md).
                raise AirflowFailException(str(exc)) from exc
            raise
        finally:
            conn.close()

    # SILVER_PUBLISHED starts gold and enrichment. Airflow emits it only when this task succeeds, so a failed or
    # stale build never triggers them.
    @task(execution_timeout=timedelta(minutes=5), outlets=[SILVER_PUBLISHED], **callbacks)
    def publish_silver(build_counts: dict[str, int]) -> dict[str, int]:
        """Swap silver_build in as silver and record the publication."""
        from solnexus_ingest.silver import StaleBuildError, publish

        context = get_current_context()
        conn = warehouse_conn()
        try:
            return publish(conn, context["run_id"], build_counts, context["ti"].try_number)
        except StaleBuildError as exc:
            # silver_build is someone else's build; only rerunning build_silver can fix that.
            raise AirflowFailException(str(exc)) from exc
        finally:
            conn.close()

    publish_silver(build_silver())


transform_bronze_to_silver()
