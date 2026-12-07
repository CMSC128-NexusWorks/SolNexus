{#
  The time this silver build treats as "now" (lead follow-up contract, "As of the snapshot").

  Airflow passes the build's snapshot time as the `as_of` variable: the moment it started reading bronze and app,
  which publish() records as published_at. Every comparison with "now" in one build then uses that one time, so
  "upcoming" and "waiting for N days" mean the same thing on every row and match the published_at staff see.
  Without the variable (a developer's local `dbt build`) it falls back to the transaction's start time.
#}
{% macro snapshot_time() -%}
    {%- set as_of = var('as_of', none) -%}
    {%- if as_of -%}
        cast({{ dbt.string_literal(as_of) }} as timestamptz)
    {%- else -%}
        current_timestamp
    {%- endif -%}
{%- endmacro %}
