"""DAG integrity: every DAG file imports cleanly and keeps its schedule and safety settings."""

from datetime import timedelta
from pathlib import Path

import pytest
from airflow.models import DagBag
from airflow.timetables.datasets import DatasetOrTimeSchedule
from airflow.timetables.trigger import CronTriggerTimetable

from solnexus_ingest.core.orchestration import CALENDAR_BRONZE, ENRICHMENT_UPDATED, GMAIL_BRONZE, SILVER_PUBLISHED
from solnexus_ingest.master_scans import MasterScanSettings

DAGS_DIR = Path(__file__).resolve().parents[1] / "dags"


@pytest.fixture(scope="module")
def dagbag() -> DagBag:
    return DagBag(dag_folder=str(DAGS_DIR), include_examples=False)


def test_dags_import_without_errors(dagbag):
    assert dagbag.import_errors == {}
    assert set(dagbag.dag_ids) == {
        "ingest_email",
        "ingest_calendar",
        "transform_bronze_to_silver",
        "transform_silver_to_gold",
        "enrich_conversations",
    }


def worst_case(task) -> timedelta:
    """Longest a task can take with every retry used: each try runs to its execution_timeout, then waits its delay.

    With exponential backoff Airflow waits retry_delay * 2**n plus a jitter of up to that much again, so the bound
    used here is twice the base backoff.
    """
    delays = [
        task.retry_delay * (2 ** (attempt + 1) if task.retry_exponential_backoff else 1)
        for attempt in range(task.retries)
    ]
    if task.max_retry_delay:
        delays = [min(delay, task.max_retry_delay) for delay in delays]
    return task.execution_timeout * (task.retries + 1) + sum(delays, timedelta())


def test_every_dag_fails_and_alerts_a_stuck_run_but_never_a_slow_healthy_one(dagbag):
    # SNX-80: a hung task never fails on its own, so no task callback alerts and max_active_runs=1 blocks every later
    # run. dagrun_timeout ends such a run; its on_failure_callback marks it failed and sends the alert.
    for dag in dagbag.dags.values():
        assert dag.on_failure_callback, dag.dag_id
        assert dag.dagrun_timeout, dag.dag_id
        # The tasks run one after another, so the slowest healthy run is the sum of their worst cases.
        assert dag.dagrun_timeout > sum((worst_case(task) for task in dag.tasks), timedelta()), dag.dag_id


def test_ingest_email_runs_hourly_one_at_a_time(dagbag):
    dag = dagbag.dags["ingest_email"]  # parsed DAG; get_dag() would need the metadata DB

    assert dag.max_active_runs == 1  # overlapping runs would race on the checkpoint
    assert not dag.catchup
    assert isinstance(dag.timetable, CronTriggerTimetable)
    assert dag.timetable.summary == "0 * * * *"
    assert [t.task_id for t in dag.tasks] == ["sync_gmail"]


def test_ingest_email_triggers_silver_and_records_failures(dagbag):
    task = dagbag.dags["ingest_email"].get_task("sync_gmail")

    assert task.outlets == [GMAIL_BRONZE]
    assert task.on_retry_callback and task.on_failure_callback
    assert task.retries == 2


def test_ingest_email_stops_waiting_for_the_master_before_airflow_kills_the_task(dagbag):
    # Ending the wait first turns a slow scan into a clear "retry later" whose retry adopts the running scan,
    # instead of an execution timeout with no explanation.
    task = dagbag.dags["ingest_email"].get_task("sync_gmail")
    settings = MasterScanSettings(base_url="http://unused", api_token="unused")

    assert settings.wait_timeout_seconds + 60 <= task.execution_timeout.total_seconds()


def test_ingest_email_no_longer_imports_the_master_code():
    # Airflow talks to the master over HTTP only (SNX-70); importing its `services` package would bring back
    # the shared mount and Google credentials in Airflow.
    source = (DAGS_DIR / "ingest_email.py").read_text(encoding="utf-8")

    assert "from services" not in source and "import services" not in source


