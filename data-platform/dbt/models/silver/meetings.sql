-- silver.meetings: one row per calendar event at its latest version, unique on meeting_id (SNX-73).
--
-- bronze keeps every version of an event (create, reschedule, cancel); this model folds them into what the event
-- looks like now, plus its history in two numbers (booked_at, reschedule_count). Rules: docs/contracts/
-- google-calendar-v1.md, "Silver".
--
-- Lead link, checked at build time exactly like silver.interactions does for messages:
--   1. a clinic, when the event's app.calendar_event_resolutions row is 'linked' AND the active staff-confirmed
--      mapping for the event's identity key ('gmail', account, invitee) names that same clinic;
--   2. otherwise the OPEN inquiry with that identity key, if there is one;
--   3. otherwise none (the event awaits review, or its inquiry was closed).
-- A calendar event shares the Gmail identity key on purpose: one staff confirmation covers a person's mail and
-- bookings (calendar contract, "Identity and resolution").

with versions as (
    select * from {{ ref('stg_bronze__raw_calendar_events') }}
),

resolutions as (
    select * from {{ ref('stg_app__calendar_event_resolutions') }}
),

active_mappings as (
    -- At most one active mapping per source key (partial unique index), so the join cannot duplicate an event.
    select * from {{ ref('stg_app__clinic_source_identities') }}
    where is_active
),

open_inquiries as (
    -- At most one open inquiry per identity key (partial unique index), so the join cannot duplicate an event.
    select * from {{ ref('stg_app__lead_inquiries') }}
    where state = 'open' and external_participant_id is not null
),

ranked as (
    select
        v.*,
        -- Newest first: highest Google "updated" time, then the later ingestion, then the etag, so the choice is
        -- deterministic even when Google reports two versions with the same time. A version without an
        -- updated time sorts as the oldest (contract).
        row_number() over (
            partition by source_account_id, source_calendar_id, source_event_id
            order by source_updated_at desc nulls last, ingested_at desc, source_etag desc
        ) as newest_rank,
        -- The same ordering restricted to versions that carry a start time: Google's minimal cancellation has
        -- none, so a cancelled meeting keeps the time it was cancelled from.
        case when starts_at is not null then
            row_number() over (
                partition by source_account_id, source_calendar_id, source_event_id, (starts_at is not null)
                order by source_updated_at desc nulls last, ingested_at desc, source_etag desc
            )
        end as newest_timed_rank,
        -- And restricted to versions that name an invitee: the cancellation names none either, and the meeting must
        -- stay under its lead after it is cancelled.
        case when external_participant_id is not null then
            row_number() over (
                partition by source_account_id, source_calendar_id, source_event_id, (external_participant_id is not null)
                order by source_updated_at desc nulls last, ingested_at desc, source_etag desc
            )
        end as newest_named_rank,
        -- The previous timed version's start, oldest first, to count reschedules.
        case when starts_at is not null then
            lag(starts_at) over (
                partition by source_account_id, source_calendar_id, source_event_id, (starts_at is not null)
                order by source_updated_at asc nulls first, ingested_at asc, source_etag asc
            )
        end as previous_starts_at
    from versions as v
),

events as (
    select
        source_account_id,
        source_calendar_id,
        source_event_id,
        -- When the booking first appeared. min() skips a version without an updated time.
        min(source_updated_at) as booked_at,
        -- Google's own creation time of the event, i.e. when the prospect booked (gold-analytics-v1.md, "Demo
        -- booked"). booked_at above is when SolNexus first saw a version, which for an event already on the calendar
        -- at the first sync is the sync, not the booking. min() skips versions without it (the cancellation).
        min(source_created_at) as created_at,
        -- A reschedule is a timed version whose start differs from the timed version before it. Edits that keep
        -- the time (a new description, an attendee's reply) and the cancellation itself are not reschedules.
        cast(count(*) filter (
            where previous_starts_at is not null and starts_at <> previous_starts_at
        ) as int) as reschedule_count,
        -- Any version recognised as a Calendly booking: the cancellation alone carries no description to recognise.
        bool_or(is_calendly) as is_calendly
    from ranked
    group by source_account_id, source_calendar_id, source_event_id
),

meetings as (
    select
        e.source_account_id,
        e.source_calendar_id,
        e.source_event_id,
        -- Google's 'confirmed' is shown as 'scheduled'; 'tentative' and 'cancelled' keep their names.
        case newest.event_status when 'confirmed' then 'scheduled' else newest.event_status end as status,
        timed.starts_at,
        timed.ends_at,
        timed.event_timezone,
        e.booked_at,
        e.created_at,
        newest.source_updated_at as last_changed_at,
        e.reschedule_count,
        e.is_calendly,
        named.external_participant_id,
        newest.raw_calendar_event_id as latest_raw_calendar_event_id
    from events as e
    inner join ranked as newest
        on  newest.source_account_id = e.source_account_id
        and newest.source_calendar_id = e.source_calendar_id
        and newest.source_event_id = e.source_event_id
        and newest.newest_rank = 1
    -- LEFT joins: an event whose every version lacks a time or an invitee still gets its row.
    left join ranked as timed
        on  timed.source_account_id = e.source_account_id
        and timed.source_calendar_id = e.source_calendar_id
        and timed.source_event_id = e.source_event_id
        and timed.newest_timed_rank = 1
    left join ranked as named
        on  named.source_account_id = e.source_account_id
        and named.source_calendar_id = e.source_calendar_id
        and named.source_event_id = e.source_event_id
        and named.newest_named_rank = 1
),

linked as (
    select
        m.*,
        (r.resolution_status = 'linked' and am.clinic_id = r.clinic_id) is true as is_clinic_linked,
        r.clinic_id as resolved_clinic_id,
        i.inquiry_id
    from meetings as m
    left join resolutions as r
        on  r.source_account_id = m.source_account_id
        and r.source_calendar_id = m.source_calendar_id
        and r.source_event_id = m.source_event_id
    -- The identity key of a calendar event is the Gmail one (channel 'gmail'), see the header comment.
    left join active_mappings as am
        on  am.source_channel = 'gmail'
        and am.source_account_id = m.source_account_id
        and am.external_participant_id = m.external_participant_id
    left join open_inquiries as i
        on  i.source_channel = 'gmail'
        and i.source_account_id = m.source_account_id
        and i.external_participant_id = m.external_participant_id
)

select
    -- Stable across rebuilds: the same event always gets the same ID, so the API can link to it. The unit separator
    -- (chr(31)) cannot occur in Google's IDs or a canonical address, so distinct keys cannot collide by concatenation.
    md5(concat_ws(chr(31), source_account_id, source_calendar_id, source_event_id))::uuid as meeting_id,
    source_account_id,
    source_calendar_id,
    source_event_id,
    case
        when is_clinic_linked then 'clinic'
        when inquiry_id is not null then 'inquiry'
    end as record_type,
    case
        when is_clinic_linked then resolved_clinic_id
        else inquiry_id
    end as lead_id,
    status,
    starts_at,
    ends_at,
    event_timezone,
    booked_at,
    created_at,
    last_changed_at,
    reschedule_count,
    is_calendly,
    external_participant_id,
    latest_raw_calendar_event_id
from linked
