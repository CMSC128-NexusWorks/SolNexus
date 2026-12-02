{#
  The lead follow-up thresholds as validated integers (docs/contracts/lead-follow-up-v1.md, "Thresholds").

  Read once by silver.leads. A value that is not a whole number, is negative, or would make "quiet" come after
  "suggest closing" fails the build at compile time, before any table is replaced, instead of publishing
  suggestions that contradict each other.
#}
{% macro follow_up_thresholds() -%}
    {%- set names = ['reply_owed_after_hours', 'prospect_quiet_after_days', 'suggest_close_after_days'] -%}
    {%- set values = {} -%}
    {%- for name in names -%}
        {%- set raw = var(name) | string | trim -%}
        {%- if not raw.isdigit() -%}
            {{ exceptions.raise_compiler_error(name ~ " must be a whole number of hours or days >= 0, got '" ~ raw ~ "'") }}
        {%- endif -%}
        {%- do values.update({name: raw | int}) -%}
    {%- endfor -%}
    {%- if values['prospect_quiet_after_days'] >= values['suggest_close_after_days'] -%}
        {{ exceptions.raise_compiler_error(
            "prospect_quiet_after_days (" ~ values['prospect_quiet_after_days'] ~ ") must be smaller than "
            ~ "suggest_close_after_days (" ~ values['suggest_close_after_days'] ~ ")") }}
    {%- endif -%}
    {{ return(values) }}
{%- endmacro %}
