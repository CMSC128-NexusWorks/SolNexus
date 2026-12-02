"""The task body every ingest DAG shares: one scan on the Google Workspace master, recorded as a pipeline run.

ingest_email (source "gmail", pipeline gmail_ingest) and ingest_calendar (source "google_calendar", pipeline
calendar_ingest, SNX-72) differ only in those names and their schedules, so the scan-and-record logic lives here once
and the two DAGs cannot drift apart:

1. mark the run 'running' in app.pipeline_runs,
2. ask the master for a scan with requested_by = "airflow:<dag_id>:<run_id>": the run ID, not the try, so a retry of
   this run adopts its own scan if it is still running instead of starting a second one or getting a 409,
3. on success, record the sync mode plus counts and commit,
4. on a failure a person must fix (revoked consent, a policy refusal, a wrong account, a rejected API token), fail
   at once with AirflowFailException instead of burning retries. ScanRetryLater and anything unexpected are left
   to the task's normal retries.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from typing import Any

from airflow.exceptions import AirflowFailException


def run_master_scan(source: str, pipeline: str, label: str, context: Mapping[str, Any]) -> dict[str, int | str]:
    """Run one scan of `source` and record it as `pipeline`. Returns its counts (safe for XCom: no addresses).

    label names the source in failure messages ("Gmail needs operator action: ..."), which reach the dashboard.
    """
    # Imported here, not at module level, so the scheduler's frequent DAG-file parsing stays fast and does not
    # need the Postgres provider.
    from solnexus_ingest.core.orchestration import warehouse_conn
    from solnexus_ingest.core.runs import mark_running, mark_succeeded
    from solnexus_ingest.master_scans import MasterScanClient, MasterScanSettings, ScanNeedsOperator

    dag_id, run_id, attempt = context["dag"].dag_id, context["run_id"], context["ti"].try_number
    conn = warehouse_conn()
    try:
        mark_running(conn, pipeline, dag_id, run_id, attempt)
        client = MasterScanClient(MasterScanSettings.from_environ(os.environ))
        scan = client.run_scan(source, requested_by=f"airflow:{dag_id}:{run_id}")
        # The shape app.pipeline_runs.counts has always had: the sync mode plus its counts.
        counts: dict[str, int | str] = {"mode": scan["mode"], **scan["counts"]}
        # The master committed the bronze rows and the cursor before reporting success. If this update fails, the
        # task retries, scans again, finds nothing new and records zero counts: an under-count, never a duplicate.
        mark_succeeded(conn, pipeline, run_id, counts, attempt)
        conn.commit()
        return {"scan_id": scan["scan_id"], **counts}
    except ScanNeedsOperator as exc:
        raise AirflowFailException(f"{label} needs operator action: {exc}") from exc
    finally:
        conn.close()
