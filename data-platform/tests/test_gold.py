"""Gold publication (FR-15): built as of silver's snapshot, rebuilt if silver moves mid-build, swapped atomically.

The build/stamp/swap mechanics are shared with silver and covered in test_silver.py; these tests cover what is gold's
own. dbt is replaced by a fake that creates the required tables, so no dbt project or silver data is needed.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest

from solnexus_ingest import gold, silver
from solnexus_ingest.core.runs import GOLD_PUBLISH, SILVER_PUBLISH, mark_running, mark_succeeded


def execute(db, statement, params=None):
    with db.cursor() as cur:
        cur.execute(statement, params)
        rows = cur.fetchall() if cur.description else None
    db.commit()
    return rows


def publish_silver_at(db, data_as_of: datetime) -> None:
    """Record a silver publication, as publish_silver would, with the given snapshot time."""
    run_id = f"test__silver_{uuid.uuid4().hex}"
    mark_running(db, SILVER_PUBLISH, "transform_bronze_to_silver", run_id, attempt=1)
    mark_succeeded(db, SILVER_PUBLISH, run_id, {}, attempt=1, data_as_of=data_as_of)
    db.commit()


def fake_dbt(db, seen: list[datetime], during=None):
    """A stand-in for `dbt build --selector gold`: records the snapshot it was given and creates the marts."""

    def run(as_of: datetime) -> dict[str, int]:
        seen.append(as_of)
        execute(db, f"DROP SCHEMA IF EXISTS {gold.BUILD_SCHEMA} CASCADE")
        execute(db, f"CREATE SCHEMA {gold.BUILD_SCHEMA}")
        for table in gold.REQUIRED_TABLES:
            execute(db, f"CREATE TABLE {gold.BUILD_SCHEMA}.{table} AS SELECT 1 AS one")
        if during is not None:
            during(len(seen))
        return {"success": len(gold.REQUIRED_TABLES)}

    return run


@pytest.fixture
def run_id(db) -> str:
    rid = f"test__gold_{uuid.uuid4().hex}"
    mark_running(db, GOLD_PUBLISH, "transform_silver_to_gold", rid, attempt=1)
    yield rid
    execute(db, f"DROP SCHEMA IF EXISTS {gold.BUILD_SCHEMA} CASCADE")


def test_gold_is_built_and_published_as_of_silvers_snapshot(db, run_id):
    # A snapshot unique to this test, later than any other test's, so app.pipeline_status picks it.
    silver_as_of = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=1)
    publish_silver_at(db, silver_as_of)
    seen: list[datetime] = []

    counts = gold.build(db, run_id, fake_dbt(db, seen))
    gold.publish(db, run_id, counts, attempt=1)

    assert seen == [silver_as_of]
    status, data_as_of = execute(
        db,
        "SELECT status, data_as_of FROM app.pipeline_runs WHERE pipeline = %s AND airflow_run_id = %s",
        (GOLD_PUBLISH, run_id),
    )[0]
    assert (status, data_as_of) == ("succeeded", silver_as_of)
    assert execute(db, "SELECT count(*) FROM gold.lead_journeys")[0][0] == 1


def test_a_silver_published_mid_build_makes_gold_rebuild_from_it(db, run_id):
    first = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=2)
    second = first + timedelta(minutes=30)
    publish_silver_at(db, first)
    seen: list[datetime] = []

    def silver_moves_during_the_first_build(build_number: int) -> None:
        if build_number == 1:
            publish_silver_at(db, second)

    counts = gold.build(db, run_id, fake_dbt(db, seen, during=silver_moves_during_the_first_build))
    gold.publish(db, run_id, counts, attempt=1)

    assert seen == [first, second]
    data_as_of = execute(
        db, "SELECT data_as_of FROM app.pipeline_runs WHERE pipeline = %s AND airflow_run_id = %s", (GOLD_PUBLISH, run_id)
    )[0][0]
    assert data_as_of == second


def test_a_build_that_never_settles_is_dropped_and_not_publishable(db, run_id):
    base = datetime.now(timezone.utc).replace(microsecond=0) + timedelta(days=3)
    publish_silver_at(db, base)
    seen: list[datetime] = []

    def silver_moves_every_time(build_number: int) -> None:
        publish_silver_at(db, base + timedelta(minutes=build_number))

    with pytest.raises(gold.SilverMovedError):
        gold.build(db, run_id, fake_dbt(db, seen, during=silver_moves_every_time), max_attempts=2)

    assert len(seen) == 2
    assert execute(db, "SELECT 1 FROM pg_namespace WHERE nspname = %s", (gold.BUILD_SCHEMA,)) == []


def test_gold_and_silver_never_share_a_lock_or_a_schema():
    assert gold.BUILD_LOCK_KEY != silver.BUILD_LOCK_KEY
    assert {gold.GOLD.live_schema, gold.GOLD.build_schema, gold.GOLD.previous_schema}.isdisjoint(
        {silver.LIVE_SCHEMA, silver.BUILD_SCHEMA, silver.PREVIOUS_SCHEMA}
    )


def test_gold_dbt_vars_read_the_published_silver():
    as_of = datetime(2026, 12, 8, 4, 0, tzinfo=timezone.utc)

    variables = gold.dbt_vars(as_of, {})

    # No silver_schema: refs to silver models must resolve to the live `silver`, never silver_build.
    assert variables == {"gold_schema": "gold_build", "as_of": "2026-12-08T04:00:00+00:00"}


def test_gold_settings_override_the_dbt_defaults_when_set():
    environ = {"GOLD_DEAL_VALUE_PHP": " 200000 ", "GOLD_RESPONSE_TARGET_BUSINESS_HOURS": "", "GOLD_KPI_PERIOD_DAYS": "7"}

    variables = gold.dbt_vars(datetime(2026, 12, 8, tzinfo=timezone.utc), environ)

    assert variables["deal_value_php"] == "200000"
    assert variables["kpi_period_days"] == "7"
    assert "response_target_business_hours" not in variables
