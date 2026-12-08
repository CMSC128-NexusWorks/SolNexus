-- Every clinic recorded by the snapshot, with its status and close outcome AS OF the snapshot, not as of the build.
--
-- Why: gold reads app tables live, minutes after silver's snapshot time, while every event it uses is filtered to the
-- snapshot. Reading the current row would mix the two: a clinic closed after the snapshot would count as won with no
-- close time, and one reopened after it would look open although the snapshot saw it closed.
--
-- How ("rewind"): start from the current row and undo every audited change made after the snapshot. For each field,
-- the earliest change after the snapshot holds in old_value what the field was at the snapshot; with no such change,
-- the current value already is. Every staff path (dashboard edit, close, import review) audits these fields, so the
-- rewind is exact for them. The current row, not the latest close event, is the base because it carries outcome
-- corrections: changing a closed lead from won to lost is a field edit, not a status transition, so it writes no
-- new close event.

with clinics as (
    select * from {{ ref('stg_app__clinics') }}
    where created_at <= {{ snapshot_time() }}
),

changed_after_snapshot as (
    select distinct on (clinic_id, field_name)
        clinic_id, field_name, old_value
    from {{ ref('stg_app__clinic_field_events') }}
    where changed_at > {{ snapshot_time() }}
    order by clinic_id, field_name, changed_at, event_id
),

rewound as (
    select
        clinic_id,
        -- bool_or tells "changed, and the old value was null" apart from "never changed".
        bool_or(field_name = 'status_code') as status_changed,
        max(old_value) filter (where field_name = 'status_code') as status_at_snapshot,
        bool_or(field_name = 'close_outcome') as outcome_changed,
        max(old_value) filter (where field_name = 'close_outcome') as outcome_at_snapshot,
        bool_or(field_name = 'lost_reason') as reason_changed,
        max(old_value) filter (where field_name = 'lost_reason') as reason_at_snapshot
    from changed_after_snapshot
    group by clinic_id
)

select
    c.clinic_id,
    c.clinic_name,
    c.contact_person,
    case when r.status_changed then r.status_at_snapshot else c.status_code end as status_code,
    case when r.outcome_changed then r.outcome_at_snapshot else c.close_outcome end as close_outcome,
    case when r.reason_changed then r.reason_at_snapshot else c.lost_reason end as lost_reason,
    c.origin
from clinics as c
left join rewound as r on r.clinic_id = c.clinic_id
