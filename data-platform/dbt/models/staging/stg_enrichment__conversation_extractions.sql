-- LLM extractions per Gmail thread (conversation-enrichment-v1.md). Only successful, schema-valid answers are kept,
-- and only their structured fields: message text is never stored in enrichment, so none can reach a model.
-- The parser version names the provider, model and prompt that produced a suggestion, as silver requires of every
-- derived value (tests/assert_interaction_suggestions_have_parser_version.sql).
select
    extraction_id,
    source_channel,
    source_account_id,
    source_thread_id,
    content_sha256,
    message_count,
    last_message_at,
    provider,
    model,
    prompt_version,
    'llm:' || provider || ':' || model || '/' || prompt_version as parser_version,
    fields,
    topic,
    customer_intent,
    urgency,
    stage_signal,
    created_at
from {{ source('enrichment', 'conversation_extractions') }}
where status = 'succeeded'
