"""Create bronze.raw_calendar_events (SNX-71, FR-22).

Revision ID: 0025
Revises: 0024
Create Date: 2026-11-29

Google Calendar bookings (SolTech web app -> Calendly -> Google Calendar), stored as evidence the same way Gmail
messages are, with one difference in grain: a message never changes after it is sent, but an event is moved,
re-titled and cancelled. So a row here is one *version* of one event, and Google's etag is the version identity
(docs/contracts/google-calendar-v1.md#bronze-one-row-per-event-version).
"""

from alembic import op

revision = "0025"
down_revision = "0024"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        CREATE TABLE bronze.raw_calendar_events (
            raw_calendar_event_id   uuid        NOT NULL DEFAULT gen_random_uuid(),
            source_channel          text        NOT NULL DEFAULT 'google_calendar',
            source_account_id       text        NOT NULL,
            source_calendar_id      text        NOT NULL,
            source_event_id         text        NOT NULL,
            source_etag             text        NOT NULL,
            source_updated_at       timestamptz NULL,
            event_status            text        NOT NULL,
            external_participant_id text        NULL,
            starts_at               timestamptz NULL,
            ends_at                 timestamptz NULL,
            event_timezone          text        NULL,
            ingested_at             timestamptz NOT NULL DEFAULT now(),
            raw_payload             jsonb       NOT NULL,
            parsed_payload          jsonb       NULL,
            CONSTRAINT raw_calendar_events_pkey PRIMARY KEY (raw_calendar_event_id),
            -- Replay protection. The etag is Google's own version identity, so a retried page that returns the
            -- same version stores nothing (ON CONFLICT DO NOTHING), while a moved or cancelled event, which gets a
            -- new etag, stores one more row. Event IDs are unique only within one calendar, hence the scope.
            CONSTRAINT raw_calendar_events_version_key
                UNIQUE (source_account_id, source_calendar_id, source_event_id, source_etag),
            -- Lineage only: identity resolution uses the Gmail key of the same Google account (identity contract).
            CONSTRAINT raw_calendar_events_source_channel_check CHECK (source_channel = 'google_calendar'),
            CONSTRAINT raw_calendar_events_status_check CHECK (event_status IN ('confirmed', 'tentative', 'cancelled')),
            -- A blank ID would make unrelated events collide on one key; the connector quarantines those instead.
            CONSTRAINT raw_calendar_events_source_ids_check CHECK (
                btrim(source_account_id) <> '' AND btrim(source_calendar_id) <> ''
                AND btrim(source_event_id) <> '' AND btrim(source_etag) <> ''
            ),
            -- Addresses are stored canonical (lowercase) so they match app.clinic_source_identities exactly; a
            -- mixed-case copy would silently miss its staff-confirmed mapping and open a duplicate inquiry.
            CONSTRAINT raw_calendar_events_account_canonical_check CHECK (source_account_id = lower(source_account_id)),
            -- Blank means unknown: store NULL (not exactly one external attendee), so resolution reports
            -- incomplete_source_identity instead of matching on an empty string.
            CONSTRAINT raw_calendar_events_participant_check CHECK (
                btrim(external_participant_id) <> '' AND external_participant_id = lower(external_participant_id)
            ),
            -- A cancellation arrives in Google's minimal form (id and status guaranteed, times omitted), so times
            -- may be NULL only for a cancelled version. A live event always has a start; an all-day event's starts
            -- at midnight in event_timezone, with all-day recorded in parsed_payload.
            CONSTRAINT raw_calendar_events_start_check CHECK (event_status = 'cancelled' OR starts_at IS NOT NULL),
            CONSTRAINT raw_calendar_events_span_check CHECK (ends_at >= starts_at),
            -- The item exactly as the API returned it. jsonb normalizes whitespace and key order, which is fine
            -- here: byte equality is not version equality for JSON (the etag is), unlike Gmail's RFC 822 bytes.
            CONSTRAINT raw_calendar_events_raw_payload_check CHECK (jsonb_typeof(raw_payload) = 'object'),
            CONSTRAINT raw_calendar_events_parsed_payload_check CHECK (jsonb_typeof(parsed_payload) = 'object')
        )
        """
    )
    # Every version of one event, in Google's order: silver picks the latest, the connector compares with the last.
    op.execute(
        """
        CREATE INDEX raw_calendar_events_event_idx ON bronze.raw_calendar_events
            (source_account_id, source_calendar_id, source_event_id, source_updated_at)
        """
    )
    # Re-evaluation after a mapping change scans one exact identity key. The key's channel is always gmail for
    # calendar events (one Google account, one email identity), so account + attendee is the whole key here.
    op.execute(
        """
        CREATE INDEX raw_calendar_events_source_identity_idx ON bronze.raw_calendar_events
            (source_account_id, external_participant_id)
            WHERE external_participant_id IS NOT NULL
        """
    )
    # Incremental dbt and catch-up read by arrival time, not by event time.
    op.execute("CREATE INDEX raw_calendar_events_ingested_at_idx ON bronze.raw_calendar_events (ingested_at)")
    op.execute(
        """
        CREATE TRIGGER raw_calendar_events_append_only
            BEFORE UPDATE OR DELETE ON bronze.raw_calendar_events
            FOR EACH ROW EXECUTE FUNCTION app.reject_mutation()
        """
    )
    # Row-level triggers do not fire on TRUNCATE.
    op.execute(
        """
        CREATE TRIGGER raw_calendar_events_no_truncate
            BEFORE TRUNCATE ON bronze.raw_calendar_events
            FOR EACH STATEMENT EXECUTE FUNCTION app.reject_mutation()
        """
    )
    op.execute(
        "COMMENT ON TABLE bronze.raw_calendar_events IS "
        "'One row per version of one Google Calendar event, append-only. A change or cancellation is a new row; "
        "silver decides what the versions mean.'"
    )
    op.execute(
        "COMMENT ON COLUMN bronze.raw_calendar_events.source_etag IS "
        "'Google''s version identifier for this event state. With the event key, the replay-protection key.'"
    )
    op.execute(
        "COMMENT ON COLUMN bronze.raw_calendar_events.external_participant_id IS "
        "'The single external attendee''s canonical email; NULL when there is not exactly one.'"
    )
    op.execute(
        "COMMENT ON COLUMN bronze.raw_calendar_events.raw_payload IS "
        "'The event JSON as received. Evidence of record; parsed_payload is only a query aid.'"
    )


def downgrade() -> None:
    # DROP TABLE is not a row operation, so the append-only triggers do not block it.
    op.execute("DROP TABLE bronze.raw_calendar_events")
