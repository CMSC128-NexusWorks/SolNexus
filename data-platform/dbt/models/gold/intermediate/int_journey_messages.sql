-- Each message of the published silver.interactions that belongs to a lead journey, with that journey's key
-- (gold-analytics-v1.md, "Journeys"). One row per message at most; unattributed mail (newsletters, internal
-- threads, people who never became a lead) is left out.
--
-- Order of rules:
--   1. a message linked to a clinic (both of silver's link checks passed) belongs to that clinic;
--   2. otherwise it belongs to the inquiry whose window (int_journey_inquiries) contains its time, for its exact
--      identity key; or to that inquiry's clinic, when the inquiry was confirmed.
-- silver's own inquiry_id is deliberately not used: it puts every message of a key under the OPEN inquiry,
-- including messages from an earlier inquiry that was lost.

with messages as (
    select * from {{ ref('interactions') }}
),

inquiries as (
    select * from {{ ref('int_journey_inquiries') }}
    where external_participant_id is not null
),

windowed as (
    -- Windows of one key never overlap, so a message matches one inquiry at most.
    select m.raw_message_id, i.journey_record_type, i.journey_lead_id
    from messages as m
    inner join inquiries as i
        on  i.source_channel = m.source_channel
        and i.source_account_id = m.source_account_id
        and i.external_participant_id = m.external_participant_id
        and (
            (m.event_at is not null
                and (i.window_start is null or m.event_at >= i.window_start)
                and (i.window_end is null or m.event_at < i.window_end))
            or (m.event_at is null and i.inquiries_for_key = 1)
        )
    where not m.is_linked
)

select
    m.raw_message_id,
    m.source_account_id,
    m.source_thread_id,
    m.direction,
    m.event_at,
    case when m.is_linked then 'clinic' else w.journey_record_type end as record_type,
    case when m.is_linked then m.clinic_id else w.journey_lead_id end as lead_id
from messages as m
left join windowed as w on w.raw_message_id = m.raw_message_id
where m.is_linked or w.raw_message_id is not null
