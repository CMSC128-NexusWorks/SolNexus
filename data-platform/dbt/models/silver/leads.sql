-- silver.leads: one row per confirmed clinic or open inquiry, unique on (record_type, lead_id).
--
-- Operational fields come from app unchanged: staff edits live in app, and silver is rebuilt
-- from scratch on every run, so a value "fixed" here would be lost and could hide a staff edit.
-- Columns follow docs/contracts/phase1-erd-schema-draft.md, plus the fields the export needs.
--
-- Follow-up signals (SNX-73, docs/contracts/lead-follow-up-v1.md) are appended as the last columns: activity per
-- direction, who is waiting, the lead's meetings, its intent, and for inquiries the booking form's proposed clinic
-- details. All are suggestions derived from evidence; none ever writes app. "Now" is snapshot_time(), the build's
-- snapshot, so every row of one publication agrees on it.

{%- set thresholds = follow_up_thresholds() %}

with clinics as (
    select * from {{ ref('stg_app__clinics') }}
),

inquiries as (
    select * from {{ ref('stg_app__lead_inquiries') }}
),

interactions as (
    select * from {{ ref('interactions') }}
),

meetings as (
    select * from {{ ref('meetings') }}
),

calendar_versions as (
    select * from {{ ref('stg_bronze__raw_calendar_events') }}
),

thread_insights as (
    select * from {{ ref('stg_enrichment__current_thread_insights') }}
),

lead_insights as (
    -- The AI insight of the lead's most recently active thread (conversation-enrichment-v1.md). A suggestion: the
    -- dashboard labels it "AI suggestion · not staff-verified", and nothing here changes the lead's app row.
    select distinct on (lt.record_type, lt.lead_id)
        lt.record_type, lt.lead_id, ti.summary, ti.urgency, ti.customer_intent, ti.fields, ti.parser_version,
        ti.created_at
    from (
        select distinct 'clinic' as record_type, clinic_id as lead_id, source_account_id, source_thread_id
        from interactions where is_linked and source_thread_id is not null
        union
        select distinct 'inquiry', inquiry_id, source_account_id, source_thread_id
        from interactions where inquiry_id is not null and source_thread_id is not null
    ) as lt
    inner join thread_insights as ti
        on ti.source_account_id = lt.source_account_id and ti.source_thread_id = lt.source_thread_id
    order by lt.record_type, lt.lead_id, ti.last_message_at desc nulls last, ti.created_at desc
),

lead_messages as (
    -- Each message belongs to one lead at most (silver.interactions): its clinic when both link checks passed,
    -- otherwise the open inquiry with its exact identity key.
    select 'clinic' as record_type, clinic_id as lead_id, direction, event_at
    from interactions
    where is_linked
    union all
    select 'inquiry' as record_type, inquiry_id as lead_id, direction, event_at
    from interactions
    where inquiry_id is not null
),

lead_activity as (
    select
        record_type,
        lead_id,
        -- max() skips null event_at, so a message without a provider time adds to the count
        -- but never becomes the last contact (sync time is not conversation time).
        max(event_at) as last_interaction_at,
        -- int, not count()'s bigint: the ERD declares interaction_count int.
        cast(count(*) as int) as interaction_count,
        max(event_at) filter (where direction = 'inbound') as last_inbound_at,
        max(event_at) filter (where direction = 'outbound') as last_outbound_at,
        -- Any inbound message, timed or not, shows the prospect wrote: the email_inquiry intent.
        count(*) filter (where direction = 'inbound') > 0 as has_inbound
    from lead_messages
    group by record_type, lead_id
),

lead_meetings as (
    -- Cancelled meetings say nothing about what is coming or what was held, so they are left out here.
    select
        record_type,
        lead_id,
        min(starts_at) filter (where starts_at > {{ snapshot_time() }}) as next_meeting_at,
        max(starts_at) filter (where starts_at <= {{ snapshot_time() }}) as last_meeting_at
    from meetings
    where record_type is not null and status <> 'cancelled'
    group by record_type, lead_id
),

