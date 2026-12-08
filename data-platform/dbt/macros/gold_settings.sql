{#
  The gold analytics settings as validated values (docs/contracts/gold-analytics-v1.md, "Settings").

  Every gold model reads its settings through this macro, never through var() directly, so one bad override fails the
  build at compile time, before any table is replaced, instead of publishing numbers built on a nonsense setting.
  The time zone is also checked against a strict pattern because it is pasted into SQL as a literal.
#}
{% macro gold_settings() -%}
    {%- set values = {} -%}
    {%- set tz = var('business_timezone') | string | trim -%}
    {%- if not modules.re.match('^[A-Za-z][A-Za-z0-9_+/-]{1,63}$', tz) -%}
        {{ exceptions.raise_compiler_error("business_timezone must be an IANA zone name such as Asia/Manila, got '" ~ tz ~ "'") }}
    {%- endif -%}
    {%- do values.update({'timezone': tz}) -%}
    {%- set whole = {
        'business_day_start_hour': [0, 23],
        'business_day_end_hour': [1, 24],
        'business_last_isodow': [1, 7],
        'deal_value_php': [0, 1000000000],
        'speed_to_lead_maturity_days': [0, 3650],
        'kpi_period_days': [1, 366],
    } -%}
    {%- for name, bounds in whole.items() -%}
        {%- set raw = var(name) | string | trim -%}
        {%- if not raw.isdigit() or (raw | int) < bounds[0] or (raw | int) > bounds[1] -%}
            {{ exceptions.raise_compiler_error(name ~ " must be a whole number from " ~ bounds[0] ~ " to " ~ bounds[1] ~ ", got '" ~ raw ~ "'") }}
        {%- endif -%}
        {%- do values.update({name: raw | int}) -%}
    {%- endfor -%}
    {%- if values['business_day_start_hour'] >= values['business_day_end_hour'] -%}
        {{ exceptions.raise_compiler_error("business_day_start_hour must be before business_day_end_hour") }}
    {%- endif -%}
    {#- The target may be fractional (1.5 hours), so it is checked as a positive decimal. -#}
    {%- set target = var('response_target_business_hours') | string | trim -%}
    {%- if not modules.re.match('^[0-9]{1,3}([.][0-9]{1,2})?$', target) or (target | float) <= 0 -%}
        {{ exceptions.raise_compiler_error("response_target_business_hours must be a positive number of hours, got '" ~ target ~ "'") }}
    {%- endif -%}
    {%- do values.update({'response_target_seconds': ((target | float) * 3600) | int}) -%}
    {%- do values.update({'response_target_hours': target | float}) -%}
    {#- One business day in seconds: the "4h to 1 business day" speed bucket ends here. -#}
    {%- do values.update({'business_day_seconds': (values['business_day_end_hour'] - values['business_day_start_hour']) * 3600}) -%}
    {{ return(values) }}
{%- endmacro %}


{#- A timestamptz expression as local wall-clock time in the business time zone (a timestamp without zone). -#}
{% macro to_business_local(ts) -%}
    (({{ ts }}) at time zone {{ dbt.string_literal(gold_settings()['timezone']) }})
{%- endmacro %}
