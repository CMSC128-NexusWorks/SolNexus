-- Audited changes to a clinic's status and close outcome (app.clinic_field_events, FR-21), for gold's as-of-snapshot
-- view of a clinic (int_journey_clinics). Only the three fields gold rewinds are kept, and only their OLD value: the
-- value a field had before the change is what it was at any moment before changed_at. Values are jsonb; #>> '{}'
-- unwraps a JSON string to text and turns a JSON null (an explicit clear) into SQL null. Inquiry rows are left out:
-- an inquiry's closed state is already gated on its closed_at.
select
    event_id,
    clinic_id,
    field_name::text as field_name,
    old_value #>> '{}' as old_value,
    changed_at
from {{ source('app', 'clinic_field_events') }}
where clinic_id is not null
  and field_name in ('status_code', 'close_outcome', 'lost_reason')
