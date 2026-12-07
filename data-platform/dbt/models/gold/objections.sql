-- gold.objections: one row per objection code, unique on objection (gold-analytics-v1.md, conversation-enrichment-v1.md).
--
-- Each journey contributes its latest AI insight: the newest successful extraction of the journey's most recently
-- active Gmail thread. The insight is an AI suggestion, not staff-verified, so the dashboard labels it as such.
-- Only the fixed objection codes reach gold; anything else the model returned is dropped here.

with extractions as (
    select distinct on (source_account_id, source_thread_id)
        source_account_id, source_thread_id, last_message_at, fields
    from {{ ref('stg_enrichment__conversation_extractions') }}
    order by source_account_id, source_thread_id, created_at desc, extraction_id desc
),

journey_threads as (
    select distinct record_type, lead_id, source_account_id, source_thread_id
    from {{ ref('int_journey_messages') }}
    where source_thread_id is not null
),

latest_insight as (
    select distinct on (jt.record_type, jt.lead_id)
        jt.record_type, jt.lead_id, e.fields
    from journey_threads as jt
    inner join extractions as e
        on e.source_account_id = jt.source_account_id and e.source_thread_id = jt.source_thread_id
    order by jt.record_type, jt.lead_id, e.last_message_at desc nulls last
),

codes(objection) as (
    values ('price'), ('timing'), ('missing_feature'), ('competitor'), ('data_migration'),
           ('internet_reliability'), ('needs_approval')
),

named as (
    select distinct li.record_type, li.lead_id, code.objection
    from latest_insight as li
    cross join lateral jsonb_array_elements_text(
        case when jsonb_typeof(li.fields -> 'objections') = 'array' then li.fields -> 'objections' else '[]'::jsonb end
    ) as code(objection)
)

select
    c.objection,
    count(n.lead_id) as journeys,
    count(n.lead_id) filter (where j.journey_status = 'lost') as lost_journeys,
    count(n.lead_id) filter (where j.journey_status = 'won') as won_journeys,
    count(n.lead_id) filter (where j.journey_status = 'open') as open_journeys
from codes as c
left join named as n on n.objection = c.objection
left join {{ ref('lead_journeys') }} as j on j.record_type = n.record_type and j.lead_id = n.lead_id
group by c.objection
