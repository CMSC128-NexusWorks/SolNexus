"""Record pipeline run status in app.pipeline_runs (SNX-33).

One row per (pipeline, Airflow run_id). A task marks it 'running' when it starts. Task callbacks
mark it 'retrying' or 'failed'. The last task marks it 'succeeded', in the same transaction as the
work it reports: the checkpoint commit is already durable for Gmail, and the schema swap for silver.
attempt is the try number of the task that last set the status: the try that succeeded, or the one
whose failure is shown. Every write records it, so it never mixes one task's tries with another's.

A 'succeeded' row is final: no later write moves it back. Otherwise an operator clearing a finished task,
or a retry after a commit whose task then died, would rewrite a real publication as 'running' or
'failed', and published_at would move backwards while the published data stayed live.
Airflow's UI stays the operator's detailed view. This table is the small, stable summary the API
reads for the dashboard (app.pipeline_status).

Error summaries reach the dashboard, so they must never carry record values. A PostgreSQL error is
reduced to its class, SQLSTATE and constraint name: even its primary message can quote the rejected
value (`invalid input syntax for type uuid: "..."`). Any other error keeps its class and first line,
with quoted text masked, because messages like FileNotFoundError's or KeyError's quote their subject.
Connector errors are written without quotes (status codes, Google reasons, dbt node IDs), so they stay
readable. Full tracebacks stay in the Airflow task log.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Callable, Mapping
from datetime import datetime
from typing import Any

import psycopg2
from psycopg2.extensions import connection as Connection
from psycopg2.extras import Json

log = logging.getLogger(__name__)

GMAIL_INGEST = "gmail_ingest"
CALENDAR_INGEST = "calendar_ingest"
SILVER_PUBLISH = "silver_publish"
# Phase 2 (migration 0034): gold analytics publication (FR-15) and LLM conversation enrichment (FR-13).
GOLD_PUBLISH = "gold_publish"
CONVERSATION_ENRICH = "conversation_enrich"

ERROR_SUMMARY_MAX = 300
# A single- or double-quoted span, the usual way exception messages embed the value they choke on.
_QUOTED = re.compile(r"'[^']*'|\"[^\"]*\"")


def summarize_error(exc: BaseException | None) -> str | None:
    """A dashboard-safe one-line summary: see the module docstring for what is kept."""
    if exc is None:
        return None
    name = type(exc).__name__
    if isinstance(exc, psycopg2.Error):
        parts = [f"SQLSTATE {exc.pgcode}"] if exc.pgcode else []
        constraint = getattr(exc.diag, "constraint_name", None)
        if constraint:
            parts.append(f"constraint {constraint}")
        return f"{name} ({', '.join(parts)})" if parts else name
    first_line = (str(exc).strip().splitlines() or [""])[0]
    first_line = _QUOTED.sub("<redacted>", first_line)
    summary = f"{name}: {first_line}" if first_line else name
    return summary[:ERROR_SUMMARY_MAX]


def succeeded_counts(conn: Connection, pipeline: str, airflow_run_id: str) -> dict[str, Any] | None:
    """The recorded counts if this run already succeeded, else None. Does not commit."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT counts FROM app.pipeline_runs WHERE pipeline = %s AND airflow_run_id = %s AND status = 'succeeded'",
            (pipeline, airflow_run_id),
        )
        row = cur.fetchone()
    return row[0] if row else None


def mark_running(conn: Connection, pipeline: str, dag_id: str, airflow_run_id: str, attempt: int) -> None:
    """Create the run row, or reset it for a retry. Leaves a succeeded row as it is. Commits."""
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO app.pipeline_runs (pipeline, dag_id, airflow_run_id, status, attempt)
            VALUES (%s, %s, %s, 'running', %s)
            ON CONFLICT (pipeline, airflow_run_id) DO UPDATE
               SET status = 'running', attempt = EXCLUDED.attempt, finished_at = NULL, error_summary = NULL
             WHERE app.pipeline_runs.status <> 'succeeded'
            """,
            (pipeline, dag_id, airflow_run_id, attempt),
        )
    conn.commit()


def mark_succeeded(
    conn: Connection,
    pipeline: str,
    airflow_run_id: str,
    counts: Mapping[str, Any],
    attempt: int,
    data_as_of: datetime | None = None,
) -> None:
    """Mark the run succeeded. Does NOT commit, so the caller can commit it with the work it reports.

    If the run already succeeded (a cleared rerun), the first success and its counts are kept.
    data_as_of is required for silver_publish and gold_publish (the build's snapshot time) and must be None
    otherwise (a CHECK constraint enforces this).
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            UPDATE app.pipeline_runs
               SET status = 'succeeded', attempt = %s, finished_at = now(), counts = %s, error_summary = NULL,
                   data_as_of = %s
             WHERE pipeline = %s AND airflow_run_id = %s AND status <> 'succeeded'
            """,
            (attempt, Json(dict(counts)), data_as_of, pipeline, airflow_run_id),
        )
        if cur.rowcount == 0 and succeeded_counts(conn, pipeline, airflow_run_id) is None:
            # mark_running always runs first in the same DAG run, so a missing row is a wiring bug.
            raise RuntimeError(f"no {pipeline} run row for this Airflow run; was mark_running called?")


def mark_unfinished(
    conn: Connection,
    pipeline: str,
    dag_id: str,
    airflow_run_id: str,
    *,
    attempt: int,
    will_retry: bool,
    error: BaseException | None,
) -> None:
    """Mark the run 'retrying' or 'failed' with a safe error summary. Leaves a succeeded row. Commits.

    Upserts in case the failure happened before mark_running could write the row, e.g. the token file
    was missing or the warehouse was briefly unreachable at task start.
    """
    status = "retrying" if will_retry else "failed"
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO app.pipeline_runs (pipeline, dag_id, airflow_run_id, status, attempt, finished_at, error_summary)
            VALUES (%s, %s, %s, %s, %s, CASE WHEN %s = 'failed' THEN now() END, %s)
            ON CONFLICT (pipeline, airflow_run_id) DO UPDATE
               SET status = EXCLUDED.status, attempt = EXCLUDED.attempt, finished_at = EXCLUDED.finished_at,
                   error_summary = EXCLUDED.error_summary
             WHERE app.pipeline_runs.status <> 'succeeded'
            """,
            (pipeline, dag_id, airflow_run_id, status, attempt, status, summarize_error(error)),
        )
    conn.commit()


