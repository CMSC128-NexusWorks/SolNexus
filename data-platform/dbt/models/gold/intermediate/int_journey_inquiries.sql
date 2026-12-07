-- Every inquiry recorded by the snapshot, with its attribution window and the journey it belongs to
-- (gold-analytics-v1.md, "Journeys").
--
-- Why gold attributes evidence itself: silver.interactions and silver.meetings attach a message or booking only to an
-- OPEN inquiry. Once an inquiry is closed as lost its conversation would vanish from the funnel, so it could never
-- count as lost. Gold rebuilds the link from the identity key instead, without changing silver's contract.
--
-- Window: one person can open several inquiries over time (a lost prospect who writes again opens a new one). An
-- inquiry owns the evidence with its identity key from its own start to the next inquiry's start for the same key.
-- The first inquiry's window is open towards the past, so evidence before it (an earlier reply) is still its own.
--
-- Start: the inquiry's origin message time or the booking's creation time. created_at is when SolNexus ingested the
-- first contact, which for a backfill can be months later, so it is only the last resort.
--
-- Journey: an inquiry confirmed into a clinic by the snapshot is part of that clinic's journey; any other inquiry
-- (open, or closed as lost) is a journey of its own. An inquiry closed after the snapshot is still open "as of" it.

with inquiries as (
    select * from {{ ref('stg_app__lead_inquiries') }}
    where created_at <= {{ snapshot_time() }}
),

origin_messages as (
    select raw_message_id, source_event_at from {{ ref('stg_bronze__raw_messages') }}
),

origin_bookings as (
    select raw_calendar_event_id, coalesce(source_created_at, source_updated_at) as booked_at
    from {{ ref('stg_bronze__raw_calendar_events') }}
),

dated as (
    select
        i.inquiry_id,
        i.source_channel,
        i.source_account_id,
        i.external_participant_id,
        i.contact_person,
        i.status_code,
        coalesce(om.source_event_at, ob.booked_at, i.created_at) as started_at,
        i.closed_at <= {{ snapshot_time() }} as is_closed,
        case when i.closed_at <= {{ snapshot_time() }} then i.confirmed_clinic_id end as merged_clinic_id,
        case when i.closed_at <= {{ snapshot_time() }} then i.close_outcome end as close_outcome,
        case when i.closed_at <= {{ snapshot_time() }} then i.lost_reason end as lost_reason
    from inquiries as i
    left join origin_messages as om on om.raw_message_id = i.origin_raw_message_id
    left join origin_bookings as ob on ob.raw_calendar_event_id = i.origin_raw_calendar_event_id
)

select
    inquiry_id,
    source_channel,
    source_account_id,
    external_participant_id,
    contact_person,
    status_code,
    started_at,
    coalesce(is_closed, false) as is_closed,
    close_outcome,
    lost_reason,
    merged_clinic_id,
    case when merged_clinic_id is not null then 'clinic' else 'inquiry' end as journey_record_type,
    coalesce(merged_clinic_id, inquiry_id) as journey_lead_id,
    -- Null start = open towards the past (first inquiry of the key); null end = open towards the future (latest).
    case when row_number() over key_order > 1 then started_at end as window_start,
    lead(started_at) over key_order as window_end,
    -- An untimed message can be placed only when its key has a single inquiry.
    count(*) over (partition by source_channel, source_account_id, external_participant_id) as inquiries_for_key
from dated
window key_order as (
    partition by source_channel, source_account_id, external_participant_id
    order by started_at, inquiry_id
)
