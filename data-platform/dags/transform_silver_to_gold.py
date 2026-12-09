"""dbt silver -> gold analytics build and atomic publication (FR-15, SNX-40).

Runs after every silver publication (SILVER_PUBLISHED dataset), so the dashboard's analytics always describe the
silver staff currently see. build_gold runs `dbt build --selector gold` into gold_build as of silver's snapshot time;
publish_gold swaps it in as gold and marks the gold_publish run 'succeeded' in one transaction
(solnexus_ingest.gold). A failed gold build keeps the previous gold tables and never affects silver: the two layers
are separate pipelines with separate locks.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from airflow.decorators import dag, task
from airflow.exceptions import AirflowFailException, AirflowSkipException
from airflow.operators.python import get_current_context

from solnexus_ingest.core.orchestration import SILVER_PUBLISHED, warehouse_conn
from solnexus_ingest.core.runs import (
    GOLD_PUBLISH,
    airflow_dag_failure_callback,
    airflow_failure_callbacks,
)

DBT_PROJECT_DIR = os.environ.get("DBT_PROJECT_DIR") or "/opt/airflow/dbt"

callbacks = airflow_failure_callbacks(GOLD_PUBLISH)


@dag(
    dag_id="transform_silver_to_gold",
    description="Build gold analytics from the published silver and publish them atomically.",
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    schedule=[SILVER_PUBLISHED],
    catchup=False,
    # Runs share the gold_build schema. A silver publication during a run queues the next run, which builds from it.
    max_active_runs=1,
    # SNX-80: a task hung in a blocking call never fails, so a stuck run would block every later one with no alert.
    # The limit sits above the worst case with every retry used (its slowest healthy run is about 2¼ h, checked in
    # tests/test_dags.py), so it only ends a stuck run. The callback then marks the run failed and sends one alert.
    dagrun_timeout=timedelta(hours=3),
    on_failure_callback=airflow_dag_failure_callback(GOLD_PUBLISH),
    default_args={
        # Transient failures only (database restart, lock timeout during the swap). A failed gold test fails at once.
        "retries": 2,
        "retry_delay": timedelta(minutes=2),
        "retry_exponential_backoff": True,
    },
    tags=["phase2", "transform", "dbt", "gold"],
    doc_md=__doc__,
)
def transform_silver_to_gold():
    @task(execution_timeout=timedelta(minutes=30), **callbacks)
    def build_gold() -> dict[str, int]:
        """Run dbt build --selector gold into gold_build; return dbt node counts by status."""
        from solnexus_ingest.core.publication import DbtBuildError
        from solnexus_ingest.core.runs import mark_running, succeeded_counts
        from solnexus_ingest.gold import build, run_dbt_build, silver_published_at

        context = get_current_context()
        conn = warehouse_conn()
        try:
            if succeeded_counts(conn, GOLD_PUBLISH, context["run_id"]) is not None:
                raise AirflowSkipException("this run already published gold")
            with conn.cursor() as cur:
                silver_exists = silver_published_at(cur) is not None
            conn.rollback()
            if not silver_exists:
                # A manual trigger before the first silver: nothing to describe yet. Skipped before mark_running,
                # so no run row is left 'running' and no alert is sent.
                raise AirflowSkipException("silver has not been published yet; nothing to build gold from")
            mark_running(conn, GOLD_PUBLISH, context["dag"].dag_id, context["run_id"], context["ti"].try_number)
            return build(conn, context["run_id"], lambda as_of: run_dbt_build(DBT_PROJECT_DIR, as_of))
        except DbtBuildError as exc:
            if exc.tests_only:
                # A gold test failed on this data; rebuilding the same data cannot help.
                raise AirflowFailException(str(exc)) from exc
            raise
        finally:
            conn.close()

    @task(execution_timeout=timedelta(minutes=5), **callbacks)
    def publish_gold(build_counts: dict[str, int]) -> dict[str, int]:
        """Swap gold_build in as gold and record the publication with silver's snapshot time."""
        from solnexus_ingest.core.publication import StaleBuildError
        from solnexus_ingest.gold import publish

        context = get_current_context()
        conn = warehouse_conn()
        try:
            return publish(conn, context["run_id"], build_counts, context["ti"].try_number)
        except StaleBuildError as exc:
            raise AirflowFailException(str(exc)) from exc
        finally:
            conn.close()

    publish_gold(build_gold())


transform_silver_to_gold()
