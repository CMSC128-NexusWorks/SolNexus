-- gold.data_coverage: one row per check, unique on check_name (gold-analytics-v1.md, "Principles": unknown is null,
-- and missing evidence is disclosed). The dashboard shows non-zero checks under the charts, so a number that leaves
-- something out says so.

with journeys as (select * from {{ ref('lead_journeys') }}),

threads as (
    select distinct source_account_id, source_thread_id
    from {{ ref('int_journey_messages') }}
    where source_thread_id is not null
),

enriched as (
    select distinct source_account_id, source_thread_id
    from {{ ref('stg_enrichment__conversation_extractions') }}
),

checks(display_order, check_name, description, affected) as (
    values
        (1, 'messages_without_event_time',
            'Messages with no provider time: counted, but not in response times',
            (select coalesce(sum(untimed_message_count), 0) from journeys)),
        (2, 'legacy_closed_without_outcome',
            'Leads closed before outcomes were recorded: neither won nor lost',
            (select count(*) from journeys where journey_status = 'closed_unknown')),
        (3, 'journeys_without_contact_time',
            'Leads with no conversation or booking (e.g. imported from the workbook): in no cohort',
            (select count(*) from journeys where contacted_at is null)),
        (4, 'import_baselines_ignored',
            'Statuses read from the legacy workbook: never used to time a stage',
            (select coalesce(sum(baseline_event_count), 0) from journeys)),
        (5, 'threads_without_ai_insight',
            'Lead conversations the AI has not summarised yet',
            (select count(*) from threads t
              where not exists (select 1 from enriched e
                                where e.source_account_id = t.source_account_id
                                  and e.source_thread_id = t.source_thread_id))),
        (6, 'lead_threads',
            'Lead conversations in total (the base of the AI coverage check)',
            (select count(*) from threads))
)

select display_order, check_name, description, cast(affected as bigint) as affected
from checks
