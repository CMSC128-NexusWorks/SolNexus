-- gold.response_time_weekly: ISO week (Asia/Manila) x channel, unique on (week_start, channel)
-- (gold-analytics-v1.md, "Response time"). Medians and p90 are over answered turns only; unanswered turns are counted
-- separately and never given a duration. share_within_target counts an unanswered turn already past the target as a
-- miss, and leaves out unanswered turns still inside it (their outcome is not known yet).

{%- set s = gold_settings() %}

with turns as (
    select *, channel as channel_key from {{ ref('response_turns') }}
    union all
    select *, 'all' as channel_key from {{ ref('response_turns') }}
),

channels(channel) as (
    values ('all'), ('calendly'), ('email'), ('outreach')
),

weeks as (
    select cast(week as date) as week_start
    from generate_series(
        (select min(week_start) from {{ ref('response_turns') }}),
        cast(date_trunc('week', {{ to_business_local(snapshot_time()) }}) as date),
        interval '1 week'
    ) as week
),

measured as (
    select
        week_start,
        channel_key as channel,
        count(*) as turns,
        count(*) filter (where not is_unanswered) as answered,
        count(*) filter (where is_unanswered) as unanswered,
        count(*) filter (where within_target) as within_target,
        count(*) filter (where is_overdue) as overdue,
        percentile_cont(0.5) within group (order by business_seconds) as median_business_seconds,
        percentile_cont(0.9) within group (order by business_seconds) as p90_business_seconds,
        percentile_cont(0.5) within group (order by wall_seconds) as median_wall_seconds,
        percentile_cont(0.9) within group (order by wall_seconds) as p90_wall_seconds
    from turns
    group by week_start, channel_key
)

select
    w.week_start,
    c.channel,
    coalesce(m.turns, 0) as turns,
    coalesce(m.answered, 0) as answered,
    coalesce(m.unanswered, 0) as unanswered,
    -- percentile_cont skips nulls, i.e. unanswered turns.
    round(m.median_business_seconds)::bigint as median_business_seconds,
    round(m.p90_business_seconds)::bigint as p90_business_seconds,
    round(m.median_wall_seconds)::bigint as median_wall_seconds,
    round(m.p90_wall_seconds)::bigint as p90_wall_seconds,
    round(m.within_target::numeric / nullif(m.answered + m.overdue, 0), 4) as share_within_target,
    {{ s['response_target_seconds'] }} as target_business_seconds
from weeks as w
cross join channels as c
left join measured as m on m.week_start = w.week_start and m.channel = c.channel
