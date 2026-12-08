-- gold.lead_journeys: one row per lead journey, unique on (record_type, lead_id) (gold-analytics-v1.md).
--
-- A journey is one attempt to win one clinic: a confirmed clinic (with any inquiry confirmed into it), or an inquiry
-- that was never confirmed, open or closed as lost. Its stages are timed from evidence only (messages, bookings,
-- meetings that started, staff status changes), never from the current status alone, and the funnel is monotonic:
-- stage_rank is the furthest stage reached, and every earlier stage counts as reached ("reached this stage or
-- beyond", Product Owner, December 8, 2026).
--
-- Stage order is SolTech's: Contacted -> Demo booked -> Demo held -> Proposal sent -> Won.

{%- set s = gold_settings() %}

with clinics as (
    -- Status and outcome as of the snapshot (int_journey_clinics rewinds changes made after it).
    select
        'clinic' as record_type,
        clinic_id as lead_id,
        clinic_name as display_name,
        contact_person,
        status_code,
        status_code = 'closed' as is_closed,
        close_outcome,
        lost_reason,
        origin
    from {{ ref('int_journey_clinics') }}
),

inquiries as (
    select
        'inquiry' as record_type,
        inquiry_id as lead_id,
        -- An inquiry's clinic name is unknown until staff confirm it (AGENTS.md, "Terms").
        cast(null as text) as display_name,
        contact_person,
        status_code,
        is_closed,
        close_outcome,
        lost_reason,
        cast(null as text) as origin
    from {{ ref('int_journey_inquiries') }}
    where merged_clinic_id is null
),

journeys as (
    select * from clinics
    union all
    select * from inquiries
),

messages as (
    select * from {{ ref('int_journey_messages') }}
),

message_facts as (
    select
        record_type,
        lead_id,
        min(event_at) as first_message_at,
        min(event_at) filter (where direction = 'inbound') as first_inbound_at,
        min(event_at) filter (where direction = 'outbound') as first_outbound_at,
        count(*) as message_count,
        count(*) filter (where event_at is null) as untimed_message_count
    from messages
    group by record_type, lead_id
),

meeting_facts as (
    select
        record_type,
        lead_id,
        -- Cancelled bookings still count as booked: the prospect did book.
        min(booked_time) as first_booked_at,
        min(booked_time) filter (where is_calendly) as first_calendly_booked_at,
        -- Attendance is not tracked: a non-cancelled meeting that started counts as held (lead-follow-up-v1.md).
        min(starts_at) filter (where status <> 'cancelled' and starts_at <= {{ snapshot_time() }}) as first_held_at,
        count(*) as meeting_count
    from {{ ref('int_journey_meetings') }}
    group by record_type, lead_id
),

status_facts as (
    select
        record_type,
        lead_id,
        min(recorded_at) filter (where new_status_code = 'awaiting_demo' and not is_baseline) as first_awaiting_demo_at,
        min(recorded_at) filter (where new_status_code = 'proposal_sent' and not is_baseline) as first_proposal_sent_at,
        count(*) filter (where is_baseline) as baseline_event_count
    from {{ ref('int_journey_status_events') }}
    group by record_type, lead_id
),

latest_status as (
    -- The journey's latest status transition by the snapshot. When the journey is closed and this is a close event,
    -- it is the close that still holds, and it dates the close. When it is not (the lead was reopened, then closed
    -- again without an event, e.g. by an import review choosing the workbook's "closed"), no event dates the current
    -- close: an earlier close event is stale and must not lend its time or outcome (gold-analytics-v1.md, "Closing").
    select distinct on (record_type, lead_id)
        record_type, lead_id, new_status_code, recorded_at, is_baseline, outcome, lost_reason
    from {{ ref('int_journey_status_events') }}
    order by record_type, lead_id, recorded_at desc, event_id desc
),

latest_close as (
    select * from latest_status where new_status_code = 'closed'
),

combined as (
    select
        j.record_type,
        j.lead_id,
        j.display_name,
        j.contact_person,
        j.status_code,
        j.is_closed,
        j.origin,
        mf.first_message_at,
        mf.first_inbound_at,
        mf.first_outbound_at,
        coalesce(mf.message_count, 0) as message_count,
        coalesce(mf.untimed_message_count, 0) as untimed_message_count,
        coalesce(mt.meeting_count, 0) as meeting_count,
        coalesce(sf.baseline_event_count, 0) as baseline_event_count,
        mt.first_calendly_booked_at,
        -- Stage 1: the first message either way, or the booking for a booking-first lead.
        least(mf.first_message_at, mt.first_booked_at) as contacted_at,
        -- Stage 2: a booking, or staff setting "awaiting demo".
        least(mt.first_booked_at, sf.first_awaiting_demo_at) as demo_booked_at,
        mt.first_held_at as demo_held_at,
        sf.first_proposal_sent_at as proposal_sent_at,
        -- A baseline close is a legacy close: closed, but with no time and (usually) no outcome.
        case when j.is_closed and not lc.is_baseline then lc.recorded_at end as closed_at,
        -- The row (as of the snapshot) first: it carries outcome corrections made after the close, which write a
        -- field audit but no new close event. The close event is only the fallback. Outcome and reason always come
        -- from the same source, so a correction from lost to won never keeps the old lost reason.
        case when j.is_closed then coalesce(j.close_outcome, lc.outcome) end as outcome,
        case
            when j.is_closed is not true then null
            when j.close_outcome is not null then j.lost_reason
            else lc.lost_reason
        end as lost_reason
    from journeys as j
    left join message_facts as mf on mf.record_type = j.record_type and mf.lead_id = j.lead_id
    left join meeting_facts as mt on mt.record_type = j.record_type and mt.lead_id = j.lead_id
    left join status_facts as sf on sf.record_type = j.record_type and sf.lead_id = j.lead_id
    left join latest_close as lc on lc.record_type = j.record_type and lc.lead_id = j.lead_id
),

with_channel as (
    select
        *,
        -- First touch. Ties go to the booking, then the prospect's email: a Calendly confirmation email can carry the
        -- booking's own timestamp, and the prospect's action is what started the journey.
        case
            when contacted_at is null then 'imported'
            when first_calendly_booked_at = contacted_at then 'calendly'
            when first_inbound_at = contacted_at then 'email'
            when first_outbound_at = contacted_at then 'outreach'
            -- A first non-Calendly booking (staff put it on the calendar): SolTech reached out.
            else 'outreach'
        end as channel
    from combined
),

with_first_response as (
    select
        w.*,
        -- Speed to lead (gold-analytics-v1.md, "Response time"): from the prospect's first touch, an inbound email
        -- or a Calendly booking, to SolTech's first outbound message after it. Outreach has no first response.
        case when w.channel in ('email', 'calendly') then w.contacted_at end as first_touch_at,
        (
            select min(m.event_at)
            from messages as m
            where m.record_type = w.record_type and m.lead_id = w.lead_id
              and m.direction = 'outbound'
              and m.event_at > w.contacted_at
              and m.event_at <= {{ snapshot_time() }}
        ) as first_outbound_after_contact_at
    from with_channel as w
),

responded as (
    select
        *,
        case when first_touch_at is not null then first_outbound_after_contact_at end as first_response_at
    from with_first_response
),

measured as (
    select
        *,
        {{ business_seconds_between('first_touch_at', 'first_response_at') }} as first_response_business_seconds
    from responded
)

select
    record_type,
    lead_id,
    display_name,
    contact_person,
    channel,
    origin,
    -- Asia/Manila (business_timezone) calendar month of the first contact. Null = never contacted: in no cohort.
    cast(date_trunc('month', {{ to_business_local('contacted_at') }}) as date) as cohort_month,
    contacted_at,
    demo_booked_at,
    demo_held_at,
    proposal_sent_at,
    case when outcome = 'won' then closed_at end as won_at,
    closed_at,
    is_closed,
    outcome,
    lost_reason,
    case
        when not is_closed then 'open'
        when outcome is null then 'closed_unknown'
        else outcome
    end as journey_status,
    -- Furthest stage reached (monotonic funnel): 5 won, 4 proposal sent, 3 demo held, 2 demo booked, 1 contacted.
    case
        when outcome = 'won' and is_closed then 5
        when proposal_sent_at is not null then 4
        when demo_held_at is not null then 3
        when demo_booked_at is not null then 2
        when contacted_at is not null then 1
        else 0
    end as stage_rank,
    case
        when outcome = 'won' and is_closed then 'won'
        when proposal_sent_at is not null then 'proposal_sent'
        when demo_held_at is not null then 'demo_held'
        when demo_booked_at is not null then 'demo_booked'
        when contacted_at is not null then 'contacted'
        else 'not_contacted'
    end as current_stage,
    first_touch_at,
    first_response_at,
    extract(epoch from (first_response_at - first_touch_at))::bigint as first_response_wall_seconds,
    first_response_business_seconds,
    -- Fixed bucket edges (gold-analytics-v1.md), in business time; "1 business day" follows the business hours.
    case
        when first_touch_at is null then null
        when first_response_at is null then 'no_reply'
        when first_response_business_seconds < 3600 then 'under_1h'
        when first_response_business_seconds < 4 * 3600 then '1h_to_4h'
        when first_response_business_seconds <= {{ s['business_day_seconds'] }} then '4h_to_1_business_day'
        else 'over_1_business_day'
    end as first_response_bucket,
    -- Mature: closed, or first contact at least speed_to_lead_maturity_days before the snapshot, so a young lead is
    -- not counted as a loss in win rates.
    (is_closed or contacted_at <= {{ snapshot_time() }} - make_interval(days => {{ s['speed_to_lead_maturity_days'] }}))
        is true as is_mature,
    round(cast(extract(epoch from (closed_at - contacted_at)) / 86400.0 as numeric), 1) as days_to_close,
    -- Illustrative only (deal_value_php): the dashboard always labels it so.
    case when outcome = 'won' and is_closed then {{ s['deal_value_php'] }} end as deal_value_php,
    message_count,
    untimed_message_count,
    meeting_count,
    baseline_event_count,
    {{ snapshot_time() }} as as_of
from measured
