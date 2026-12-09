"""Let a status event record an inquiry being reopened (SNX-83).

Revision ID: 0036
Revises: 0035
Create Date: 2026-12-09

Staff can reopen an inquiry they closed as lost (POST /inquiries/{id}/reopen, docs/superpowers/specs/
2026-12-09-closed-lead-archive-design.md). The reopen is a funnel transition, `closed` to an open status, and gold
reads the latest status event to decide whether a lead's close still holds (gold-analytics-v1.md, "Closing"), so it is
written as a status event with its own origin, `inquiry_reopen`, next to `inquiry_close`. Only the origin CHECK changes.
"""

from alembic import op

revision = "0036"
down_revision = "0035"
branch_labels = None
depends_on = None

ORIGINS_0033 = "'manual_create', 'inquiry_confirmation', 'row_edit', 'import_baseline', 'inquiry_close'"


def origin_check(origins: str) -> str:
    return f"""
        ALTER TABLE app.clinic_status_events
            DROP CONSTRAINT clinic_status_events_origin_check,
            ADD CONSTRAINT clinic_status_events_origin_check CHECK (origin IN ({origins}))
    """


def upgrade() -> None:
    op.execute(origin_check(ORIGINS_0033 + ", 'inquiry_reopen'"))


def downgrade() -> None:
    # The table is append-only, so reopen events cannot be dropped to fit the old CHECK. Refuse instead of losing them
    # (concatenation, not RAISE placeholders: see 0003).
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.clinic_status_events WHERE origin = 'inquiry_reopen') THEN
                RAISE EXCEPTION USING
                    MESSAGE = 'inquiry reopen events exist; downgrading below 0036 would lose them',
                    HINT = 'Archive or remove those records in a reviewed maintenance step first.';
            END IF;
        END
        $$
        """
    )
    op.execute(origin_check(ORIGINS_0033))
