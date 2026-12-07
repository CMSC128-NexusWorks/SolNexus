-- gold.speed_to_lead: first-response bucket x channel, unique on (bucket, channel) (gold-analytics-v1.md).
--
-- "Speed wins deals": the win rate of journeys by how fast SolTech first replied, in business time. Only mature
-- journeys count (closed, or first contacted at least speed_to_lead_maturity_days ago), so a lead still in
-- progress is not counted as a loss. Only journeys the prospect started (email or Calendly) have a first response.

with journeys as (
    select * from {{ ref('lead_journeys') }}
    where first_response_bucket is not null and is_mature
),

journey_channels as (
    select *, channel as channel_key from journeys
    union all
    select *, 'all' as channel_key from journeys
),

buckets(bucket_order, bucket) as (
    values (1, 'under_1h'), (2, '1h_to_4h'), (3, '4h_to_1_business_day'), (4, 'over_1_business_day'), (5, 'no_reply')
),

channels(channel) as (
    values ('all'), ('calendly'), ('email')
),

counted as (
    select
        first_response_bucket as bucket,
        channel_key as channel,
        count(*) as journeys,
        count(*) filter (where journey_status = 'won') as won,
        count(*) filter (where journey_status = 'lost') as lost
    from journey_channels
    group by first_response_bucket, channel_key
)

select
    b.bucket_order,
    b.bucket,
    c.channel,
    coalesce(n.journeys, 0) as journeys,
    coalesce(n.won, 0) as won,
    coalesce(n.lost, 0) as lost,
    round(n.won::numeric / nullif(n.journeys, 0), 4) as win_rate
from buckets as b
cross join channels as c
left join counted as n on n.bucket = b.bucket and n.channel = c.channel
