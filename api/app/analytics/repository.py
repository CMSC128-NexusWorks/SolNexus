"""Read the published gold analytics (FR-15; docs/contracts/gold-analytics-v1.md, "API").

Rules:
- Gold is read as-is. The only arithmetic here is summing gold's monthly counts over the window the dashboard asks
  for (3, 6 or 12 months) and the ratios of those sums. Every metric's definition lives in dbt, where it is tested.
- Each endpoint reads everything in ONE SQL statement. A statement sees one snapshot, so if transform_silver_to_gold
  swaps in a new gold mid-request, a response never mixes two builds. (The request's transaction is READ COMMITTED
  and already used by the session check, so it can't be switched to REPEATABLE READ.)
- Before gold's first publication the endpoints answer 200 with empty sections and a null published_at, without
  touching gold, so the dashboard says "not built yet" instead of showing zeros. After a publication a missing gold
  table is an operator problem: 503 data_unavailable, never a 500 with SQL in it.
- Windows are computed in the business timezone recorded in gold.build_info, from gold's as_of (not now()), so the
  "last 6 months" are the 6 months gold describes.
"""

from __future__ import annotations

import json
from datetime import datetime, timezone

from sqlalchemy import text
from sqlalchemy.exc import ProgrammingError

from app.core.config import settings
from app.errors import ApiError

GOLD_PIPELINE = "gold_publish"
UNDEFINED_TABLE = "42P01"

PUBLICATION = """
    SELECT last_succeeded_at, last_succeeded_data_as_of, last_run_status
    FROM app.pipeline_status WHERE pipeline = :pipeline
"""

# The window's first cohort month: the month of gold's as_of, in the business timezone, minus (months - 1).
WINDOW = """
    window_start AS (
        SELECT (date_trunc('month', b.as_of AT TIME ZONE b.business_timezone)
                - make_interval(months => CAST(:months AS integer) - 1))::date AS start_month
        FROM gold.build_info AS b
    )
"""

# One statement, one snapshot (module docstring). Each json_agg section mirrors a gold table; coalesce turns "no
# rows" into [] rather than null.
OVERVIEW = f"""
    WITH {WINDOW},
    funnel_sums AS (
        SELECT f.channel, f.stage_number, f.stage, sum(f.journeys_reached)::bigint AS reached
        FROM gold.funnel_monthly AS f, window_start AS w
        WHERE f.cohort_month >= w.start_month
        GROUP BY f.channel, f.stage_number, f.stage
    ),
    funnel AS (
        SELECT channel, stage_number, stage, reached,
            -- Ratios of the window's sums. Null, never 0, when the denominator is 0 (gold's "unknown is null").
            round(reached::numeric / nullif(first_value(reached) OVER stages, 0), 4) AS rate_of_cohort,
            round(reached::numeric / nullif(lag(reached) OVER stages, 0), 4) AS rate_from_previous
        FROM funnel_sums
        WINDOW stages AS (PARTITION BY channel ORDER BY stage_number)
    ),
    lost AS (
        SELECT l.lost_reason, sum(l.journeys)::bigint AS journeys
        FROM gold.lost_reasons AS l, window_start AS w
        WHERE l.close_month >= w.start_month
        GROUP BY l.lost_reason
    )
    SELECT json_build_object(
        'settings', (SELECT row_to_json(b) FROM gold.build_info AS b),
        'window_start_month', (SELECT start_month FROM window_start),
        'kpis', (SELECT coalesce(json_agg(k ORDER BY k.display_order), '[]') FROM gold.kpi_summary AS k),
        'funnel', (SELECT coalesce(json_agg(f ORDER BY f.channel, f.stage_number), '[]') FROM funnel AS f),
        'speed_to_lead', (SELECT coalesce(json_agg(s ORDER BY s.channel, s.bucket_order), '[]')
                          FROM gold.speed_to_lead AS s),
        'lost_reasons', (SELECT coalesce(json_agg(l ORDER BY l.journeys DESC, l.lost_reason), '[]') FROM lost AS l),
        'objections', (SELECT coalesce(json_agg(o ORDER BY o.journeys DESC, o.objection), '[]')
                       FROM gold.objections AS o),
        'heatmap', (SELECT coalesce(json_agg(h ORDER BY h.isodow, h.hour), '[]') FROM gold.inbound_heatmap AS h),
        'coverage', (SELECT coalesce(json_agg(c ORDER BY c.display_order), '[]') FROM gold.data_coverage AS c)
    )
"""

RESPONSE_TIMES = """
    SELECT coalesce(json_agg(r ORDER BY r.week_start, r.channel), '[]')
    FROM gold.response_time_weekly AS r, gold.build_info AS b
    -- The ISO week of gold's as_of and the (weeks - 1) before it, in the business timezone.
    WHERE r.week_start >= date_trunc('week', b.as_of AT TIME ZONE b.business_timezone)::date
                          - 7 * (CAST(:weeks AS integer) - 1)
"""

