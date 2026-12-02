-- One row per stored calendar event version, limited to what silver.meetings reads.
--
-- raw_payload (titles, descriptions, attendee lists, meeting links) is deliberately left out, as message content is
-- in stg_bronze__raw_messages, so no silver model can expose it. From parsed_payload only the three booking-form
-- answers the lead follow-up contract shows staff as PROPOSALS are kept (clinic name, invitee name, contact
-- number); the invitee's email is already external_participant_id, and guests stay out.
-- Identity columns pass through exactly as stored: identity matching is exact (phase1-identity-v1).
select
    raw_calendar_event_id,
    source_account_id,
    source_calendar_id,
    source_event_id,
    source_etag,
    -- Google's "updated" time of this version; orders versions. Null only if Google omitted it.
    source_updated_at,
    -- Google's own vocabulary ('confirmed', 'tentative', 'cancelled'); silver.meetings maps it.
    event_status,
    -- The Calendly invitee (never a guest), or the single external attendee. Null on Google's minimal
    -- cancellation, which carries no attendees.
    external_participant_id,
    starts_at,
    ends_at,
    event_timezone,
    ingested_at,
    -- A Calendly booking is recognised by the parser (SNX-72); a suggestion, not evidence.
    coalesce(parsed_payload ? 'calendly', false) as is_calendly,
    nullif(btrim(parsed_payload -> 'calendly' ->> 'clinic_name'), '') as form_clinic_name,
    nullif(btrim(parsed_payload -> 'calendly' ->> 'invitee_name'), '') as form_invitee_name,
    nullif(btrim(parsed_payload -> 'calendly' ->> 'contact_number'), '') as form_contact_number
from {{ source('bronze', 'raw_calendar_events') }}
