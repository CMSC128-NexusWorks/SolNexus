"""Analytics API (FR-15; gold-analytics-v1.md "API") and the lead `insight` object (FR-13).

The test helper can't compile gold's dbt SQL (it needs macros and vars), so these tests create gold tables with
synthetic rows in the test's rolled-back transaction. Their columns copy dbt's gold models
(data-platform/dbt/models/gold/gold.yml); the dbt unit tests own the metric definitions, these own the API shape.
"""

import pytest
from sqlalchemy import text

from test_leads import db  # noqa: F401 - db is a fixture used by name

GOLD_TABLES = {
    "build_info": """as_of timestamptz, built_at timestamptz, business_timezone text, business_day_start_hour int,
        business_day_end_hour int, business_last_isodow int, response_target_business_hours numeric,
        deal_value_php int, speed_to_lead_maturity_days int, kpi_period_days int""",
    "kpi_summary": """display_order int, metric text, unit text, higher_is_better boolean, current_value numeric,
        previous_value numeric, period_start timestamptz, period_end timestamptz, previous_start timestamptz""",
    "funnel_monthly": """cohort_month date, channel text, stage_number int, stage text, journeys_reached bigint,
        cohort_size bigint, rate_of_cohort numeric, rate_from_previous numeric, median_days_from_previous numeric""",
    "speed_to_lead": "bucket_order int, bucket text, channel text, journeys bigint, won bigint, lost bigint, win_rate numeric",
    "lost_reasons": "close_month date, lost_reason text, journeys bigint",
    "objections": "objection text, journeys bigint, lost_journeys bigint, won_journeys bigint, open_journeys bigint",
    "inbound_heatmap": "isodow int, hour int, first_contacts bigint, inbound_messages bigint",
    "data_coverage": "display_order int, check_name text, description text, affected bigint",
    "response_time_weekly": """week_start date, channel text, turns bigint, answered bigint, unanswered bigint,
        median_business_seconds bigint, p90_business_seconds bigint, median_wall_seconds bigint,
        p90_wall_seconds bigint, share_within_target numeric, target_business_seconds int""",
    "leads_at_risk": """record_type text, lead_id uuid, display_name text, contact_person text, channel text,
        current_stage text, waiting_since timestamptz, waited_business_seconds bigint, waited_wall_seconds bigint,
        target_business_seconds int, illustrative_value_php int""",
}
STAGES = ["contacted", "demo_booked", "demo_held", "proposal_sent", "won"]
# Manila month starts relative to now: this month, and one 8 months back that a 6-month window must leave out.
THIS_MONTH = "date_trunc('month', now() AT TIME ZONE 'Asia/Manila')::date"
OLD_MONTH = f"({THIS_MONTH} - interval '8 months')::date"


def create_gold(conn):
    # In production the first gold swap creates the schema (like silver's); the migrations don't.
    conn.execute(text("CREATE SCHEMA IF NOT EXISTS gold"))
    for name, columns in GOLD_TABLES.items():
        conn.execute(text(f"DROP TABLE IF EXISTS gold.{name}"))
        conn.execute(text(f"CREATE TABLE gold.{name} ({columns})"))


def publish_gold(conn):
    conn.execute(
        text(
            """INSERT INTO app.pipeline_runs(pipeline,dag_id,airflow_run_id,status,started_at,finished_at,data_as_of)
            VALUES ('gold_publish','transform_silver_to_gold',gen_random_uuid()::text,'succeeded',
                    clock_timestamp(),clock_timestamp(),clock_timestamp())"""
        )
    )


def funnel_rows(conn, month_sql, channel, reached):
    for number, (stage, count) in enumerate(zip(STAGES, reached), start=1):
        conn.execute(
            text(
                f"""INSERT INTO gold.funnel_monthly(cohort_month,channel,stage_number,stage,journeys_reached,cohort_size)
                VALUES ({month_sql}, :channel, :number, :stage, :count, :cohort)"""
            ),
            dict(channel=channel, number=number, stage=stage, count=count, cohort=reached[0]),
        )


@pytest.fixture
def gold(db):
    """A published gold with a small, hand-countable synthetic dataset."""
    create_gold(db)
    db.execute(
        text(
            """INSERT INTO gold.build_info VALUES (now(), now(), 'Asia/Manila', 8, 18, 6, 4, 150000, 30, 30);
            INSERT INTO gold.kpi_summary VALUES
              (1,'new_leads','count',true,12,9, now()-interval '30 days', now(), now()-interval '60 days'),
              (5,'win_rate','ratio',true,0.25,null, now()-interval '30 days', now(), now()-interval '60 days');
            INSERT INTO gold.speed_to_lead VALUES (1,'under_1h','all',8,4,2,0.5), (5,'no_reply','all',3,0,3,0);
            INSERT INTO gold.objections VALUES ('price',5,2,1,2), ('internet_reliability',7,1,2,4);
            INSERT INTO gold.inbound_heatmap VALUES (1,9,2,5), (6,20,1,1);
            INSERT INTO gold.data_coverage VALUES (1,'untimed_messages','Messages without a time',0);"""
        )
    )
    db.execute(
        text(
            f"""INSERT INTO gold.lost_reasons VALUES ({THIS_MONTH},'price',2), ({THIS_MONTH},'no_response',3),
            ({OLD_MONTH},'price',9)"""
        )
    )
    # This month: 10 email leads, 4 book a demo, 3 hold it, 2 get a proposal, 1 wins; 6 Calendly leads, all book.
    funnel_rows(db, THIS_MONTH, "email", [10, 4, 3, 2, 1])
    funnel_rows(db, THIS_MONTH, "calendly", [6, 6, 5, 3, 2])
    funnel_rows(db, THIS_MONTH, "all", [16, 10, 8, 5, 3])
    # Eight months ago: outside a 6-month window, inside a 12-month one.
    funnel_rows(db, OLD_MONTH, "all", [20, 0, 0, 0, 0])
    db.execute(
        text(
            f"""INSERT INTO gold.response_time_weekly(week_start,channel,turns,answered,unanswered,
                median_business_seconds,share_within_target,target_business_seconds) VALUES
              (date_trunc('week', now() AT TIME ZONE 'Asia/Manila')::date, 'all', 5, 4, 1, 3600, 0.75, 14400),
              (date_trunc('week', now() AT TIME ZONE 'Asia/Manila')::date - 70, 'all', 2, 2, 0, 90000, 0, 14400)"""
        )
    )
    for waited in (20000, 90000, 50000):
        db.execute(
            text(
                """INSERT INTO gold.leads_at_risk VALUES ('inquiry', gen_random_uuid(), null, 'Synthetic Contact',
                'email', 'contacted', now() - interval '2 days', :waited, :waited, 14400, 150000)"""
            ),
            {"waited": waited},
        )
    publish_gold(db)
    return db


