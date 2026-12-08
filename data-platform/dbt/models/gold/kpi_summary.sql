-- gold.kpi_summary: one row per KPI, unique on metric (gold-analytics-v1.md, "Tables").
--
-- Each KPI is computed for the last kpi_period_days before the snapshot and for the window before that, so the
-- dashboard can show the change. A KPI with no data in a window is null, not 0. Revenue is illustrative
-- (deal_value_php) and always labelled so.

{%- set s = gold_settings() %}

with bounds as (
    select
        {{ snapshot_time() }} as current_end,
        {{ snapshot_time() }} - make_interval(days => {{ s['kpi_period_days'] }}) as current_start,
        {{ snapshot_time() }} - make_interval(days => {{ 2 * s['kpi_period_days'] }}) as previous_start
),

journeys as (
    select j.*,
        case
            when j.contacted_at >= b.current_start and j.contacted_at < b.current_end then 'current'
            when j.contacted_at >= b.previous_start and j.contacted_at < b.current_start then 'previous'
        end as contact_window,
        case
            when j.closed_at >= b.current_start and j.closed_at < b.current_end then 'current'
            when j.closed_at >= b.previous_start and j.closed_at < b.current_start then 'previous'
        end as close_window
    from {{ ref('lead_journeys') }} as j
    cross join bounds as b
),

turns as (
    select t.*,
        case
            when t.started_at >= b.current_start and t.started_at < b.current_end then 'current'
            when t.started_at >= b.previous_start and t.started_at < b.current_start then 'previous'
        end as turn_window
    from {{ ref('response_turns') }} as t
    cross join bounds as b
),

windows(period) as (values ('current'), ('previous')),

values_by_window as (
    select
        w.period,
        (select count(*) from journeys where contact_window = w.period)::numeric as new_leads,
        (select percentile_cont(0.5) within group (order by first_response_business_seconds / 3600.0)
           from journeys where contact_window = w.period and first_response_at is not null) as median_first_response_hours,
        (select count(*) filter (where within_target)::numeric / nullif(count(*) filter (where not is_unanswered or is_overdue), 0)
           from turns where turn_window = w.period) as share_within_target,
        (select count(*) filter (where stage_rank >= 2)::numeric / nullif(count(*), 0)
           from journeys where contact_window = w.period) as demo_booking_rate,
        (select count(*) filter (where journey_status = 'won')::numeric
                / nullif(count(*) filter (where journey_status in ('won', 'lost')), 0)
           from journeys where close_window = w.period) as win_rate,
        (select coalesce(sum(deal_value_php), 0)::numeric from journeys
           where close_window = w.period and journey_status = 'won') as revenue_won_php
    from windows as w
),

metrics(display_order, metric, unit, higher_is_better) as (
    values
        (1, 'new_leads', 'count', true),
        (2, 'median_first_response_hours', 'business_hours', false),
        (3, 'share_within_target', 'ratio', true),
        (4, 'demo_booking_rate', 'ratio', true),
        (5, 'win_rate', 'ratio', true),
        (6, 'revenue_won_php', 'php_illustrative', true)
),

long as (
    select period, 'new_leads' as metric, new_leads as value from values_by_window
    union all select period, 'median_first_response_hours', median_first_response_hours::numeric from values_by_window
    union all select period, 'share_within_target', share_within_target from values_by_window
    union all select period, 'demo_booking_rate', demo_booking_rate from values_by_window
    union all select period, 'win_rate', win_rate from values_by_window
    union all select period, 'revenue_won_php', revenue_won_php from values_by_window
)

select
    m.display_order,
    m.metric,
    m.unit,
    m.higher_is_better,
    round(cur.value, 4) as current_value,
    round(prev.value, 4) as previous_value,
    b.current_start as period_start,
    b.current_end as period_end,
    b.previous_start
from metrics as m
cross join bounds as b
left join long as cur on cur.metric = m.metric and cur.period = 'current'
left join long as prev on prev.metric = m.metric and prev.period = 'previous'
