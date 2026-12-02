"""Booking evidence on audit events, and a calendar phase for identity replay jobs (SNX-74).

Revision ID: 0032
Revises: 0031
Create Date: 2026-12-02

Two additions, both for confirming an inquiry opened by a demo booking (docs/contracts/google-calendar-v1.md,
"API and dashboard"):

- app.clinic_field_events.evidence_calendar_event_ids: the stored booking version(s) behind a name confirmation, as
  evidence_message_ids holds the question and reply behind an email one. A confirmation rests on ONE kind of
  evidence, so at most one of the two columns is set. Arrays cannot carry foreign keys; the API checks the IDs
  exist in bronze before writing them, as it already does for message IDs.
- app.identity_replay_jobs gains a calendar phase. After a staff confirmation the job first re-evaluates the
  identity's messages (as before), then its calendar events, in the same bounded, resumable batches. An event is
  keyed by (calendar ID, event ID) within the mapping's account, so the calendar cursor is that pair. Existing jobs
  start (or already finished) in the 'messages' phase, which is what they always did.
"""

from alembic import op

revision = "0032"
down_revision = "0031"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.clinic_field_events
            ADD COLUMN evidence_calendar_event_ids uuid[] NULL,
            ADD CONSTRAINT clinic_field_events_one_evidence_kind_check CHECK (
                evidence_message_ids IS NULL OR evidence_calendar_event_ids IS NULL
            )
        """
    )
    op.execute(
        "COMMENT ON COLUMN app.clinic_field_events.evidence_calendar_event_ids IS "
        "'Supporting bronze.raw_calendar_events versions, e.g. the demo booking whose form named the clinic (SNX-74). "
        "At most one of this and evidence_message_ids is set.'"
    )
    op.execute(
        """
        ALTER TABLE app.identity_replay_jobs
            ADD COLUMN phase text NOT NULL DEFAULT 'messages',
            ADD COLUMN after_calendar_id text NULL,
            ADD COLUMN after_event_id text NULL,
            ADD CONSTRAINT identity_replay_jobs_phase_check CHECK (phase IN ('messages', 'calendar')),
            -- The calendar cursor is one (calendar, event) position: both set, or neither.
            ADD CONSTRAINT identity_replay_jobs_calendar_cursor_check CHECK (
                (after_calendar_id IS NULL) = (after_event_id IS NULL)
            )
        """
    )
    op.execute(
        "COMMENT ON COLUMN app.identity_replay_jobs.phase IS "
        "'messages: re-evaluating the identity''s bronze messages (cursor after_id); calendar: then its calendar "
        "events (cursor after_calendar_id, after_event_id).'"
    )


def downgrade() -> None:
    # Before 0032 a confirmation could only cite messages. Dropping the column would silently erase the evidence
    # behind booking confirmations, which the audit trail must keep, so the downgrade refuses while any exists.
    # String concatenation, not RAISE placeholders: offline `alembic downgrade --sql` doubles percent signs.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.clinic_field_events WHERE evidence_calendar_event_ids IS NOT NULL) THEN
                RAISE EXCEPTION USING
                    MESSAGE = 'app.clinic_field_events holds booking evidence for name confirmations; '
                              || 'downgrading below 0032 would erase it',
                    HINT = 'Keep the column, or move that evidence in a reviewed maintenance step first.';
            END IF;
        END
        $$
        """
    )
    # A job in its calendar phase has finished its messages; without the phase it would end as it always did.
    op.execute(
        """
        ALTER TABLE app.identity_replay_jobs
            DROP CONSTRAINT identity_replay_jobs_calendar_cursor_check,
            DROP CONSTRAINT identity_replay_jobs_phase_check,
            DROP COLUMN after_event_id,
            DROP COLUMN after_calendar_id,
            DROP COLUMN phase
        """
    )
    op.execute(
        """
        ALTER TABLE app.clinic_field_events
            DROP CONSTRAINT clinic_field_events_one_evidence_kind_check,
            DROP COLUMN evidence_calendar_event_ids
        """
    )
