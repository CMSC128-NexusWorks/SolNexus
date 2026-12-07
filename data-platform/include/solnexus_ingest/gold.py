"""Build gold analytics from the published silver and publish them atomically (FR-15, SNX-40).

Gold describes the same instant as the silver it was built from (gold-analytics-v1.md, "One instant"): its snapshot
time is silver's publication time (app.pipeline_status.last_succeeded_data_as_of for silver_publish), passed to dbt as
`as_of`, and recorded as gold's own data_as_of. The dbt run selects only gold (`--selector gold`) and does not pass
silver_schema, so every ref() to a silver model resolves to the published `silver` schema, never to silver_build.

Race with a newer silver. A silver publication can be swapped in while gold is being built, and then some gold tables
would come from the old silver and some from the new one. The build therefore re-reads silver's publication time
after dbt finishes; if it moved, the build is discarded and redone against the new silver (MAX_BUILD_ATTEMPTS). The
newer silver publication also queues another gold run, so nothing is lost if the attempts run out.

The build, stamp, lock and swap are shared with silver (solnexus_ingest.core.publication). Gold has its own schemas and
lock key, so a gold build never blocks silver. Gold tables are plain tables, never views, because silver's swap drops
silver_previous with CASCADE.
"""

from __future__ import annotations

import logging
import os
from collections.abc import Callable, Mapping
from datetime import datetime

from psycopg2.extensions import connection as Connection
from psycopg2.extensions import cursor as Cursor

from solnexus_ingest.core.publication import SchemaPublication, run_dbt
from solnexus_ingest.core.runs import GOLD_PUBLISH, SILVER_PUBLISH

log = logging.getLogger(__name__)

BUILD_SCHEMA = "gold_build"
# The marts the API reads (gold-analytics-v1.md, "Tables"). A build missing one is never swapped in. The internal
# int_* attribution tables are built and published too, but the API never reads them.
REQUIRED_TABLES = (
    "lead_journeys",
    "response_turns",
    "funnel_monthly",
    "response_time_weekly",
    "speed_to_lead",
    "lost_reasons",
    "objections",
    "kpi_summary",
    "leads_at_risk",
    "inbound_heatmap",
    "data_coverage",
    "build_info",
)
# "SNX4" in ASCII: one key above silver's "SNX3", so the two layers never wait on each other.
BUILD_LOCK_KEY = 0x534E5834
# A build discarded because silver moved is redone at most this many times in one task try.
MAX_BUILD_ATTEMPTS = 3
# Optional settings that override the gold dbt vars (gold-analytics-v1.md, "Settings"). Unset or empty keeps the
# dbt_project.yml default; dbt validates every value (macros/gold_settings.sql) and fails the build on a bad one.
GOLD_SETTINGS = {
    "business_timezone": "GOLD_BUSINESS_TIMEZONE",
    "business_day_start_hour": "GOLD_BUSINESS_DAY_START_HOUR",
    "business_day_end_hour": "GOLD_BUSINESS_DAY_END_HOUR",
    "business_last_isodow": "GOLD_BUSINESS_LAST_ISODOW",
    "response_target_business_hours": "GOLD_RESPONSE_TARGET_BUSINESS_HOURS",
    "deal_value_php": "GOLD_DEAL_VALUE_PHP",
    "speed_to_lead_maturity_days": "GOLD_SPEED_TO_LEAD_MATURITY_DAYS",
    "kpi_period_days": "GOLD_KPI_PERIOD_DAYS",
}

GOLD = SchemaPublication(
    live_schema="gold",
    build_schema=BUILD_SCHEMA,
    previous_schema="gold_previous",
    required_tables=REQUIRED_TABLES,
    pipeline=GOLD_PUBLISH,
    lock_key=BUILD_LOCK_KEY,
)

publish = GOLD.publish
reset_build_schema = GOLD.reset_build_schema


class SilverNotPublishedError(RuntimeError):
    """No silver publication exists yet, so there is nothing for gold to describe. The DAG skips the run."""


class SilverMovedError(RuntimeError):
    """A newer silver was swapped in while gold was building, so the build may mix two snapshots. Transient."""


def silver_published_at(cur: Cursor) -> datetime | None:
    """The snapshot time of the live silver (its published_at), or None before the first publication."""
    cur.execute(
        "SELECT last_succeeded_data_as_of FROM app.pipeline_status WHERE pipeline = %s", (SILVER_PUBLISH,)
    )
    row = cur.fetchone()
    return row[0] if row else None


def _silver_snapshot(cur: Cursor) -> datetime:
    published_at = silver_published_at(cur)
    if published_at is None:
        raise SilverNotPublishedError("silver has not been published yet; nothing to build gold from")
    return published_at


def _silver_unchanged(cur: Cursor, as_of: datetime) -> None:
    if silver_published_at(cur) != as_of:
        raise SilverMovedError("a newer silver was published during the gold build")


def build(
    conn: Connection,
    airflow_run_id: str,
    run_dbt_at: Callable[[datetime], dict[str, int]],
    max_attempts: int = MAX_BUILD_ATTEMPTS,
) -> dict[str, int]:
    """Rebuild gold_build as of silver's publication time and stamp it if it passed and silver did not move.

    run_dbt_at receives the snapshot time and is normally `lambda as_of: run_dbt_build(project_dir, as_of)`; tests
    pass a fake. Raises SilverNotPublishedError before the first silver publication.
    """
    for attempt in range(1, max_attempts + 1):
        try:
            return GOLD.build(
                conn, airflow_run_id, run_dbt_at, snapshot=_silver_snapshot, verify_snapshot=_silver_unchanged
            )
        except SilverMovedError:
            if attempt == max_attempts:
                raise
            log.info("silver moved during gold build attempt %d; rebuilding against the new silver", attempt)
    raise AssertionError("unreachable")  # the loop either returns or raises


def dbt_vars(as_of: datetime, environ: Mapping[str, str]) -> dict[str, str]:
    """The --vars of a gold build: where to build, the snapshot time, and any setting overrides.

    silver_schema is deliberately absent: gold reads the published silver, never silver_build.
    """
    variables = {"gold_schema": BUILD_SCHEMA, "as_of": as_of.isoformat()}
    for var, setting in GOLD_SETTINGS.items():
        value = environ.get(setting, "").strip()
        if value:
            variables[var] = value
    return variables


def run_dbt_build(
    project_dir: str, as_of: datetime, timeout_seconds: int = 1200, environ: Mapping[str, str] | None = None
) -> dict[str, int]:
    """Run the gold models and tests (`--selector gold`) into gold_build as of silver's snapshot time."""
    return run_dbt(project_dir, "gold", dbt_vars(as_of, os.environ if environ is None else environ), timeout_seconds)