def test_before_the_first_gold_build_every_section_is_empty_not_zero(db, signed_in):
    # No gold_publish success (the rolled-back transaction keeps other tests' runs out).
    db.execute(text("DELETE FROM app.pipeline_runs WHERE pipeline = 'gold_publish'"))

    body = signed_in.get("/api/v1/analytics/overview").json()

    assert body["publication"]["published_at"] is None and body["is_demo_data"] is False
    assert body["kpis"] == [] and body["funnel"] == [] and body["settings"] is None
    assert signed_in.get("/api/v1/analytics/at-risk").json()["items"] == []


def test_overview_sums_the_window_and_derives_rates_from_the_sums(gold, signed_in):
    body = signed_in.get("/api/v1/analytics/overview?months=6").json()

    assert body["publication"]["published_at"] is not None and body["publication"]["is_stale"] is False
    assert body["settings"]["deal_value_php"] == 150000
    everyone = [row for row in body["funnel"] if row["channel"] == "all"]
    assert [row["reached"] for row in everyone] == [16, 10, 8, 5, 3]  # the 8-month-old cohort is outside
    assert everyone[1]["rate_of_cohort"] == 0.625 and everyone[1]["rate_from_previous"] == 0.625
    assert everyone[0]["rate_from_previous"] is None  # no stage before "contacted"
    email = next(row for row in body["channels"] if row["channel"] == "email")
    assert email == dict(channel="email", leads=10, demo_booked=4, won=1, demo_booking_rate=0.4, win_rate=0.1)
    assert body["lost_reasons"] == [{"lost_reason": "no_response", "journeys": 3}, {"lost_reason": "price", "journeys": 2}]
    assert [o["objection"] for o in body["objections"]] == ["internet_reliability", "price"]
    assert body["kpis"][0] == dict(metric="new_leads", unit="count", higher_is_better=True, current_value=12, previous_value=9)
    assert body["kpis"][1]["previous_value"] is None  # unknown stays null
    assert set(body["kpi_period"]) == {"period_start", "period_end", "previous_start"}
    assert body["coverage"] == [{"check_name": "untimed_messages", "description": "Messages without a time", "affected": 0}]


def test_a_longer_window_includes_older_cohorts(gold, signed_in):
    everyone = [r for r in signed_in.get("/api/v1/analytics/overview?months=12").json()["funnel"] if r["channel"] == "all"]

    assert everyone[0]["reached"] == 36
    assert everyone[1]["rate_of_cohort"] == round(10 / 36, 4)


def test_response_times_cover_the_requested_weeks_oldest_first(gold, signed_in):
    assert len(signed_in.get("/api/v1/analytics/response-times?weeks=4").json()["items"]) == 1
    items = signed_in.get("/api/v1/analytics/response-times?weeks=12").json()["items"]
    assert [row["median_business_seconds"] for row in items] == [90000, 3600]


def test_leads_at_risk_come_longest_wait_first_up_to_the_limit(gold, signed_in):
    items = signed_in.get("/api/v1/analytics/at-risk?limit=2").json()["items"]

    assert [row["waited_business_seconds"] for row in items] == [90000, 50000]
    assert items[0]["illustrative_value_php"] == 150000


@pytest.mark.parametrize(
    "path",
    [
        "/api/v1/analytics/overview?months=0",
        "/api/v1/analytics/overview?months=13",
        "/api/v1/analytics/response-times?weeks=3",
        "/api/v1/analytics/response-times?weeks=53",
        "/api/v1/analytics/at-risk?limit=0",
        "/api/v1/analytics/at-risk?limit=101",
    ],
)
def test_out_of_range_parameters_are_rejected(db, signed_in, path):
    assert signed_in.get(path).status_code == 422


def test_a_published_gold_with_a_missing_table_is_503_not_500(db, signed_in):
    for name in GOLD_TABLES:
        db.execute(text(f"DROP TABLE IF EXISTS gold.{name}"))
    publish_gold(db)

    response = signed_in.get("/api/v1/analytics/overview")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "data_unavailable" and "gold." not in response.text


def test_demo_data_is_labelled_only_when_configured(gold, signed_in, monkeypatch):
    from app.core.config import settings

    monkeypatch.setattr(settings, "demo_data_label", True)
    assert signed_in.get("/api/v1/analytics/overview").json()["is_demo_data"] is True