# Why a whole DAG run failed, from the `reason` Airflow 2.10 puts in a DAG-level callback's context. Fixed wording, no
# record values: it reaches the dashboard and the alert email.
DAG_RUN_FAILURE_REASONS = {
    "timed_out": "the run passed its time limit (dagrun_timeout)",
    "task_failure": "a task failed",
}


def dag_run_failure_summary(reason: str | None) -> str:
    """The safe error summary for a whole-run failure."""
    return DAG_RUN_FAILURE_REASONS.get(reason or "", "the run failed")


def mark_run_failed(conn: Connection, pipeline: str, dag_id: str, airflow_run_id: str, *, error_summary: str) -> None:
    """Mark the whole run 'failed' (SNX-80), e.g. after dagrun_timeout, when no task callback has. Commits.

    Leaves a 'succeeded' row (see the module docstring) and a 'failed' one: a task that failed first already wrote
    the more useful summary. The attempt is kept, or 1 for a run that never wrote a row.
    """
    with conn.cursor() as cur:
        cur.execute(
            """
            INSERT INTO app.pipeline_runs (pipeline, dag_id, airflow_run_id, status, finished_at, error_summary)
            VALUES (%s, %s, %s, 'failed', now(), %s)
            ON CONFLICT (pipeline, airflow_run_id) DO UPDATE
               SET status = 'failed', finished_at = EXCLUDED.finished_at, error_summary = EXCLUDED.error_summary
             WHERE app.pipeline_runs.status NOT IN ('succeeded', 'failed')
            """,
            (pipeline, dag_id, airflow_run_id, error_summary),
        )
    conn.commit()


def airflow_dag_failure_callback(pipeline: str) -> Callable[[dict], None]:
    """The DAG-level on_failure_callback (SNX-80): mark the run failed and send its one alert.

    Needed for a run that fails with no task failing, which today means dagrun_timeout: a task hung inside a blocking
    call never reaches its own execution_timeout, so no task callback runs, the run shows 'running' forever and, with
    max_active_runs=1, every later run waits behind it. When a task did fail first, this changes nothing: its row is
    already 'failed' and the alert claim for the run is already taken. Never raises, like the task callbacks.
    """

    def on_dag_failure(context: dict) -> None:
        try:
            from solnexus_ingest.core.orchestration import warehouse_conn

            conn = warehouse_conn()
            try:
                mark_run_failed(
                    conn,
                    pipeline,
                    context["dag"].dag_id,
                    context["run_id"],
                    error_summary=dag_run_failure_summary(context.get("reason")),
                )
            finally:
                conn.close()
        except Exception:  # noqa: BLE001 - see docstring
            log.exception("could not record the %s run as failed", pipeline)
        from solnexus_ingest.core.alerts import send_failure_alert

        send_failure_alert(context, pipeline, whole_run=True)

    return on_dag_failure


def airflow_failure_callbacks(pipeline: str) -> dict[str, Callable[[dict], None]]:
    """on_retry_callback / on_failure_callback task arguments that record the run's state.

    The failure callback also sends the one alert email for the run (core/alerts.py, pipeline-alerts-v1.md).

    The callbacks run after the task's exception, in the task's own process. They must never raise:
    a callback error would only hide the real failure in the log, and the run row is a summary.
    """

    def record(context: dict, will_retry: bool) -> None:
        try:
            from solnexus_ingest.core.orchestration import warehouse_conn

            conn = warehouse_conn()
            try:
                mark_unfinished(
                    conn,
                    pipeline,
                    context["dag"].dag_id,
                    context["run_id"],
                    attempt=context["ti"].try_number,
                    will_retry=will_retry,
                    error=context.get("exception"),
                )
            finally:
                conn.close()
        except Exception:  # noqa: BLE001 - see docstring
            log.exception("could not record %s run status", pipeline)

    def record_final_failure(context: dict) -> None:
        record(context, will_retry=False)
        # FR-18 / SNX-42: email only here, after the last retry. on_retry_callback never alerts, so a transient
        # failure that later succeeds sends nothing. Imported lazily: alerts imports summarize_error from this module.
        # send_failure_alert never raises, and it is called even if recording the run status failed above.
        from solnexus_ingest.core.alerts import send_failure_alert

        send_failure_alert(context, pipeline)

    return {
        "on_retry_callback": lambda context: record(context, will_retry=True),
        "on_failure_callback": record_final_failure,
    }
