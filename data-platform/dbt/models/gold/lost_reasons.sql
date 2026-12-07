-- gold.lost_reasons: close month (Asia/Manila) x lost reason, unique on (close_month, lost_reason)
-- (gold-analytics-v1.md). Only journeys closed as lost with a timed close; reasons are codes, never free text.

select
    cast(date_trunc('month', {{ to_business_local('closed_at') }}) as date) as close_month,
    lost_reason,
    count(*) as journeys
from {{ ref('lead_journeys') }}
where journey_status = 'lost' and closed_at is not null and lost_reason is not null
group by 1, 2
