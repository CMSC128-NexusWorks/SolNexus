"""Create the enrichment schema and enrichment.conversation_extractions (FR-13, SNX-38).

Revision ID: 0035
Revises: 0034
Create Date: 2026-12-08

Architecture decision 11 (conversation-enrichment-v1.md): LLM output is a versioned, append-only suggestion that dbt
reads; it never overwrites staff state in `app`. One row per extraction attempt, failures included, so a refused or
failed thread is visible rather than silently missing.

The partial unique index is the cache: a thread is sent to the provider again only when its content, the provider, the
model or the prompt version changes. Transport and quota errors are excluded from it, so they are retried on a later
run. Message text is never stored here: only the structured fields the model returned.
"""

from alembic import op

revision = "0035"
down_revision = "0034"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE SCHEMA IF NOT EXISTS enrichment")
    op.execute(
        "COMMENT ON SCHEMA enrichment IS "
        "'Append-only LLM suggestions (FR-13). Alembic-owned; written by Airflow, read by dbt.'"
    )
    op.execute(
        """
        CREATE TABLE enrichment.conversation_extractions (
            extraction_id     uuid        NOT NULL DEFAULT gen_random_uuid(),
            source_channel    text        NOT NULL,
            source_account_id text        NOT NULL,
            source_thread_id  text        NOT NULL,
            content_sha256    text        NOT NULL,
            message_count     integer     NOT NULL,
            last_message_at   timestamptz NULL,
            provider          text        NOT NULL,
            model             text        NOT NULL,
            served_model      text        NULL,
            prompt_version    text        NOT NULL,
            status            text        NOT NULL,
            fields            jsonb       NULL,
            topic             text        NULL,
            customer_intent   text        NULL,
            urgency           text        NULL,
            stage_signal      text        NULL,
            input_tokens      integer     NULL,
            output_tokens     integer     NULL,
            error_summary     text        NULL,
            airflow_run_id    text        NULL,
            created_at        timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT conversation_extractions_pkey PRIMARY KEY (extraction_id),
            CONSTRAINT conversation_extractions_channel_check CHECK (source_channel IN ('gmail')),
            CONSTRAINT conversation_extractions_hash_check CHECK (content_sha256 ~ '^[0-9a-f]{64}$'),
            CONSTRAINT conversation_extractions_count_check CHECK (message_count >= 1),
            CONSTRAINT conversation_extractions_status_check CHECK (
                status IN ('succeeded', 'refused', 'invalid_output', 'error')
            ),
            -- Fields exist exactly for a successful, schema-valid answer.
            CONSTRAINT conversation_extractions_fields_check CHECK (
                (status = 'succeeded') = (fields IS NOT NULL)
                AND (fields IS NULL OR jsonb_typeof(fields) = 'object')
            ),
            CONSTRAINT conversation_extractions_urgency_check CHECK (urgency IN ('low', 'medium', 'high'))
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX conversation_extractions_cache_key
            ON enrichment.conversation_extractions
               (source_account_id, source_thread_id, content_sha256, provider, model, prompt_version)
            WHERE status <> 'error'
        """
    )
    op.execute(
        "CREATE INDEX conversation_extractions_thread_idx ON enrichment.conversation_extractions "
        "(source_account_id, source_thread_id, created_at DESC)"
    )
    op.execute(
        """
        CREATE TRIGGER conversation_extractions_append_only
            BEFORE UPDATE OR DELETE ON enrichment.conversation_extractions
            FOR EACH ROW EXECUTE FUNCTION app.reject_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER conversation_extractions_no_truncate
            BEFORE TRUNCATE ON enrichment.conversation_extractions
            FOR EACH STATEMENT EXECUTE FUNCTION app.reject_mutation()
        """
    )


def downgrade() -> None:
    # No CASCADE: fail loudly instead of silently dropping data a later revision left behind (see 0001).
    op.execute("DROP TABLE enrichment.conversation_extractions")
    op.execute("DROP SCHEMA enrichment")
