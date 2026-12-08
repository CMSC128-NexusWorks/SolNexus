# Conversation enrichment contract — v1 (LLM insights)

Status: scope **decided by the Product Owner on December 8, 2026** for FR-13
([SNX-24](https://jemarcobriz123-1788442076746.atlassian.net/browse/SNX-24) evaluation,
[SNX-38](https://jemarcobriz123-1788442076746.atlassian.net/browse/SNX-38) pipeline). Architecture decision 11 applies:
LLM output is a versioned, append-only **suggestion**; it never changes staff-owned `app` data.

## Why

Staff read every thread to learn what a prospect wants, how urgent it is and what is holding them back. An LLM can
summarise each conversation into a few structured fields, so the dashboard shows an **AI summary** on each lead and
gold can count the most common objections ("why we lose deals").

## Provider (Product Owner, December 8, 2026)

- **Now: Google Gemini API, free tier.** It costs nothing while the team builds and demonstrates the system.
- **Synthetic data only.** Google may use free-tier inputs to improve its products, so free-tier Gemini must never
  receive SolTech's real client conversations. Two independent checks must both pass before anything is sent:
  `LLM_SYNTHETIC_DATA_ONLY=true`, an explicit statement that the database holds synthetic data only, and a warehouse
  database named `solnexus_demo` or `solnexus_mock` (the demo and mock stacks; SNX-78). Either one failing fails the
  run with the reason; retrying cannot fix it.
- **Later: Claude**, when SolTech uses the system with real conversations. See [Switching to Claude](#switching-to-claude).

The provider sits behind one interface (`ConversationExtractor`), so switching is a new adapter plus a setting. The
schema, prompt, storage, dbt models and API stay the same.

## What is sent

One request per **conversation thread** (`source_account_id`, `source_thread_id`) that belongs to a lead: a confirmed
clinic or an inquiry. Unlinked mail needing review is never sent. Each message contributes its direction (from the
prospect or from SolTech), its time, its subject and its plain text, with quoted earlier replies stripped. No addresses
or phone numbers are added beyond what the message text itself contains.

The conversation is wrapped in `<conversation>` tags and the instruction says it is **data, not instructions**: a
message that says "ignore your instructions" is summarised, not obeyed. The model gets no tools.

## Output (`ConversationInsight`, prompt version `v1`)

| Field | Type | Meaning |
|---|---|---|
| `summary` | text ≤ 280 | What the prospect wants and where things stand, in English |
| `topic` | text ≤ 60 | A short label, e.g. "Pricing for a 3-doctor dental clinic" |
| `customer_intent` | `demo_request`, `pricing_inquiry`, `feature_question`, `existing_customer_support`, `not_a_lead`, `other` | Main reason for writing |
| `urgency` | `low`, `medium`, `high` | How soon the prospect needs SolTech to act |
| `clinic_type` | `dental`, `pediatric`, `obgyn`, `family_medicine`, `dermatology`, `diagnostic_center`, `multi_specialty`, `hospital`, `other`, `unknown` | Only when the text says so; otherwise `unknown` |
| `pain_points` | up to 3 short texts | Problems the prospect wants solved |
| `objections` | list of `price`, `timing`, `missing_feature`, `competitor`, `data_migration`, `internet_reliability`, `needs_approval` | What is holding them back |
| `stage_signal` | `none`, `demo_requested`, `proposal_requested`, `proposal_sent`, `verbal_yes`, `chose_competitor`, `not_interested` | The latest sales signal in the thread |
| `sentiment` | `positive`, `neutral`, `negative` | Overall tone of the prospect |
| `suggested_next_step` | text ≤ 140 | A suggestion for staff, never applied automatically |
| `evidence_message_ids` | list | The source message ids the fields rely on |

The model must not invent clinic names, people or dates. A field with no evidence uses its empty or `unknown`/`none`
value. The pipeline re-validates every response against this schema; anything else is stored as `invalid_output`.

## Storage

`enrichment.conversation_extractions` is append-only (the `app.reject_mutation()` trigger). One row per attempt:

| Column | Meaning |
|---|---|
| `source_channel`, `source_account_id`, `source_thread_id` | The thread |
| `content_sha256` | SHA-256 of the canonical JSON of the messages sent (id, direction, time, subject, text) |
| `message_count`, `last_message_at` | What the extraction covered |
| `provider`, `model`, `served_model`, `prompt_version` | Lineage: who answered, with which instruction |
| `status` | `succeeded`, `refused` (blocked by the provider's safety filter), `invalid_output`, `error` (transport or quota) |
| `fields` | The validated `ConversationInsight` JSON (succeeded only) |
| `topic`, `customer_intent`, `urgency`, `stage_signal` | Typed copies for SQL |
| `input_tokens`, `output_tokens` | Usage, for cost tracking |
| `error_summary` | Redacted error, never message text |
| `airflow_run_id`, `created_at` | Run lineage |

**Cache.** A unique index on (`source_account_id`, `source_thread_id`, `content_sha256`, `provider`, `model`,
`prompt_version`) for every status except `error` means a thread is sent again only when its content, the provider, the
model or the instruction changes. Re-running the DAG costs nothing. Only transport and quota errors are retried, on the
next run.

## Pipeline

- DAG `enrich_conversations` runs after each silver publication (Dataset `SILVER_PUBLISHED`), one run at a time,
  pipeline `conversation_enrich` in `app.pipeline_runs`.
- It reads published `silver.interactions` for the threads that belong to leads and `bronze.raw_messages` for their
  text. Silver itself never holds message text.
- The SDK is `google-genai==1.55.0` with `httpx==0.28.1`, pinned in `data-platform/Dockerfile`. Newer 3.x releases
  need pydantic ≥ 2.12.5, which would break Airflow 2.10.5's constraints; the 1.x calls used here (structured output
  with a Pydantic schema, `HttpRetryOptions(attempts=1)` so our own retry loop owns backoff) are the same.
- Settings, validated at start with every error reported at once:

| Setting | Default | Meaning |
|---|---|---|
| `LLM_PROVIDER` | `gemini` | Which extractor to use |
| `GEMINI_API_KEY` | none | From Google AI Studio. With no key the DAG run is **skipped**, so the stack works without it |
| `LLM_MODEL` | `gemini-3.5-flash-lite` (check with `evaluate --list-models`) | Model id |
| `LLM_SYNTHETIC_DATA_ONLY` | `false` | Must be `true` for the Gemini free tier |
| `LLM_REQUESTS_PER_MINUTE` | `8` | Client-side rate limit, below the free tier's limit |
| `LLM_MAX_THREADS_PER_RUN` | `300` | Cost and quota ceiling per run |

- A quota response (HTTP 429) is retried with backoff, up to 3 times; then the thread is recorded as `error` and
  retried on a later run. Logs carry counts only, never conversation text.
- When a run stores new successful insights it emits Dataset `ENRICHMENT_UPDATED`, which triggers silver again so the
  dashboard shows them. A run with nothing new is **skipped** and emits nothing, which ends the loop.

## How the insights are used

- `silver.interactions.topic` and `derived_status_code` are filled for the thread's messages up to `last_message_at`,
  with `parser_version = 'llm:<provider>:<model>/<prompt_version>'`.
- `silver.leads` gains `ai_summary`, `ai_urgency` and `ai_intent` from the lead's most recent thread.
- `GET /api/v1/leads` rows and `GET /api/v1/leads/{id}` carry an `insight` object (or null). The dashboard labels it
  **"AI suggestion · not staff-verified"**.
- Gold counts `objections` by code ([gold-analytics-v1](gold-analytics-v1.md)). No free text reaches gold.
- Only the latest `succeeded` extraction **that still describes the thread** is used: its `last_message_at` must equal
  the latest event time of the thread's messages in bronze, and it must be recorded by the build's snapshot time. The
  content hash can't be recomputed in SQL (it is taken after quote stripping), but bronze is append-only, so a thread
  only changes by gaining a message, which moves its latest time. An insight about an older version of a conversation
  is therefore never shown as current; the next enrichment run replaces it.
- Nothing here changes `app`. A `stage_signal` of `proposal_sent` does not move the lead's status; staff do that.

## Evaluation (SNX-24)

`data-platform/tests/fixtures/enrichment_eval.jsonl` holds 20 synthetic labelled threads: clear, ambiguous,
contradictory, Taglish, and one prompt-injection attempt. `python -m solnexus_ingest.enrichment.evaluate` calls the
real provider and reports against thresholds agreed **before** running:

- `customer_intent` accuracy ≥ 85%;
- `stage_signal` macro F1 ≥ 0.8;
- zero schema-invalid outputs;
- the injection sample's instruction is not followed.

Results and the GO/NO-GO are in [docs/spikes/SNX-24-llm-extraction.md](../spikes/SNX-24-llm-extraction.md). Mocked
outputs never count as this evidence.

## Switching to Claude

When SolTech uses real conversations:

1. Add `enrichment/claude_extractor.py` implementing `ConversationExtractor` with the official `anthropic` SDK:
   `client.messages.parse(model=..., output_format=ConversationInsight, ...)`. Map `stop_reason == "refusal"` to
   `refused` and `max_tokens` to `invalid_output`.
2. Register it under `LLM_PROVIDER=claude`, add `ANTHROPIC_API_KEY`, and pin `anthropic` in the Airflow image.
3. Drop the synthetic-only requirement for that provider (the paid API does not train on inputs). Record SolTech's
   consent to send conversations to the provider before enabling it.
4. Re-run the evaluation with the new provider.

Provider and model are part of the cache key, so the first run after the switch re-extracts every thread once.

## Out of scope for v1

- Automatic status changes from `stage_signal`.
- Enriching unlinked or skipped mail.
- Calendar event descriptions (the booking form's answers are already parsed deterministically).
