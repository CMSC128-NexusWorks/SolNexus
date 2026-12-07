-- gold.leads_at_risk: open journeys waiting on SolTech past the response target, unique on (record_type, lead_id)
-- (gold-analytics-v1.md). "Waiting on SolTech" = the journey's latest customer turn is still unanswered. Longest
-- business-hours wait first in the API. The value at stake is the illustrative deal value, labelled so.

{%- set s = gold_settings() %}

select
    j.record_type,
    j.lead_id,
    j.display_name,
    j.contact_person,
    j.channel,
    j.current_stage,
    t.started_at as waiting_since,
    t.waited_business_seconds,
    t.waited_wall_seconds,
    {{ s['response_target_seconds'] }} as target_business_seconds,
    {{ s['deal_value_php'] }} as illustrative_value_php
from {{ ref('response_turns') }} as t
inner join {{ ref('lead_journeys') }} as j on j.record_type = t.record_type and j.lead_id = t.lead_id
where t.is_overdue and j.journey_status = 'open'
