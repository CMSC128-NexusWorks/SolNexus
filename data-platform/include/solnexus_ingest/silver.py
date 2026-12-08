"""Build silver with dbt in a staging schema and publish it atomically (SNX-33).

dbt builds every silver model into silver_build, and publish() swaps that schema in as silver only after the whole
build passed, committing the 'succeeded' run row in the same transaction. The mechanics (stamp, lock, swap) are shared
with gold and documented in solnexus_ingest.core.publication; this module holds what is silver's own.

"Now" in silver's rules (upcoming meetings, how long a lead has waited: SNX-73) is the build's snapshot time, the
same data_as_of that becomes published_at, passed to dbt as the `as_of` variable. Every row of one publication
then agrees with the published_at staff see. The follow-up thresholds may be overridden per environment
(FOLLOW_UP_* settings, see dbt_vars); dbt validates them and fails the build on a bad value.

Nothing outside silver may depend on its tables, because the swap drops the previous schema with CASCADE. Gold
therefore copies what it needs into plain tables of its own.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from datetime import datetime

from solnexus_ingest.core.publication import (
    BuildInProgressError,
    DbtBuildError,
    SchemaPublication,
    StaleBuildError,
    run_dbt,
    summarize_run_results,
)
from solnexus_ingest.core.runs import SILVER_PUBLISH

__all__ = [
    "BUILD_LOCK_KEY",
    "BUILD_SCHEMA",
    "LIVE_SCHEMA",
    "PREVIOUS_SCHEMA",
    "REQUIRED_TABLES",
    "SILVER",
    "BuildInProgressError",
    "DbtBuildError",
    "StaleBuildError",
    "build",
    "dbt_vars",
    "publish",
    "reset_build_schema",
    "run_dbt_build",
    "stamp_build",
    "summarize_run_results",
]

LIVE_SCHEMA = "silver"
BUILD_SCHEMA = "silver_build"
PREVIOUS_SCHEMA = "silver_previous"
# Published relations the API reads. A build missing one of them is never swapped in.
REQUIRED_TABLES = ("interactions", "meetings", "leads")
# Advisory lock held by every silver build (whole session) and swap (its transaction). Any constant works as
# long as nothing else in the database uses it; this one is "SNX3" in ASCII.
BUILD_LOCK_KEY = 0x534E5833
# Optional settings that override the lead follow-up thresholds (dbt var -> environment variable). Unset or empty
# keeps dbt_project.yml's default; dbt validates every value (macros/follow_up_thresholds.sql).
FOLLOW_UP_SETTINGS = {
    "reply_owed_after_hours": "FOLLOW_UP_REPLY_OWED_AFTER_HOURS",
    "prospect_quiet_after_days": "FOLLOW_UP_PROSPECT_QUIET_AFTER_DAYS",
    "suggest_close_after_days": "FOLLOW_UP_SUGGEST_CLOSE_AFTER_DAYS",
}

SILVER = SchemaPublication(
    live_schema=LIVE_SCHEMA,
    build_schema=BUILD_SCHEMA,
    previous_schema=PREVIOUS_SCHEMA,
    required_tables=REQUIRED_TABLES,
    pipeline=SILVER_PUBLISH,
    lock_key=BUILD_LOCK_KEY,
)

# The silver publication's steps, under the names the DAG and tests use.
reset_build_schema = SILVER.reset_build_schema
stamp_build = SILVER.stamp_build
publish = SILVER.publish


def build(conn, airflow_run_id: str, run_dbt_at) -> dict[str, int]:
    """Rebuild silver_build as of the database's current time and stamp it if it passed.

    run_dbt_at receives the build's snapshot time and is normally `lambda as_of: run_dbt_build(project_dir, as_of)`;
    tests pass a fake.
    """
    return SILVER.build(conn, airflow_run_id, run_dbt_at)


def dbt_vars(as_of: datetime, environ: Mapping[str, str]) -> dict[str, str]:
    """The --vars of a silver build: where to build, the snapshot time, and any threshold overrides."""
    variables = {"silver_schema": BUILD_SCHEMA, "as_of": as_of.isoformat()}
    for var, setting in FOLLOW_UP_SETTINGS.items():
        value = environ.get(setting, "").strip()
        if value:
            variables[var] = value
    return variables


def run_dbt_build(
    project_dir: str, as_of: datetime, timeout_seconds: int = 1200, environ: Mapping[str, str] | None = None
) -> dict[str, int]:
    """Run the silver models and tests (`--selector silver`) into silver_build as of the snapshot time."""
    return run_dbt(
        project_dir, "silver", dbt_vars(as_of, os.environ if environ is None else environ), timeout_seconds
    )
