"""Let app.ingestion_checkpoints hold Google Calendar sync tokens, one per calendar (SNX-71, FR-22).

Revision ID: 0029
Revises: 0028
Create Date: 2026-12-01

Gmail has one cursor per mailbox (a historyId). Calendar has one per calendar (Google's nextSyncToken is issued for
one calendar's events.list), and an account can sync more than one calendar. So the key gains `source_scope`:
the calendar ID for google_calendar, and '' for gmail, whose cursor covers the whole mailbox.

A separate column rather than packing "<account>/<calendar>" into source_account_id, so that column keeps meaning
"the connected account address" everywhere it appears, and forcing a full resync of one calendar stays a plain
DELETE by (channel, account, calendar).
"""

from alembic import op

revision = "0029"
down_revision = "0028"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.ingestion_checkpoints
            ADD COLUMN source_scope text NOT NULL DEFAULT '',
            DROP CONSTRAINT ingestion_checkpoints_pkey,
            ADD CONSTRAINT ingestion_checkpoints_pkey PRIMARY KEY (source_channel, source_account_id, source_scope),
            DROP CONSTRAINT ingestion_checkpoints_source_channel_check,
            ADD CONSTRAINT ingestion_checkpoints_source_channel_check
                CHECK (source_channel IN ('gmail', 'google_calendar')),
            -- Gmail: one mailbox-wide cursor, so no scope. Calendar: always the calendar it belongs to, because a
            -- sync token from one calendar is meaningless for another. Written as two implications so this check
            -- only judges scopes, and an unknown channel is reported by the channel check alone.
            ADD CONSTRAINT ingestion_checkpoints_scope_check CHECK (
                (source_channel <> 'gmail' OR source_scope = '')
                AND (source_channel <> 'google_calendar' OR btrim(source_scope) <> '')
            )
        """
    )
    op.execute(
        "COMMENT ON COLUMN app.ingestion_checkpoints.source_scope IS "
        "'What the cursor covers within the account: the calendar ID for google_calendar, empty for gmail.'"
    )


def downgrade() -> None:
    # Calendar cursors cannot be expressed before 0029. Dropping them loses no data: the next calendar scan simply
    # runs a full sync again, and bronze ignores the versions it already holds.
    op.execute("DELETE FROM app.ingestion_checkpoints WHERE source_channel = 'google_calendar'")
    op.execute(
        """
        ALTER TABLE app.ingestion_checkpoints
            DROP CONSTRAINT ingestion_checkpoints_scope_check,
            DROP CONSTRAINT ingestion_checkpoints_source_channel_check,
            ADD CONSTRAINT ingestion_checkpoints_source_channel_check CHECK (source_channel IN ('gmail')),
            DROP CONSTRAINT ingestion_checkpoints_pkey,
            ADD CONSTRAINT ingestion_checkpoints_pkey PRIMARY KEY (source_channel, source_account_id),
            DROP COLUMN source_scope
        """
    )
