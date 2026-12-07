-- gold.inbound_heatmap: Asia/Manila day of week x hour, unique on (isodow, hour) (gold-analytics-v1.md).
-- When prospects write and book, over the 90 days before the snapshot: first contacts the prospect started (email or
-- Calendly) and every inbound message of a journey. All 7 x 24 cells are present, so an empty hour shows 0.

with window_bounds as (
    select {{ snapshot_time() }} - interval '90 days' as start_at, {{ snapshot_time() }} as end_at
),

first_contacts as (
    select {{ to_business_local('contacted_at') }} as local_time
    from {{ ref('lead_journeys') }}, window_bounds
    where channel in ('email', 'calendly') and contacted_at >= start_at and contacted_at <= end_at
),

inbound as (
    select {{ to_business_local('event_at') }} as local_time
    from {{ ref('int_journey_messages') }}, window_bounds
    where direction = 'inbound' and event_at >= start_at and event_at <= end_at
),

cells as (
    select isodow, hour from generate_series(1, 7) as isodow cross join generate_series(0, 23) as hour
)

select
    c.isodow,
    c.hour,
    (select count(*) from first_contacts f
      where extract(isodow from f.local_time) = c.isodow and extract(hour from f.local_time) = c.hour) as first_contacts,
    (select count(*) from inbound i
      where extract(isodow from i.local_time) = c.isodow and extract(hour from i.local_time) = c.hour) as inbound_messages
from cells as c
