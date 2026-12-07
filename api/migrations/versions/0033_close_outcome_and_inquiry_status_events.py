"""Record a won/lost close outcome and let status events cover inquiries (FR-15, SNX-40).

Revision ID: 0033
Revises: 0032
Create Date: 2026-12-08

Product Owner decision (December 8, 2026, gold-analytics-v1.md): a funnel that ends in "closed" cannot tell a sale
from a dead lead, so closing now records an outcome, `won` or `lost`, and a lost lead records why. Only a confirmed
clinic can be won (an unnamed inquiry cannot sign); an inquiry can be closed as lost without naming its clinic.

Gold times every funnel stage from app.clinic_status_events. Until now only clinics wrote them, so an inquiry's status
history (and its loss) was invisible to the funnel. The table keeps its name and now holds exactly one of clinic_id
and inquiry_id. It stays append-only: these are DDL changes, which the row trigger does not see.

Rows closed before this revision keep a null outcome (gold reports them as legacy closes). That is why the "a close
event has an outcome" rule is NOT VALID: it binds every new row without rewriting history.
"""

from alembic import op

revision = "0033"
down_revision = "0032"
branch_labels = None
depends_on = None

LOST_REASONS = "('no_response', 'not_interested', 'price', 'chose_competitor', 'duplicate', 'other')"
# The audited field names of migration 0011's domain; this revision adds the two outcome fields.
FIELD_NAMES = (
    "'clinic_name', 'contact_person', 'person_spoken_to', 'calling_notes', 'contact_number', "
    "'email', 'region', 'province', 'municipality', 'address', 'status_code', "
    "'next_action_date', 'next_step', 'point_person', 'discovery_source'"
)


def field_name_domain(names: str) -> str:
    return f"""
        ALTER DOMAIN app.lead_field_name DROP CONSTRAINT lead_field_name_check;
        ALTER DOMAIN app.lead_field_name ADD CONSTRAINT lead_field_name_check CHECK (VALUE IN ({names}))
    """


def upgrade() -> None:
    # Closing audits its outcome and reason like any other edited field (app.clinic_field_events).
    op.execute(field_name_domain(FIELD_NAMES + ", 'close_outcome', 'lost_reason'"))
    # Operational state: the current outcome of a closed clinic or inquiry. A stored outcome needs the closed status,
    # and a reason exists exactly when the outcome is lost. Null outcome on a closed row = closed before outcomes.
    for table in ("clinics", "lead_inquiries"):
        op.execute(
            f"""
            ALTER TABLE app.{table}
                ADD COLUMN close_outcome text NULL,
                ADD COLUMN lost_reason   text NULL,
                ADD CONSTRAINT {table}_close_outcome_check CHECK (close_outcome IN ('won', 'lost')),
                ADD CONSTRAINT {table}_lost_reason_check CHECK (lost_reason IN {LOST_REASONS}),
                ADD CONSTRAINT {table}_close_outcome_status_check CHECK (
                    close_outcome IS NULL OR status_code = 'closed'
                ),
                ADD CONSTRAINT {table}_lost_reason_outcome_check CHECK (
                    (lost_reason IS NOT NULL) = (close_outcome IS NOT DISTINCT FROM 'lost')
                )
            """
        )
    # An inquiry is never won: it must be confirmed as a clinic first.
    op.execute(
        """
        ALTER TABLE app.lead_inquiries
            ADD CONSTRAINT lead_inquiries_not_won_check CHECK (close_outcome IS DISTINCT FROM 'won')
        """
    )

    op.execute(
        f"""
        ALTER TABLE app.clinic_status_events
            ALTER COLUMN clinic_id DROP NOT NULL,
            ADD COLUMN inquiry_id  uuid NULL,
            ADD COLUMN outcome     text NULL,
            ADD COLUMN lost_reason text NULL,
            ADD CONSTRAINT clinic_status_events_inquiry_id_fkey
                FOREIGN KEY (inquiry_id) REFERENCES app.lead_inquiries (inquiry_id),
            -- Exactly one record type per event.
            ADD CONSTRAINT clinic_status_events_subject_check CHECK (num_nonnulls(clinic_id, inquiry_id) = 1),
            ADD CONSTRAINT clinic_status_events_outcome_check CHECK (outcome IN ('won', 'lost')),
            ADD CONSTRAINT clinic_status_events_lost_reason_check CHECK (lost_reason IN {LOST_REASONS}),
            ADD CONSTRAINT clinic_status_events_outcome_status_check CHECK (
                outcome IS NULL OR new_status_code = 'closed'
            ),
            ADD CONSTRAINT clinic_status_events_lost_reason_outcome_check CHECK (
                (lost_reason IS NOT NULL) = (outcome IS NOT DISTINCT FROM 'lost')
            ),
            ADD CONSTRAINT clinic_status_events_won_clinic_check CHECK (
                outcome IS DISTINCT FROM 'won' OR clinic_id IS NOT NULL
            ),
            -- "other" is only useful with words: the reason column must say what it was.
            ADD CONSTRAINT clinic_status_events_other_reason_check CHECK (
                lost_reason IS DISTINCT FROM 'other' OR nullif(btrim(reason), '') IS NOT NULL
            )
        """
    )
    # inquiry_close: an inquiry closed as lost without a clinic name (POST /inquiries/{id}/close).
    op.execute(
        """
        ALTER TABLE app.clinic_status_events
            DROP CONSTRAINT clinic_status_events_origin_check,
            ADD CONSTRAINT clinic_status_events_origin_check CHECK (
                origin IN ('manual_create', 'inquiry_confirmation', 'row_edit', 'import_baseline', 'inquiry_close')
            )
        """
    )
    # New staff close events must carry an outcome; legacy rows are exempt (see module docstring).
    op.execute(
        """
        ALTER TABLE app.clinic_status_events
            ADD CONSTRAINT clinic_status_events_close_outcome_check CHECK (
                origin = 'import_baseline' OR new_status_code IS DISTINCT FROM 'closed' OR outcome IS NOT NULL
            ) NOT VALID
        """
    )
    op.execute(
        "CREATE INDEX clinic_status_events_inquiry_idx ON app.clinic_status_events (inquiry_id, recorded_at) "
        "WHERE inquiry_id IS NOT NULL"
    )