AT_RISK = """
    SELECT coalesce(json_agg(a ORDER BY a.waited_business_seconds DESC, a.lead_id), '[]')
    FROM (SELECT * FROM gold.leads_at_risk ORDER BY waited_business_seconds DESC, lead_id LIMIT :limit) AS a
"""

# The section shapes before gold's first publication (module docstring).
EMPTY_OVERVIEW = dict(
    settings=None,
    window_start_month=None,
    kpis=[],
    kpi_period=None,
    funnel=[],
    channels=[],
    speed_to_lead=[],
    lost_reasons=[],
    objections=[],
    heatmap=[],
    coverage=[],
)


def publication(conn) -> dict:
    """Gold's publication: when it was swapped in (published_at) and which silver snapshot it describes (as_of)."""
    row = conn.execute(text(PUBLICATION), {"pipeline": GOLD_PIPELINE}).mappings().first() or {}
    as_of = row.get("last_succeeded_data_as_of")
    now = datetime.now(timezone.utc)
    return dict(
        published_at=row.get("last_succeeded_at"),
        as_of=as_of,
        last_run_status=row.get("last_run_status"),
        # Same threshold as the leads' freshness warning: the data gold describes is older than staff expect.
        is_stale=bool(as_of and (now - as_of).total_seconds() > settings.pipeline_stale_after_minutes * 60),
        stale_after_minutes=settings.pipeline_stale_after_minutes,
    )


def read_gold(conn, statement: str, params: dict):
    """Run one gold statement and return its single JSON value. A missing gold table is 503, not 500."""
    try:
        value = conn.execute(text(statement), params).scalar_one()
    except ProgrammingError as exc:
        if getattr(exc.orig, "sqlstate", None) == UNDEFINED_TABLE:
            raise ApiError(503, "data_unavailable", "Analytics are temporarily unavailable. Please retry.") from exc
        raise
    # psycopg returns json as Python objects already; a str only if the driver's json loader is off.
    return json.loads(value) if isinstance(value, str) else value


def channel_comparison(funnel: list[dict]) -> list[dict]:
    """Demo booking vs email inquiry (and outreach): leads, demos booked and won per first-touch channel.

    Read straight from the window's funnel rows (stages 1, 2 and 5); rates are null when a channel has no leads.
    """
    by_channel: dict[str, dict[str, int]] = {}
    for row in funnel:
        if row["channel"] == "all":
            continue
        by_channel.setdefault(row["channel"], {})[row["stage"]] = row["reached"]
    result = []
    for channel, reached in sorted(by_channel.items()):
        leads = reached.get("contacted", 0)
        demos, won = reached.get("demo_booked", 0), reached.get("won", 0)
        result.append(
            dict(
                channel=channel,
                leads=leads,
                demo_booked=demos,
                won=won,
                demo_booking_rate=round(demos / leads, 4) if leads else None,
                win_rate=round(won / leads, 4) if leads else None,
            )
        )
    return result


def overview(conn, months: int) -> dict:
    pub = publication(conn)
    base = dict(publication=pub, is_demo_data=settings.demo_data_label)
    if pub["published_at"] is None:
        return dict(base, **EMPTY_OVERVIEW)
    data = read_gold(conn, OVERVIEW, {"months": months})
    kpis = data["kpis"]
    # Every KPI row carries the same windows; lift them out once.
    kpi_period = (
        {key: kpis[0][key] for key in ("period_start", "period_end", "previous_start")} if kpis else None
    )
    for kpi in kpis:
        for key in ("period_start", "period_end", "previous_start", "display_order"):
            kpi.pop(key, None)
    return dict(
        base,
        settings=data["settings"],
        window_start_month=data["window_start_month"],
        kpis=kpis,
        kpi_period=kpi_period,
        funnel=data["funnel"],
        channels=channel_comparison(data["funnel"]),
        speed_to_lead=data["speed_to_lead"],
        lost_reasons=data["lost_reasons"],
        objections=data["objections"],
        heatmap=data["heatmap"],
        coverage=[{k: v for k, v in row.items() if k != "display_order"} for row in data["coverage"]],
    )


def response_times(conn, weeks: int) -> dict:
    pub = publication(conn)
    if pub["published_at"] is None:
        return dict(publication=pub, items=[])
    return dict(publication=pub, items=read_gold(conn, RESPONSE_TIMES, {"weeks": weeks}))


def at_risk(conn, limit: int) -> dict:
    pub = publication(conn)
    if pub["published_at"] is None:
        return dict(publication=pub, items=[])
    return dict(publication=pub, items=read_gold(conn, AT_RISK, {"limit": limit}))
