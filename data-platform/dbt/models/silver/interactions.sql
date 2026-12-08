-- silver.interactions: one row per bronze message, unique on raw_message_id.
--
-- clinic_id is set only when BOTH hold (docs/database.md "Silver contract"):
--   1. the message's app.message_resolutions row is 'linked', and
--   2. an ACTIVE app.clinic_source_identities mapping for the message's exact
--      (source_channel, source_account_id, external_participant_id) points to that same clinic.
-- Check 2 guards against a stale resolution: after staff revoke or correct a mapping, the
-- resolution job re-checks messages in batches, and until it does, the old 'linked' row must
-- not keep the message in the wrong clinic's history.
--
-- inquiry_id (SNX-73, lead follow-up contract) is set when the message is NOT linked to a clinic and an OPEN
-- inquiry has the message's exact (source_channel, source_account_id, external_participant_id). That is how an
-- inquiry's conversation is found: inquiry messages never link to a clinic (there is none yet). When staff
-- confirm the inquiry, it closes and the new mapping links the same messages to the clinic, so a message never
-- counts toward both.

with messages as (
    select * from {{ ref('stg_bronze__raw_messages') }}
),

resolutions as (
    select * from {{ ref('stg_app__message_resolutions') }}
),

open_inquiries as (
    -- At most one open inquiry per identity key (partial unique index), so joining on the key cannot duplicate a
    -- message row. An inquiry without a participant (incomplete identity) has no key to match.
    select * from {{ ref('stg_app__lead_inquiries') }}
    where state = 'open' and external_participant_id is not null
),

thread_insights as (
    -- At most one current insight per thread (stg_enrichment__current_thread_insights), so the join cannot duplicate.
    select * from {{ ref('stg_enrichment__current_thread_insights') }}
),

active_mappings as (
    -- At most one active mapping per source key (partial unique index), so joining on the
    -- key cannot duplicate a message row.
    select * from {{ ref('stg_app__clinic_source_identities') }}
    where is_active
),

joined as (
    select
        m.raw_message_id,
        m.source_channel,
        m.source_account_id,
        m.source_message_id,
        m.source_thread_id,
        m.external_participant_id,
        m.direction,
        m.source_event_at,
        m.ingested_at,
        -- Null when the resolution job has not processed the message yet.
        r.resolution_status,
        r.review_reason,
        r.clinic_id as resolved_clinic_id,
        am.mapping_id as active_mapping_id,
        oi.inquiry_id as open_inquiry_id,
        ti.topic as insight_topic,
        ti.stage_signal as insight_stage_signal,
        ti.parser_version as insight_parser_version,
        -- Both checks pass only when the active mapping names the clinic the resolution chose.
        (r.resolution_status = 'linked' and am.clinic_id = r.clinic_id) is true as is_linked
    from messages as m
    -- LEFT joins: every message stays in silver, linked or not, so nothing silently disappears.
    left join resolutions as r
        on r.raw_message_id = m.raw_message_id
    left join active_mappings as am
        on  am.source_channel = m.source_channel
        and am.source_account_id = m.source_account_id
        and am.external_participant_id = m.external_participant_id
    left join open_inquiries as oi
        on  oi.source_channel = m.source_channel
        and oi.source_account_id = m.source_account_id
        and oi.external_participant_id = m.external_participant_id
    left join thread_insights as ti
        on  m.source_channel = 'gmail'
        and ti.source_account_id = m.source_account_id
        and ti.source_thread_id = m.source_thread_id
)

select
    raw_message_id,
    source_channel,
    source_account_id,
    source_message_id,
    source_thread_id,
    external_participant_id,
    direction,
    -- Provider event time only; never replaced by ingested_at, because sync time is not
    -- conversation time (contract: last_contact_at must come from a trustworthy event time).
    source_event_at as event_at,
    ingested_at,
    resolution_status,
    review_reason,
    is_linked,
    case when is_linked then resolved_clinic_id end as clinic_id,
    case when is_linked then active_mapping_id end as mapping_id,
    -- A clinic link wins: a message belongs to one lead at most.
    case when not is_linked then open_inquiry_id end as inquiry_id,
    -- Suggestions (columns per docs/contracts/phase1-erd-schema-draft.md), never written back to app. Since FR-13
    -- they come from the thread's current AI insight (conversation-enrichment-v1.md); parser_version names the
    -- provider, model and prompt ('llm:gemini:<model>/v1'), and is null when no insight applies.
    insight_topic as topic,
    -- The AI's latest sales signal as a status suggestion. Staff still change the status; this never does.
    case insight_stage_signal
        when 'demo_requested' then 'awaiting_demo'
        when 'proposal_sent' then 'proposal_sent'
        when 'chose_competitor' then 'closed'
        when 'not_interested' then 'closed'
    end as derived_status_code,
    cast(null as date) as derived_next_action_date,
    case when insight_topic is not null or insight_stage_signal is not null then insight_parser_version end
        as parser_version
from joined