def test_silver_runs_after_ingestion_and_hourly_as_a_fallback(dagbag):
    dag = dagbag.dags["transform_bronze_to_silver"]

    assert isinstance(dag.timetable, DatasetOrTimeSchedule)
    condition = dag.timetable.dataset_condition
    # Either ingest triggers silver: an "any" condition, not "all" (which a plain list would mean).
    assert type(condition).__name__ == "DatasetAny"
    # New AI insights (FR-13) rebuild silver too, so the dashboard shows them.
    assert sorted(uri for uri, _ in condition.iter_datasets()) == sorted(
        [GMAIL_BRONZE.uri, CALENDAR_BRONZE.uri, ENRICHMENT_UPDATED.uri]
    )
    assert dag.max_active_runs == 1  # runs share the silver_build staging schema


def test_silver_publishes_only_after_the_build(dagbag):
    dag = dagbag.dags["transform_bronze_to_silver"]
    build, publish = dag.get_task("build_silver"), dag.get_task("publish_silver")

    assert publish.upstream_task_ids == {"build_silver"}
    for task in (build, publish):
        assert task.on_retry_callback and task.on_failure_callback
        assert task.retries == 2


def test_only_a_successful_silver_publication_announces_new_silver(dagbag):
    dag = dagbag.dags["transform_bronze_to_silver"]

    assert dag.get_task("publish_silver").outlets == [SILVER_PUBLISHED]
    assert dag.get_task("build_silver").outlets == []


def test_gold_runs_after_every_silver_publication_one_at_a_time(dagbag):
    dag = dagbag.dags["transform_silver_to_gold"]

    assert [uri for uri, _ in dag.timetable.dataset_condition.iter_datasets()] == [SILVER_PUBLISHED.uri]
    assert dag.max_active_runs == 1 and not dag.catchup  # runs share the gold_build staging schema
    build, publish = dag.get_task("build_gold"), dag.get_task("publish_gold")
    assert publish.upstream_task_ids == {"build_gold"}
    for task in (build, publish):
        assert task.on_retry_callback and task.on_failure_callback
        assert task.retries == 2


def test_ingest_calendar_runs_hourly_a_quarter_after_gmail_one_at_a_time(dagbag):
    dag = dagbag.dags["ingest_calendar"]

    assert dag.max_active_runs == 1 and not dag.catchup
    assert isinstance(dag.timetable, CronTriggerTimetable) and dag.timetable.summary == "15 * * * *"
    assert [t.task_id for t in dag.tasks] == ["sync_calendar"]


def test_ingest_calendar_triggers_silver_and_records_failures(dagbag):
    task = dagbag.dags["ingest_calendar"].get_task("sync_calendar")

    assert task.outlets == [CALENDAR_BRONZE]
    assert task.on_retry_callback and task.on_failure_callback and task.retries == 2


def test_ingest_calendar_stops_waiting_for_the_master_before_airflow_kills_the_task(dagbag):
    task = dagbag.dags["ingest_calendar"].get_task("sync_calendar")
    settings = MasterScanSettings(base_url="http://unused", api_token="unused")

    assert settings.wait_timeout_seconds + 60 <= task.execution_timeout.total_seconds()


def test_ingest_calendar_talks_to_the_master_over_http_only():
    source = (DAGS_DIR / "ingest_calendar.py").read_text(encoding="utf-8")

    assert "from services" not in source and "import services" not in source


def test_enrichment_runs_after_silver_and_announces_only_new_insights(dagbag):
    dag = dagbag.dags["enrich_conversations"]

    assert [uri for uri, _ in dag.timetable.dataset_condition.iter_datasets()] == [SILVER_PUBLISHED.uri]
    assert dag.max_active_runs == 1 and not dag.catchup
    task = dag.get_task("extract_insights")
    # Emitted only on success; "nothing new" is a skip, which ends the silver -> enrichment loop.
    assert task.outlets == [ENRICHMENT_UPDATED]
    assert task.on_retry_callback and task.on_failure_callback and task.retries == 2
