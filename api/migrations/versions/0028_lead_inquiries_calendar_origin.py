"""Let app.lead_inquiries start from a calendar booking (SNX-71, FR-22).

Revision ID: 0028
Revises: 0027
Create Date: 2026-12-01

SolTech's highest-intent leads book a demo (web app -> Calendly -> Google Calendar) without emailing first. The first
stored version of an event whose external attendee matches no known clinic opens a "Clinic name unknown" inquiry, as
a first inbound email does (docs/contracts/google-calendar-v1.md, Inquiries). So an inquiry's origin is now exactly one
of: a bronze message, or a bronze calendar event version.

Unchanged on purpose:

- source_channel stays 'gmail'. A booking resolves through the Gmail identity key of the same Google account, so an
  email and a booking from one person share one open inquiry (lead_inquiries_open_source_identity_key, migration
  0007). The booking's own channel is kept by the origin row it points to, for lineage.
- An inquiry with an incomplete identity (no single external attendee) is still keyed by its origin alone, so the
  new origin column is unique, as origin_raw_message_id is.
"""

from alembic import op

revision = "0028"
down_revision = "0027"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.lead_inquiries
            ADD COLUMN origin_raw_calendar_event_id uuid NULL,
            ALTER COLUMN origin_raw_message_id DROP NOT NULL,
            ADD CONSTRAINT lead_inquiries_origin_raw_calendar_event_id_key UNIQUE (origin_raw_calendar_event_id),
            ADD CONSTRAINT lead_inquiries_origin_raw_calendar_event_id_fkey
                FOREIGN KEY (origin_raw_calendar_event_id) REFERENCES bronze.raw_calendar_events (raw_calendar_event_id),
            -- Exactly one origin: the evidence that opened the inquiry is never missing and never ambiguous.
            ADD CONSTRAINT lead_inquiries_one_origin_check CHECK (
                num_nonnulls(origin_raw_message_id, origin_raw_calendar_event_id) = 1
            )
        """
    )
    op.execute(
        "COMMENT ON COLUMN app.lead_inquiries.origin_raw_calendar_event_id IS "
        "'The calendar event version that opened the inquiry (a demo booked by an unknown person). "
        "Exactly one of this and origin_raw_message_id is set.'"
    )


def downgrade() -> None:
    # Before 0028 every inquiry needed an origin message. Calendar-origin inquiries cannot be expressed in that schema,
    # and deleting them would silently lose leads, so the downgrade refuses instead. String concatenation, not RAISE
    # placeholders: offline `alembic downgrade --sql` doubles every percent sign (see migration 0003).
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.lead_inquiries WHERE origin_raw_calendar_event_id IS NOT NULL) THEN
                RAISE EXCEPTION USING
                    MESSAGE = 'app.lead_inquiries has inquiries opened by calendar bookings; '
                              || 'downgrading below 0028 would lose them',
                    HINT = 'Resolve or migrate those inquiries in a reviewed maintenance step first.';
            END IF;
        END
        $$
        """
    )
    op.execute(
        """
        ALTER TABLE app.lead_inquiries
            DROP CONSTRAINT lead_inquiries_one_origin_check,
            DROP CONSTRAINT lead_inquiries_origin_raw_calendar_event_id_fkey,
            DROP CONSTRAINT lead_inquiries_origin_raw_calendar_event_id_key,
            DROP COLUMN origin_raw_calendar_event_id,
            ALTER COLUMN origin_raw_message_id SET NOT NULL
        """
    )
