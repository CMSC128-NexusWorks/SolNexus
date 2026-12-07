-- Status events recorded by the snapshot, keyed by journey: a clinic's own events, and an inquiry's events under the
-- inquiry's journey (its clinic's, once confirmed). Events of inquiries created after the snapshot are dropped with
-- the inquiry. Import baselines are kept here, flagged, because the close rule needs them to recognise a legacy
-- close; no stage is ever timed from one (gold-analytics-v1.md, "Principles").

with events as (
    select * from {{ ref('stg_app__status_events') }}
    where recorded_at <= {{ snapshot_time() }}
),

inquiries as (
    select inquiry_id, journey_record_type, journey_lead_id from {{ ref('int_journey_inquiries') }}
)

select
    e.event_id,
    coalesce(case when e.clinic_id is not null then 'clinic' end, i.journey_record_type) as record_type,
    coalesce(e.clinic_id, i.journey_lead_id) as lead_id,
    e.old_status_code,
    e.new_status_code,
    e.origin,
    e.origin = 'import_baseline' as is_baseline,
    e.outcome,
    e.lost_reason,
    e.recorded_at
from events as e
left join inquiries as i on i.inquiry_id = e.inquiry_id
where e.clinic_id is not null or i.inquiry_id is not null
