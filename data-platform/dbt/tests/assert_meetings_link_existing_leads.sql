-- A meeting's (record_type, lead_id) must name a lead that exists: a clinic in app.clinics, or an OPEN inquiry (a
-- closed one has left silver.leads), and the two columns are set together or not at all.
-- Returns violating meetings; zero rows passes.
select m.meeting_id, m.record_type, m.lead_id
from {{ ref('meetings') }} as m
left join {{ source('app', 'clinics') }} as c
    on m.record_type = 'clinic' and c.clinic_id = m.lead_id
left join {{ source('app', 'lead_inquiries') }} as i
    on m.record_type = 'inquiry' and i.inquiry_id = m.lead_id and i.state = 'open'
where (m.record_type is null) <> (m.lead_id is null)
   or (m.record_type = 'clinic' and c.clinic_id is null)
   or (m.record_type = 'inquiry' and i.inquiry_id is null)
