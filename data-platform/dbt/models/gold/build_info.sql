-- gold.build_info: exactly one row, the snapshot this gold build describes and the settings it used
-- (gold-analytics-v1.md). The API returns the settings with every analytics response, so the dashboard states the
-- target, business hours and illustrative deal value it was computed with.

{%- set s = gold_settings() %}

select
    {{ snapshot_time() }} as as_of,
    current_timestamp as built_at,
    {{ dbt.string_literal(s['timezone']) }} as business_timezone,
    {{ s['business_day_start_hour'] }} as business_day_start_hour,
    {{ s['business_day_end_hour'] }} as business_day_end_hour,
    {{ s['business_last_isodow'] }} as business_last_isodow,
    cast({{ s['response_target_hours'] }} as numeric) as response_target_business_hours,
    {{ s['deal_value_php'] }} as deal_value_php,
    {{ s['speed_to_lead_maturity_days'] }} as speed_to_lead_maturity_days,
    {{ s['kpi_period_days'] }} as kpi_period_days
