-- gold.funnel_monthly: cohort month x channel x stage, unique on (cohort_month, channel, stage)
-- (gold-analytics-v1.md, "Funnel stages").
--
-- A cohort is the journeys first contacted in one Asia/Manila calendar month. journeys_reached counts the cohort's
-- journeys whose furthest stage is this stage or later ("reached this stage or beyond"), so the funnel never rises
-- from one stage to the next. Every month from the first cohort to the snapshot's month, every channel ('all'
-- included) and every stage gets a row, so an empty month shows 0 journeys and null rates, never a missing bar.
-- Rates with a zero denominator are null, not 0 (gold principle "unknown is null").

with journeys as (
    select * from {{ ref('lead_journeys') }}
    where cohort_month is not null
),

stages(stage_number, stage) as (
    values (1, 'contacted'), (2, 'demo_booked'), (3, 'demo_held'), (4, 'proposal_sent'), (5, 'won')
),

channels(channel) as (
    values ('all'), ('calendly'), ('email'), ('outreach')
),

months as (
    select cast(month as date) as cohort_month
    from generate_series(
        (select min(cohort_month) from journeys),
        cast(date_trunc('month', {{ to_business_local(snapshot_time()) }}) as date),
        interval '1 month'
    ) as month
),

journey_channels as (
    -- Each journey counts in its own channel and in 'all'.
    select *, channel as channel_key from journeys
    union all
    select *, 'all' as channel_key from journeys
),

stage_times as (
    select
        jc.cohort_month,
        jc.channel_key as channel,
        st.stage_number,
        jc.stage_rank >= st.stage_number as reached,
        -- Time from the previous stage, only where both stages carry a time and they are in order.
        case st.stage_number
            when 2 then jc.demo_booked_at - jc.contacted_at
            when 3 then jc.demo_held_at - jc.demo_booked_at
            when 4 then jc.proposal_sent_at - jc.demo_held_at
            when 5 then jc.won_at - jc.proposal_sent_at
        end as from_previous
    from journey_channels as jc
    cross join stages as st
),

counted as (
    select
        cohort_month,
        channel,
        stage_number,
        count(*) filter (where reached) as journeys_reached,
        percentile_cont(0.5) within group (order by extract(epoch from from_previous) / 86400.0)
            filter (where reached and from_previous >= interval '0') as median_days_from_previous
    from stage_times
    group by cohort_month, channel, stage_number
),

grid as (
    select
        m.cohort_month,
        c.channel,
        st.stage_number,
        st.stage,
        coalesce(n.journeys_reached, 0) as journeys_reached,
        n.median_days_from_previous
    from months as m
    cross join channels as c
    cross join stages as st
    left join counted as n
        on n.cohort_month = m.cohort_month and n.channel = c.channel and n.stage_number = st.stage_number
)

select
    cohort_month,
    channel,
    stage_number,
    stage,
    journeys_reached,
    first_value(journeys_reached) over cohort as cohort_size,
    round(journeys_reached::numeric / nullif(first_value(journeys_reached) over cohort, 0), 4) as rate_of_cohort,
    case when stage_number > 1 then
        round(journeys_reached::numeric / nullif(lag(journeys_reached) over cohort, 0), 4)
    end as rate_from_previous,
    round(median_days_from_previous::numeric, 1) as median_days_from_previous
from grid
window cohort as (partition by cohort_month, channel order by stage_number)
