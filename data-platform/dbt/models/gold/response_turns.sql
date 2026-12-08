-- gold.response_turns: one row per customer turn, unique on turn_id (gold-analytics-v1.md, "Response time").
--
-- A turn is one or more inbound messages in a row from the prospect. It starts at its first inbound message and is
-- answered by the next outbound message of the same journey. A nudge ("any update?") before SolTech replies belongs
-- to the same turn, so it never counts as a second unanswered message. A turn with no reply by the snapshot is
-- unanswered: it has no duration (never 0), and waited_* says how long it has waited so far.
--
-- Untimed messages (no provider event time) cannot be ordered, so they are left out here and counted in
-- gold.data_coverage instead.

{%- set s = gold_settings() %}

with messages as (
    select * from {{ ref('int_journey_messages') }}
    where event_at is not null and event_at <= {{ snapshot_time() }}
),

ordered as (
    select
        *,
        lag(direction) over (
            partition by record_type, lead_id order by event_at, raw_message_id
        ) as previous_direction
    from messages
),

turn_starts as (
    select
        record_type,
        lead_id,
        raw_message_id as first_message_id,
        event_at as started_at
    from ordered
    where direction = 'inbound' and previous_direction is distinct from 'inbound'
),

answered as (
    select
        t.*,
        (
            select min(m.event_at)
            from messages as m
            where m.record_type = t.record_type and m.lead_id = t.lead_id
              and m.direction = 'outbound' and m.event_at > t.started_at
        ) as replied_at
    from turn_starts as t
),

journeys as (
    select record_type, lead_id, channel, first_touch_at from {{ ref('lead_journeys') }}
),

measured as (
    select
        a.*,
        j.channel,
        a.replied_at is null as is_unanswered,
        -- The journey's first response, when the prospect's first touch was this email (a Calendly-first journey's
        -- first response is measured from the booking, in gold.lead_journeys).
        (j.channel = 'email' and a.started_at = j.first_touch_at) as is_first_response,
        extract(epoch from (a.replied_at - a.started_at))::bigint as wall_seconds,
        {{ business_seconds_between('a.started_at', 'a.replied_at') }} as business_seconds,
        case when a.replied_at is null
            then extract(epoch from ({{ snapshot_time() }} - a.started_at))::bigint end as waited_wall_seconds,
        case when a.replied_at is null
            then {{ business_seconds_between('a.started_at', snapshot_time()) }} end as waited_business_seconds
    from answered as a
    inner join journeys as j on j.record_type = a.record_type and j.lead_id = a.lead_id
)

select
    -- The turn's first message identifies it.
    first_message_id as turn_id,
    record_type,
    lead_id,
    channel,
    started_at,
    -- Asia/Manila (business_timezone) ISO week, as the Monday it starts on.
    cast(date_trunc('week', {{ to_business_local('started_at') }}) as date) as week_start,
    replied_at,
    is_unanswered,
    is_first_response,
    wall_seconds,
    business_seconds,
    business_seconds <= {{ s['response_target_seconds'] }} as within_target,
    waited_wall_seconds,
    waited_business_seconds,
    -- An unanswered turn already past the target is a miss now, whatever happens next.
    (is_unanswered and waited_business_seconds > {{ s['response_target_seconds'] }}) as is_overdue
from measured
