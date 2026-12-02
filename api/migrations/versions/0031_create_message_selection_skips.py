"""Create app.message_selection_skips: Gmail messages selection decided not to ingest (SNX-77).

Revision ID: 0031
Revises: 0030
Create Date: 2026-12-02

Gmail selection (docs/contracts/gmail-selection-v1.md) decides, before anything is stored, whether a message is
client communication. A skipped message is never downloaded in full and never stored; this table keeps only the
decision, so "why was this email not ingested?" has an answer, skips can be counted per rule, and a later rules
version can be audited against the earlier one.

It deliberately has no addresses, subjects, snippets or bodies: only Gmail's IDs (enough to find the message in
Gmail again), the rule and its version. It lives in `app`, not `bronze`, because it records a decision about
evidence, not evidence.
"""

from alembic import op

revision = "0031"
down_revision = "0030"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE app.message_selection_skips (
            skip_id           uuid        NOT NULL DEFAULT gen_random_uuid(),
            source_channel    text        NOT NULL DEFAULT 'gmail',
            source_account_id text        NOT NULL,
            source_message_id text        NOT NULL,
            source_thread_id  text        NULL,
            rule_code         text        NOT NULL,
            rules_version     text        NOT NULL,
            job_run_id        text        NULL,
            decided_at        timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT message_selection_skips_pkey PRIMARY KEY (skip_id),
            -- One decision per message and rules version: a replayed scan adds nothing, and re-selecting under a new
            -- version (a forced full sync) records that version's decision beside the earlier one.
            CONSTRAINT message_selection_skips_decision_key
                UNIQUE (source_account_id, source_message_id, rules_version),
            CONSTRAINT message_selection_skips_source_channel_check CHECK (source_channel = 'gmail'),
            -- The contract's skipping rules; the including rules never write here.
            CONSTRAINT message_selection_skips_rule_code_check CHECK (
                rule_code IN ('not_exchanged_mail', 'internal_only', 'automated', 'gmail_category', 'excluded_sender')
            ),
            CONSTRAINT message_selection_skips_ids_check CHECK (
                btrim(source_account_id) <> '' AND btrim(source_message_id) <> '' AND btrim(rules_version) <> ''
            ),
            CONSTRAINT message_selection_skips_account_canonical_check CHECK (
                source_account_id = lower(source_account_id)
            )
        )
        """
    )
    # Skip counts per rule for an account, newest first (operators' "what is being filtered?" question).
    op.execute(
        """
        CREATE INDEX message_selection_skips_rule_idx ON app.message_selection_skips
            (source_account_id, rule_code, decided_at)
        """
    )
    op.execute(
        """
        CREATE TRIGGER message_selection_skips_append_only
            BEFORE UPDATE OR DELETE ON app.message_selection_skips
            FOR EACH ROW EXECUTE FUNCTION app.reject_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER message_selection_skips_no_truncate
            BEFORE TRUNCATE ON app.message_selection_skips
            FOR EACH STATEMENT EXECUTE FUNCTION app.reject_mutation()
        """
    )
    op.execute(
        "COMMENT ON TABLE app.message_selection_skips IS "
        "'Gmail messages selection skipped, one row per message and rules version. Content-free and append-only.'"
    )


def downgrade() -> None:
    # Skip records are decisions, not evidence: dropping them loses no data (re-selection can recreate them).
    op.execute("DROP TABLE app.message_selection_skips")
