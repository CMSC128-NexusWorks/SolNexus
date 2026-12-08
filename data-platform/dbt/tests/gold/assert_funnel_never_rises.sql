-- The funnel is monotonic (gold-analytics-v1.md, "Skipped stages count as passed"): within a cohort and channel, no
-- stage may have more journeys than the stage before it. Any row returned is a failure.
select cohort_month, channel, stage_number, journeys_reached
from (
    select
        *,
        lag(journeys_reached) over (partition by cohort_month, channel order by stage_number) as previous_reached
    from {{ ref('funnel_monthly') }}
) as staged
where journeys_reached > previous_reached
