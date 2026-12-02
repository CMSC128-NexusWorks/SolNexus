-- Booking-form proposals belong to inquiries only, and come with their source (lead follow-up contract): a clinic is
-- already confirmed, so a proposal there would invite overwriting a staff decision. Zero rows passes.
select lead_id, record_type, proposal_source
from {{ ref('leads') }}
where (record_type = 'clinic' and (proposed_clinic_name is not null or proposed_contact_person is not null
                                   or proposed_contact_number is not null))
   or ((proposed_clinic_name is not null) <> (proposal_source = 'booking_form') is true)