lead_cancellations as (
    -- SNX-82: when the lead's latest demo was cancelled (last_changed_at is when the cancelled version arrived). Only
    -- a cancellation scheduled after the last held demo counts, so an old one does not resurface once a later demo
    -- took place; Google's minimal cancellation of an untimed event has no start and counts as after.
    select
        m.record_type,
        m.lead_id,
        max(m.last_changed_at) as last_cancelled_at
    from meetings as m
    left join lead_meetings as lm
        on lm.record_type = m.record_type and lm.lead_id = m.lead_id
    where m.record_type is not null
      and m.status = 'cancelled'
      and (lm.last_meeting_at is null or m.starts_at is null or m.starts_at > lm.last_meeting_at)
    group by m.record_type, m.lead_id
),

form_answers as (
    -- The booking form's answers as the event's latest version that carries them states them (a cancellation
    -- carries none). Same version order as silver.meetings.
    select
        source_account_id,
        source_calendar_id,
        source_event_id,
        form_clinic_name,
        form_invitee_name,
        form_contact_number,
        row_number() over (
            partition by source_account_id, source_calendar_id, source_event_id
            order by source_updated_at desc nulls last, ingested_at desc, source_etag desc
        ) as newest_rank
    from calendar_versions
    where form_clinic_name is not null
),

inquiry_proposals as (
    -- From the inquiry's latest BOOKED Calendly meeting that names a clinic, whatever its status now: a cancelled
    -- booking's form answers are still the prospect's own words. Proposals only; a staff confirmation is what
    -- creates or names a clinic.
    select
        m.lead_id as inquiry_id,
        f.form_clinic_name,
        f.form_invitee_name,
        f.form_contact_number,
        row_number() over (partition by m.lead_id order by m.booked_at desc nulls last, m.meeting_id) as latest_rank
    from meetings as m
    inner join form_answers as f
        on  f.source_account_id = m.source_account_id
        and f.source_calendar_id = m.source_calendar_id
        and f.source_event_id = m.source_event_id
        and f.newest_rank = 1
    where m.record_type = 'inquiry' and m.is_calendly
),

clinic_leads as (
    select
        c.clinic_id as lead_id,
        'clinic' as record_type,
        c.clinic_id,
        c.clinic_name,
        'confirmed' as clinic_name_state,
        c.contact_person,
        c.person_spoken_to,
        c.calling_notes,
        c.contact_number,
        c.email,
        c.region,
        c.province,
        c.municipality,
        c.address,
        c.status_code,
        c.next_action_date,
        c.next_step,
        c.point_person,
        c.discovery_source,
        c.origin,
        c.version,
        a.last_interaction_at,
        -- LEFT join + coalesce: clinics with no messages (e.g. imported or manual) still appear.
        coalesce(a.interaction_count, 0) as interaction_count,
        a.last_inbound_at,
        a.last_outbound_at,
        coalesce(a.has_inbound, false) as has_inbound,
        mt.next_meeting_at,
        mt.last_meeting_at,
        mt.lead_id is not null as has_live_meeting,
        -- Clinics are confirmed: nothing is proposed for them.
        cast(null as text) as proposed_clinic_name,
        cast(null as text) as proposed_contact_person,
        cast(null as text) as proposed_contact_number
    from clinics as c
    left join lead_activity as a
        on a.record_type = 'clinic' and a.lead_id = c.clinic_id
    left join lead_meetings as mt
        on mt.record_type = 'clinic' and mt.lead_id = c.clinic_id
),

inquiry_leads as (
    -- Open inquiries only. A confirmed inquiry is closed and reappears as its clinic, so
    -- including closed ones would show the same lead twice.
    select
        i.inquiry_id as lead_id,
        'inquiry' as record_type,
        cast(null as uuid) as clinic_id,
        -- Never guessed: the dashboard renders this as "Clinic name unknown".
        cast(null as text) as clinic_name,
        i.clinic_name_state,
        i.contact_person,
        cast(null as text) as person_spoken_to,
        i.calling_notes,
        i.contact_number,
        i.email,
        cast(null as text) as region,
        cast(null as text) as province,
        cast(null as text) as municipality,
        cast(null as text) as address,
        i.status_code,
        i.next_action_date,
        i.next_step,
        cast(null as text) as point_person,
        cast(null as text) as discovery_source,
        'inquiry' as origin,
        i.version,
        -- The inquiry's own messages: unlinked, with its exact identity key (silver.interactions.inquiry_id).
        a.last_interaction_at,
        coalesce(a.interaction_count, 0) as interaction_count,
        a.last_inbound_at,
        a.last_outbound_at,
        coalesce(a.has_inbound, false) as has_inbound,
        mt.next_meeting_at,
        mt.last_meeting_at,
        mt.lead_id is not null as has_live_meeting,
        p.form_clinic_name as proposed_clinic_name,
        p.form_invitee_name as proposed_contact_person,
        p.form_contact_number as proposed_contact_number
    from inquiries as i
    left join lead_activity as a
        on a.record_type = 'inquiry' and a.lead_id = i.inquiry_id
    left join lead_meetings as mt
        on mt.record_type = 'inquiry' and mt.lead_id = i.inquiry_id
    left join inquiry_proposals as p
        on p.inquiry_id = i.inquiry_id and p.latest_rank = 1
    where i.state = 'open'
),

