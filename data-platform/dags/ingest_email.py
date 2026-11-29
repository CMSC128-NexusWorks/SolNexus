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
from airflow.exceptions import AirflowFailException
from airflow.operators.python import get_current_context
from airflow.timetables.trigger import CronTriggerTimetable

from solnexus_ingest.core.orchestration import GMAIL_BRONZE, SCHEDULE_TIMEZONE, warehouse_conn
from solnexus_ingest.core.runs import GMAIL_INGEST, airflow_failure_callbacks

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
        from solnexus_ingest.core.runs import mark_running, mark_succeeded
        from solnexus_ingest.master_scans import MasterScanClient, MasterScanSettings, ScanNeedsOperator

        context = get_current_context()
        run_id, attempt = context["run_id"], context["ti"].try_number

        conn = warehouse_conn()
        try:
            mark_running(conn, GMAIL_INGEST, context["dag"].dag_id, run_id, attempt)
            client = MasterScanClient(MasterScanSettings.from_environ(os.environ))
            # The run ID, not the try: a retry of this run adopts its own scan if it is still running, instead
            # of starting a second one or being refused as a conflict.
            scan = client.run_scan("gmail", requested_by=f"airflow:ingest_email:{run_id}")
            # Same shape app.pipeline_runs.counts had before the master existed: the sync mode plus its counts.
            counts: dict[str, int | str] = {"mode": scan["mode"], **scan["counts"]}
            # The master committed the bronze rows and checkpoint before reporting success. If this update
            # fails, the task retries, scans again, finds nothing new and records zero counts: an
            # under-count, never a duplicate.
            mark_succeeded(conn, GMAIL_INGEST, run_id, counts, attempt)
            conn.commit()
            return {"scan_id": scan["scan_id"], **counts}
        except ScanNeedsOperator as exc:
            # Revoked consent, a policy refusal, a wrong account or a rejected API token will not fix itself:
            # fail now, visibly, without burning retries (data-platform/README.md has the operator steps).
            # ScanRetryLater and anything unexpected are left to the task's normal retries.
            raise AirflowFailException(f"Gmail needs operator action: {exc}") from exc
        finally:
            conn.close()

    sync_gmail()


ingest_email()