def downgrade() -> None:
    # Inquiry events and outcomes cannot be represented below 0033. Dropping them would erase the funnel history the
    # dashboard reports, so the downgrade refuses instead (concatenation, not RAISE placeholders: see 0003).
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.clinic_status_events WHERE inquiry_id IS NOT NULL OR outcome IS NOT NULL)
               OR EXISTS (SELECT 1 FROM app.clinics WHERE close_outcome IS NOT NULL)
               OR EXISTS (SELECT 1 FROM app.lead_inquiries WHERE close_outcome IS NOT NULL)
               OR EXISTS (SELECT 1 FROM app.clinic_field_events
                          WHERE field_name IN ('close_outcome', 'lost_reason')) THEN
                RAISE EXCEPTION USING
                    MESSAGE = 'close outcomes or inquiry status events exist; downgrading below 0033 would lose them',
                    HINT = 'Archive or remove those records in a reviewed maintenance step first.';
            END IF;
        END
        $$
        """
    )
    op.execute("DROP INDEX app.clinic_status_events_inquiry_idx")
    op.execute(field_name_domain(FIELD_NAMES))
    op.execute(
        """
        ALTER TABLE app.clinic_status_events
            DROP CONSTRAINT clinic_status_events_close_outcome_check,
            DROP CONSTRAINT clinic_status_events_origin_check,
            ADD CONSTRAINT clinic_status_events_origin_check CHECK (
                origin IN ('manual_create', 'inquiry_confirmation', 'row_edit', 'import_baseline')
            ),
            DROP CONSTRAINT clinic_status_events_other_reason_check,
            DROP CONSTRAINT clinic_status_events_won_clinic_check,
            DROP CONSTRAINT clinic_status_events_lost_reason_outcome_check,
            DROP CONSTRAINT clinic_status_events_outcome_status_check,
            DROP CONSTRAINT clinic_status_events_lost_reason_check,
            DROP CONSTRAINT clinic_status_events_outcome_check,
            DROP CONSTRAINT clinic_status_events_subject_check,
            DROP CONSTRAINT clinic_status_events_inquiry_id_fkey,
            DROP COLUMN lost_reason,
            DROP COLUMN outcome,
            DROP COLUMN inquiry_id,
            ALTER COLUMN clinic_id SET NOT NULL
        """
    )
    op.execute("ALTER TABLE app.lead_inquiries DROP CONSTRAINT lead_inquiries_not_won_check")
    for table in ("clinics", "lead_inquiries"):
        op.execute(
            f"""
            ALTER TABLE app.{table}
                DROP CONSTRAINT {table}_lost_reason_outcome_check,
                DROP CONSTRAINT {table}_close_outcome_status_check,
                DROP CONSTRAINT {table}_lost_reason_check,
                DROP CONSTRAINT {table}_close_outcome_check,
                DROP COLUMN lost_reason,
                DROP COLUMN close_outcome
            """
        )