leads as (
    select * from clinic_leads
    union all
    select * from inquiry_leads
),

signals as (
    select
    lead_id,
    record_type,
    clinic_id,
    clinic_name,
    clinic_name_state,
    contact_person,
    person_spoken_to,
    calling_notes,
    contact_number,
    email,
    region,
    province,
    municipality,
    address,
    status_code,
    next_action_date,
    next_step,
    point_person,
    discovery_source,
    origin,
    version,
    last_interaction_at,
    interaction_count,
    -- Follow-up signals (lead follow-up contract).
    last_inbound_at,
    last_outbound_at,
    case
        when last_inbound_at is null and last_outbound_at is null then null
        -- An outbound message at the same time as the inbound one counts as the reply.
        when last_inbound_at is null or last_outbound_at >= last_inbound_at then 'prospect'
        else 'soltech'
    end as waiting_on,
    next_meeting_at,
    last_meeting_at,
    case
        when has_live_meeting then 'demo_booked'
        when has_inbound then 'email_inquiry'
    end as intent,
    proposed_clinic_name,
    proposed_contact_person,
    proposed_contact_number,
    case when proposed_clinic_name is not null then 'booking_form' end as proposal_source
from leads
)

select
    signals.*,
    -- Suggested actions v1 (lead follow-up contract): the first matching rule decides. Meetings come first because a
    -- booked or held demo is SolTech's strongest signal; suggest_close comes before prospect_quiet because it is the
    -- longer wait. Waits run from the last message to the build's snapshot time, in elapsed time (no business hours).
    case
        -- A closed lead needs nothing: staff decided.
        when status_code = 'closed' then null
        when next_meeting_at is not null then 'demo_upcoming'
        -- The prospect's demo was cancelled and SolTech has sent nothing since: offer a new time (SNX-82). After
        -- demo_upcoming, so a rebooked demo (Calendly's reschedule is a cancellation plus a new booking) shows as
        -- upcoming. A message at the cancellation's instant counts as SolTech having written.
        when lc.last_cancelled_at is not null
             and (last_outbound_at is null or last_outbound_at < lc.last_cancelled_at)
            then 'demo_cancelled'
        -- SolTech always follows up after a demo: nothing sent since the demo started means it is still owed.
        when last_meeting_at is not null and (last_outbound_at is null or last_outbound_at < last_meeting_at)
            then 'demo_follow_up'
        when waiting_on = 'soltech'
             and last_inbound_at <= {{ snapshot_time() }} - make_interval(hours => {{ thresholds['reply_owed_after_hours'] }})
            then 'reply_owed'
        when waiting_on = 'prospect'
             and last_outbound_at <= {{ snapshot_time() }} - make_interval(days => {{ thresholds['suggest_close_after_days'] }})
            then 'suggest_close'
        when waiting_on = 'prospect'
             and last_outbound_at <= {{ snapshot_time() }} - make_interval(days => {{ thresholds['prospect_quiet_after_days'] }})
            then 'prospect_quiet'
    end as suggested_action,
    -- AI insight (FR-13): suggestions only, null when the lead has no current insight.
    li.summary as ai_summary,
    li.urgency as ai_urgency,
    li.customer_intent as ai_intent,
    li.fields as ai_insight,
    li.parser_version as ai_parser_version,
    li.created_at as ai_generated_at
from signals
left join lead_insights as li on li.record_type = signals.record_type and li.lead_id = signals.lead_id
-- Joined here, not in signals, so the cancellation time is not a column of silver.leads.
left join lead_cancellations as lc on lc.record_type = signals.record_type and lc.lead_id = signals.lead_id
