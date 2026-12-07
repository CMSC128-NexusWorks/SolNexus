-- Staff status changes and import baselines, for clinics and (migration 0033) inquiries: exactly one of clinic_id and
-- inquiry_id is set. Gold times the funnel's staff-driven stages from these rows (gold-analytics-v1.md). Rows with
-- origin 'import_baseline' record what the legacy workbook said, not when it happened, so gold never times a stage
-- from them. The free-text reason is left out: gold needs codes and times only.
select
    event_id,
    clinic_id,
    inquiry_id,
    old_status_code,
    new_status_code,
    origin,
    outcome,
    lost_reason,
    recorded_at
from {{ source('app', 'clinic_status_events') }}
