-- First contacts whose clinic name is still unknown. Closed inquiries are kept here and
-- filtered in silver.leads, so staging keeps one row per source row.
-- The identity key (source_channel, source_account_id, external_participant_id) lets silver attach an inquiry's
-- messages and bookings to it (lead follow-up contract); at most one OPEN inquiry exists per key.
select
    inquiry_id,
    source_channel,
    source_account_id,
    external_participant_id,
    clinic_name_state,
    contact_person,
    contact_number,
    email,
    status_code,
    next_action_date,
    next_step,
    calling_notes,
    state,
    version
from {{ source('app', 'lead_inquiries') }}
