-- An inquiry lead must show "Clinic name unknown": no clinic name and no clinic link. It may have activity of its
-- own (its messages, matched by identity key, SNX-73) and a PROPOSED name from a booking form, never a confirmed one.
-- Returns violating rows; zero rows passes.
select lead_id, clinic_name, clinic_name_state, clinic_id
from {{ ref('leads') }}
where record_type = 'inquiry'
  and (
      clinic_name is not null
      or clinic_name_state <> 'unknown'
      or clinic_id is not null
  )
