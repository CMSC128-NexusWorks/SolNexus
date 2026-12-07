"""Create app.calendar_event_resolutions and app.calendar_event_resolution_events (SNX-71, FR-22).

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-01

Which clinic a booking belongs to, decided per calendar *event*, not per version (docs/contracts/google-calendar-v1.md,
Identity and resolution). The outcomes and review reasons are the message ones (migration 0009), and the identity key
is the Gmail key of the same Google account, so one staff confirmation covers a person's emails and bookings.

Differences from message resolutions, and why:

- **Key.** An event has many bronze rows (versions), so the resolution is keyed by the event's identity
  (account, calendar, event ID) and records the version it was based on: `basis_raw_calendar_event_id`. That basis
  changes only when a later version changes the external attendee, the one case the contract says to resolve again.
- **Integrity.** A composite foreign key proves the basis version belongs to *this* event. It needs a unique
  constraint over (version ID + event key) on bronze, added here; the version ID alone is already unique, so the
  constraint costs an index but changes no rule for bronze rows.
- **Audit.** Each change records the old and new basis too, so "resolved again under a new attendee" is visible
  even when the status and clinic stay the same.
"""

from alembic import op

revision = "0027"
down_revision = "0026"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # Target of the composite foreign keys below. DDL, not a row change, so the append-only triggers do not apply.
    op.execute(
        """
        ALTER TABLE bronze.raw_calendar_events
            ADD CONSTRAINT raw_calendar_events_event_version_key
            UNIQUE (raw_calendar_event_id, source_account_id, source_calendar_id, source_event_id)
        """
    )
    op.execute(
        """
        CREATE TABLE app.calendar_event_resolutions (
            source_account_id           text        NOT NULL,
            source_calendar_id          text        NOT NULL,
            source_event_id             text        NOT NULL,
            basis_raw_calendar_event_id uuid        NOT NULL,
            clinic_id                   uuid        NULL,
            resolution_status           text        NOT NULL,
            review_reason               text        NULL,
            resolved_by                 uuid        NULL,
            resolved_at                 timestamptz NULL,
            updated_at                  timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT calendar_event_resolutions_pkey
                PRIMARY KEY (source_account_id, source_calendar_id, source_event_id),
            -- The basis must be a stored version of this very event, not merely some calendar row.
            CONSTRAINT calendar_event_resolutions_basis_fkey
                FOREIGN KEY (basis_raw_calendar_event_id, source_account_id, source_calendar_id, source_event_id)
                REFERENCES bronze.raw_calendar_events
                    (raw_calendar_event_id, source_account_id, source_calendar_id, source_event_id),
            CONSTRAINT calendar_event_resolutions_clinic_id_fkey
                FOREIGN KEY (clinic_id) REFERENCES app.clinics (clinic_id),
            CONSTRAINT calendar_event_resolutions_resolved_by_fkey
                FOREIGN KEY (resolved_by) REFERENCES app.staff_users (user_id),
            CONSTRAINT calendar_event_resolutions_status_check CHECK (resolution_status IN ('linked', 'needs_review')),
            -- The identity contract's reasons, exactly as for messages.
            CONSTRAINT calendar_event_resolutions_review_reason_check CHECK (
                review_reason IN (
                    'no_match', 'multiple_candidates', 'unconfirmed_source_identity',
                    'incomplete_source_identity', 'multiple_confirmed_mappings', 'conflicting_evidence'
                )
            ),
            -- linked: a clinic and no reason. needs_review: no clinic and a reason.
            CONSTRAINT calendar_event_resolutions_outcome_check CHECK (
                (resolution_status = 'linked' AND clinic_id IS NOT NULL AND review_reason IS NULL)
                OR (resolution_status = 'needs_review' AND clinic_id IS NULL AND review_reason IS NOT NULL)
            ),
            -- resolved_by/resolved_at mark a staff decision; system decisions leave both NULL.
            CONSTRAINT calendar_event_resolutions_resolved_check CHECK ((resolved_by IS NULL) = (resolved_at IS NULL))
        )
        """
    )
    op.execute(
        """
        CREATE INDEX calendar_event_resolutions_clinic_id_idx ON app.calendar_event_resolutions (clinic_id)
            WHERE resolution_status = 'linked'
        """
    )
    op.execute(
        """
        CREATE INDEX calendar_event_resolutions_review_idx ON app.calendar_event_resolutions (review_reason)
            WHERE resolution_status = 'needs_review'
        """
    )
    op.execute(
        """
        CREATE TRIGGER calendar_event_resolutions_touch_updated_at
            BEFORE UPDATE ON app.calendar_event_resolutions
            FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at()
        """
    )
    op.execute(
        "COMMENT ON TABLE app.calendar_event_resolutions IS "
        "'Current linked/needs_review decision per calendar event (not per version). "
        "Every change also writes calendar_event_resolution_events.'"
    )

    # Append-only history, written in the same transaction as the change it records (as for messages): the first
    # resolution has NULL old values; a retried batch that changes nothing inserts nothing.
    op.execute(
        """
        CREATE TABLE app.calendar_event_resolution_events (
            event_id                        uuid        NOT NULL DEFAULT gen_random_uuid(),
            source_account_id               text        NOT NULL,
            source_calendar_id              text        NOT NULL,
            source_event_id                 text        NOT NULL,
            old_basis_raw_calendar_event_id uuid        NULL,
            new_basis_raw_calendar_event_id uuid        NOT NULL,
            mapping_id                      uuid        NULL,
            old_clinic_id                   uuid        NULL,
            new_clinic_id                   uuid        NULL,
            old_status                      text        NULL,
            new_status                      text        NOT NULL,
            reason                          text        NOT NULL,
            changed_by                      uuid        NULL,
            job_run_id                      text        NULL,
            changed_at                      timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT calendar_event_resolution_events_pkey PRIMARY KEY (event_id),
            CONSTRAINT calendar_event_resolution_events_resolution_fkey
                FOREIGN KEY (source_account_id, source_calendar_id, source_event_id)
                REFERENCES app.calendar_event_resolutions (source_account_id, source_calendar_id, source_event_id),
            CONSTRAINT calendar_event_resolution_events_old_basis_fkey
                FOREIGN KEY (old_basis_raw_calendar_event_id, source_account_id, source_calendar_id, source_event_id)
                REFERENCES bronze.raw_calendar_events
                    (raw_calendar_event_id, source_account_id, source_calendar_id, source_event_id),
            CONSTRAINT calendar_event_resolution_events_new_basis_fkey
                FOREIGN KEY (new_basis_raw_calendar_event_id, source_account_id, source_calendar_id, source_event_id)
                REFERENCES bronze.raw_calendar_events
                    (raw_calendar_event_id, source_account_id, source_calendar_id, source_event_id),
            -- The confirmation, correction or revocation that triggered a re-evaluation, if any.
            CONSTRAINT calendar_event_resolution_events_mapping_id_fkey
                FOREIGN KEY (mapping_id) REFERENCES app.clinic_source_identities (mapping_id),
            CONSTRAINT calendar_event_resolution_events_old_clinic_id_fkey
                FOREIGN KEY (old_clinic_id) REFERENCES app.clinics (clinic_id),
            CONSTRAINT calendar_event_resolution_events_new_clinic_id_fkey
                FOREIGN KEY (new_clinic_id) REFERENCES app.clinics (clinic_id),
            CONSTRAINT calendar_event_resolution_events_changed_by_fkey
                FOREIGN KEY (changed_by) REFERENCES app.staff_users (user_id),
            CONSTRAINT calendar_event_resolution_events_status_check CHECK (
                old_status IN ('linked', 'needs_review') AND new_status IN ('linked', 'needs_review')
            ),
            CONSTRAINT calendar_event_resolution_events_reason_check CHECK (btrim(reason) <> ''),
            -- Exactly one actor: a staff user or a system job run.
            CONSTRAINT calendar_event_resolution_events_actor_check CHECK (num_nonnulls(changed_by, job_run_id) = 1),
            -- Unchanged resolutions get no event, so retries cannot add duplicates. A new basis counts as a change:
            -- re-resolving under a new attendee is worth recording even when the outcome is the same.
            CONSTRAINT calendar_event_resolution_events_changed_check CHECK (
                (old_status, old_clinic_id, old_basis_raw_calendar_event_id)
                IS DISTINCT FROM (new_status, new_clinic_id, new_basis_raw_calendar_event_id)
            )
        )
        """
    )
    op.execute(
        """
        CREATE INDEX calendar_event_resolution_events_event_idx ON app.calendar_event_resolution_events
            (source_account_id, source_calendar_id, source_event_id, changed_at)
        """
    )
    op.execute(
        """
        CREATE TRIGGER calendar_event_resolution_events_append_only
            BEFORE UPDATE OR DELETE ON app.calendar_event_resolution_events
            FOR EACH ROW EXECUTE FUNCTION app.reject_mutation()
        """
    )
    op.execute(
        """
        CREATE TRIGGER calendar_event_resolution_events_no_truncate
            BEFORE TRUNCATE ON app.calendar_event_resolution_events
            FOR EACH STATEMENT EXECUTE FUNCTION app.reject_mutation()
        """
    )


def downgrade() -> None:
    op.execute("DROP TABLE app.calendar_event_resolution_events")
    op.execute("DROP TABLE app.calendar_event_resolutions")
    op.execute("ALTER TABLE bronze.raw_calendar_events DROP CONSTRAINT raw_calendar_events_event_version_key")
