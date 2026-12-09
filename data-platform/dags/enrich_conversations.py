"""LLM conversation enrichment (FR-13, SNX-38; docs/contracts/conversation-enrichment-v1.md).

Runs after every silver publication (SILVER_PUBLISHED). extract_insights sends each lead thread whose content changed
to the configured provider (Gemini free tier for now, synthetic data only) and stores every attempt append-only in
enrichment.conversation_extractions. It never writes `app`: insights are suggestions.

Skipped, with no alert, when no API key is configured (enrichment is optional) and when nothing new was extracted.
A skip emits no ENRICHMENT_UPDATED event, which is what ends the silver -> enrichment -> silver loop.
"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from airflow.decorators import dag, task
from airflow.exceptions import AirflowFailException, AirflowSkipException
from airflow.operators.python import get_current_context

from solnexus_ingest.core.orchestration import ENRICHMENT_UPDATED, SILVER_PUBLISHED, warehouse_conn
from solnexus_ingest.core.runs import (
    CONVERSATION_ENRICH,
    airflow_dag_failure_callback,
    airflow_failure_callbacks,
)

callbacks = airflow_failure_callbacks(CONVERSATION_ENRICH)


@dag(
    dag_id="enrich_conversations",
    description="Summarise lead conversations with an LLM into append-only, versioned suggestions.",
    start_date=datetime(2026, 1, 1, tzinfo=timezone.utc),
    schedule=[SILVER_PUBLISHED],
    catchup=False,
    # Two runs would send the same threads twice before either stored its result.
    max_active_runs=1,
    # SNX-80: a task hung in a blocking call never fails, so a stuck run would block every later one with no alert.
    # The limit sits above the worst case with every retry used (its slowest healthy run is about 3½ h, checked in
    # tests/test_dags.py), so it only ends a stuck run. The callback then marks the run failed and sends one alert.
    dagrun_timeout=timedelta(hours=4),
    on_failure_callback=airflow_dag_failure_callback(CONVERSATION_ENRICH),
    default_args={
        # A provider outage or exhausted quota: try again later in the same run, then alert.
        "retries": 2,
        "retry_delay": timedelta(minutes=5),
        "retry_exponential_backoff": True,
    },
    tags=["phase2", "enrichment", "llm"],
    doc_md=__doc__,
)
def enrich_conversations():
    # The outlet fires only when the task succeeds; "nothing new" is a skip, so it does not fire.
    @task(execution_timeout=timedelta(minutes=60), outlets=[ENRICHMENT_UPDATED], **callbacks)
    def extract_insights() -> dict[str, int]:
        """Extract changed lead threads; skip when enrichment is off or nothing new was stored."""
        from solnexus_ingest.core.runs import mark_running, mark_succeeded, succeeded_counts
        from solnexus_ingest.enrichment.run import run_enrichment
        from solnexus_ingest.enrichment.settings import (
            EnrichmentSettings,
            EnrichmentSettingsError,
            build_extractor,
            require_synthetic_database,
        )

        try:
            settings = EnrichmentSettings.from_environ(os.environ)
        except EnrichmentSettingsError as exc:
            # A configuration mistake (e.g. Gemini without LLM_SYNTHETIC_DATA_ONLY=true): retrying cannot fix it.
            raise AirflowFailException(str(exc)) from exc
        if not settings.enabled:
            raise AirflowSkipException("no LLM API key configured; enrichment is off")

        context = get_current_context()
        conn = warehouse_conn()
        try:
            with conn.cursor() as cur:
                cur.execute("SELECT current_database()")
                database = cur.fetchone()[0]
            try:
                # Checked before anything is sent or recorded: the flag alone is not enough (SNX-78).
                require_synthetic_database(settings, database)
            except EnrichmentSettingsError as exc:
                raise AirflowFailException(str(exc)) from exc
            if succeeded_counts(conn, CONVERSATION_ENRICH, context["run_id"]) is not None:
                raise AirflowSkipException("this run already enriched")
            mark_running(conn, CONVERSATION_ENRICH, context["dag"].dag_id, context["run_id"], context["ti"].try_number)
            counts = run_enrichment(conn, build_extractor(settings), settings.max_threads_per_run, context["run_id"])
            mark_succeeded(conn, CONVERSATION_ENRICH, context["run_id"], counts, context["ti"].try_number)
            conn.commit()
            if counts["succeeded"] == 0:
                raise AirflowSkipException("no new insights; silver is not rebuilt")
            return counts
        finally:
            conn.close()

    extract_insights()


enrich_conversations()
