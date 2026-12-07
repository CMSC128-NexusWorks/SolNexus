{#
  Seconds between two timestamptz values that fall inside business hours (gold-analytics-v1.md, "Response time").

  Business hours are Monday (ISO 1) to business_last_isodow, business_day_start_hour to business_day_end_hour, in
  business_timezone. The expression walks the local calendar days the interval touches (generate_series) and adds,
  for each business day, the overlap of the interval with that day's opening hours. Example with the defaults: a
  message at Saturday 17:50 answered Monday 08:10 took 20 business minutes (Sunday is closed).

  Null when either end is null or the end is before the start: an unknown time is never reported as 0 seconds.
  Local wall-clock arithmetic is exact for zones without daylight saving time, such as Asia/Manila; on a DST change
  day an overlap could be off by the shifted hour, which v1 accepts (no SolTech office observes DST).
#}
{% macro business_seconds_between(start_ts, end_ts) -%}
    {%- set s = gold_settings() -%}
    {%- set local_start = to_business_local(start_ts) -%}
    {%- set local_end = to_business_local(end_ts) -%}
    (case
        when ({{ start_ts }}) is null or ({{ end_ts }}) is null or ({{ end_ts }}) < ({{ start_ts }}) then null
        else (
            select coalesce(sum(greatest(0, extract(epoch from (
                least({{ local_end }}, business_day.day + make_interval(hours => {{ s['business_day_end_hour'] }}))
                - greatest({{ local_start }}, business_day.day + make_interval(hours => {{ s['business_day_start_hour'] }}))
            )))), 0)::bigint
            from generate_series(
                date_trunc('day', {{ local_start }}),
                date_trunc('day', {{ local_end }}),
                interval '1 day'
            ) as business_day(day)
            where extract(isodow from business_day.day) <= {{ s['business_last_isodow'] }}
        )
    end)
{%- endmacro %}
