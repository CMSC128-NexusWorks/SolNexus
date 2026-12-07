-- Each calendar meeting of the published silver.meetings that belongs to a lead journey, by the same rules as
-- int_journey_messages: a clinic link first, otherwise the inquiry whose window contains the booking time for the
-- event's identity key (the Gmail key of the same account, as in silver.meetings).
--
-- booked_time is Google's creation time of the event (silver.meetings.created_at), falling back to booked_at, the
-- first version SolNexus stored. It dates "Demo booked" (gold-analytics-v1.md).

with meetings as (
    select *, coalesce(created_at, booked_at) as booked_time from {{ ref('meetings') }}
),

inquiries as (
    select * from {{ ref('int_journey_inquiries') }}
    where external_participant_id is not null and source_channel = 'gmail'
),

windowed as (
    select m.meeting_id, i.journey_record_type, i.journey_lead_id
    from meetings as m
    inner join inquiries as i
        on  i.source_account_id = m.source_account_id
        and i.external_participant_id = m.external_participant_id
        and (
            (m.booked_time is not null
                and (i.window_start is null or m.booked_time >= i.window_start)
                and (i.window_end is null or m.booked_time < i.window_end))
            or (m.booked_time is null and i.inquiries_for_key = 1)
        )
    where m.record_type is distinct from 'clinic'
)

select
    m.meeting_id,
    m.status,
    m.starts_at,
    m.booked_time,
    m.is_calendly,
    case when m.record_type = 'clinic' then 'clinic' else w.journey_record_type end as record_type,
    case when m.record_type = 'clinic' then m.lead_id else w.journey_lead_id end as lead_id
from meetings as m
left join windowed as w on w.meeting_id = m.meeting_id
where m.record_type = 'clinic' or w.meeting_id is not null
