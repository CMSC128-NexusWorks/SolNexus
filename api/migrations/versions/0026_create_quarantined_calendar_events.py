"""Create bronze.quarantined_calendar_events (SNX-71, FR-22).

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-01

A calendar event version the connector could not parse, or that PostgreSQL rejected. Recording it here lets the
scan finish and save its sync token: without this, one malformed event would fail every scan forever, because the
token only moves after the whole page is stored (docs/contracts/google-calendar-v1.md, Quarantine). The same rule
as bronze.quarantined_messages, keyed like bronze.raw_calendar_events.
"""

from alembic import op

revision = "0026"
down_revision = "0025"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE bronze.quarantined_calendar_events (
            quarantine_id      uuid        NOT NULL DEFAULT gen_random_uuid(),
            source_channel     text        NOT NULL DEFAULT 'google_calendar',
            source_account_id  text        NOT NULL,
            source_calendar_id text        NOT NULL,
            source_event_id    text        NOT NULL,
            -- NULL when the version could not be identified, e.g. a cancellation Google sent without an etag: the
            -- reason it cannot enter raw_calendar_events, whose key requires one.
            source_etag        text        NULL,
            -- "<stage>:<exception class>", e.g. parse_error:KeyError or store_error:CheckViolation. Never event
            -- content: titles and attendee addresses stay in payload, which only operators read.
            reason             text        NOT NULL,
            -- The event JSON as received, when it was a JSON object, kept as evidence for fixing the parser.
            payload            jsonb       NULL,
            job_run_id         text        NULL,
            quarantined_at     timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT quarantined_calendar_events_pkey PRIMARY KEY (quarantine_id),
            -- A resync meets the same bad version again; keep the first record only. NULLS NOT DISTINCT (PostgreSQL
            -- 15+) makes two etag-less copies of one event collide too, instead of piling up a row per scan.
            CONSTRAINT quarantined_calendar_events_source_key UNIQUE NULLS NOT DISTINCT
                (source_account_id, source_calendar_id, source_event_id, source_etag),
            CONSTRAINT quarantined_calendar_events_source_channel_check CHECK (source_channel = 'google_calendar'),
            CONSTRAINT quarantined_calendar_events_source_ids_check CHECK (
                btrim(source_account_id) <> '' AND btrim(source_calendar_id) <> '' AND btrim(source_event_id) <> ''
            ),
            -- Canonical lowercase, as in raw_calendar_events, so a later successful ingest has the same key.
            CONSTRAINT quarantined_calendar_events_account_canonical_check CHECK (
                source_account_id = lower(source_account_id)
            ),
            CONSTRAINT quarantined_calendar_events_reason_check CHECK (btrim(reason) <> ''),
            CONSTRAINT quarantined_calendar_events_payload_check CHECK (jsonb_typeof(payload) = 'object')
        )
        """
    )
    op.execute(
        """
        CREATE TRIGGER quarantined_calendar_events_append_only
            BEFORE UPDATE OR DELETE ON bronze.quarantined_calendar_events
            FOR EACH ROW EXECUTE FUNCTION app.reject_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER quarantined_calendar_events_no_truncate
            BEFORE TRUNCATE ON bronze.quarantined_calendar_events
            FOR EACH STATEMENT EXECUTE FUNCTION app.reject_mutation()
        """
    )
    op.execute(
        "COMMENT ON TABLE bronze.quarantined_calendar_events IS "
        "'Calendar event versions a connector could not parse or store. Append-only; a later successful ingest "
        "of the same version still lands in raw_calendar_events.'"
    )


def downgrade() -> None:
    # DROP TABLE is not a row operation, so the append-only triggers do not block it.
    op.execute("DROP TABLE bronze.quarantined_calendar_events")
