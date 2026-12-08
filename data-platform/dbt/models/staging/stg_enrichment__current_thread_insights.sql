-- The current AI insight per Gmail thread (conversation-enrichment-v1.md, "How the insights are used"): the newest
-- successful extraction that still describes the thread as it is now, recorded by the build's snapshot time.
--
-- "Still describes": its last_message_at equals the latest event time of the thread's messages in bronze. The
-- pipeline's content hash cannot be recomputed in SQL (it hashes text after quote stripping), but bronze is
-- append-only, so a thread's content only changes by gaining a message, which moves its latest time. An insight about
-- an older version of a conversation is therefore never shown as current; the next enrichment run replaces it.

with thread_latest as (
    select source_account_id, source_thread_id, max(source_event_at) as last_message_at
    from {{ ref('stg_bronze__raw_messages') }}
    where source_channel = 'gmail' and source_thread_id is not null
    group by source_account_id, source_thread_id
)

select distinct on (e.source_account_id, e.source_thread_id)
    e.source_account_id,
    e.source_thread_id,
    e.extraction_id,
    e.last_message_at,
    e.fields,
    e.fields ->> 'summary' as summary,
    e.topic,
    e.customer_intent,
    e.urgency,
    e.stage_signal,
    e.parser_version,
    e.created_at
from {{ ref('stg_enrichment__conversation_extractions') }} as e
inner join thread_latest as t
    on  t.source_account_id = e.source_account_id
    and t.source_thread_id = e.source_thread_id
    and t.last_message_at = e.last_message_at
where e.source_channel = 'gmail' and e.created_at <= {{ snapshot_time() }}
order by e.source_account_id, e.source_thread_id, e.created_at desc, e.extraction_id desc
