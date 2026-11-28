"""Create app.ingestion_scans: one row per scan the Google Workspace master runs (SNX-70).

Revision ID: 0024
Revises: 0023
Create Date: 2026-11-28
"""

from alembic import op

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade() -> None:
    # One row per scan the Google Workspace master runs for Airflow: Airflow starts a scan over HTTP, gets its
    # scan_id, and polls this row's status until it is succeeded or failed. The master writes it; the table is
    # owned here, like every app table (docs/database.md).
    #
    # Rules enforced by the database itself, not only by the master's code:
    # - At most one queued or running scan per (source, account): the partial unique index below. Two requests
    #   racing past the master's own check still cannot both start a scan, because the second INSERT fails.
    # - A scan has finished_at exactly when it succeeded or failed, and an error_code exactly when it failed.
    # - Running and succeeded scans have a started_at (a scan can fail before starting, e.g. interrupted).
    # - source_account_id is lowercase, the same canonical form the connectors store in bronze.
    # error_code is a fixed vocabulary because Airflow maps it to "retry later" or "a person must act";
    # error_summary is a redacted one-liner (an exception class and safe text), never message content,
    # addresses or tokens. counts holds per-scan numbers only.
    op.execute(
        """
        CREATE TABLE app.ingestion_scans (
            scan_id           uuid        NOT NULL DEFAULT gen_random_uuid(),
            source            text        NOT NULL,
            source_account_id text        NOT NULL,
            status            text        NOT NULL DEFAULT 'queued',
            requested_by      text        NOT NULL,
            mode              text,
            counts            jsonb       NOT NULL DEFAULT '{}'::jsonb,
            error_code        text,
            error_summary     text,
            created_at        timestamptz NOT NULL DEFAULT now(),
            started_at        timestamptz,
            finished_at       timestamptz,
            updated_at        timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT ingestion_scans_pkey PRIMARY KEY (scan_id),
            CONSTRAINT ingestion_scans_source_check CHECK (source IN ('gmail', 'google_calendar')),
            CONSTRAINT ingestion_scans_account_check CHECK (
                source_account_id <> '' AND source_account_id = lower(source_account_id)
            ),
            CONSTRAINT ingestion_scans_status_check CHECK (status IN ('queued', 'running', 'succeeded', 'failed')),
            CONSTRAINT ingestion_scans_requested_by_check CHECK (length(requested_by) BETWEEN 1 AND 200),
            CONSTRAINT ingestion_scans_mode_check CHECK (mode IN ('full', 'incremental', 'full_resync')),
            CONSTRAINT ingestion_scans_counts_check CHECK (jsonb_typeof(counts) = 'object'),
            CONSTRAINT ingestion_scans_error_code_check CHECK (
                error_code IN (
                    'auth_required', 'permission_denied', 'quota_exhausted', 'retries_exhausted',
                    'account_mismatch', 'interrupted', 'internal_error'
                )
            ),
            CONSTRAINT ingestion_scans_finished_check CHECK (
                (status IN ('succeeded', 'failed')) = (finished_at IS NOT NULL)
            ),
            CONSTRAINT ingestion_scans_failed_has_error_check CHECK (
                (status = 'failed') = (error_code IS NOT NULL)
            ),
            CONSTRAINT ingestion_scans_started_check CHECK (
                status NOT IN ('running', 'succeeded') OR started_at IS NOT NULL
            )
        )
        """
    )
    op.execute(
        """
        CREATE UNIQUE INDEX ingestion_scans_one_active_per_account
            ON app.ingestion_scans (source, source_account_id)
            WHERE status IN ('queued', 'running')
        """
    )
    # Listing recent scans per source (GET /api/scans), newest first.
    op.execute("CREATE INDEX ingestion_scans_recent_idx ON app.ingestion_scans (source, created_at DESC)")
    op.execute(
        """
        CREATE TRIGGER ingestion_scans_touch_updated_at
            BEFORE UPDATE ON app.ingestion_scans
            FOR EACH ROW EXECUTE FUNCTION app.touch_updated_at()
        """
    )
    op.execute(
        "COMMENT ON TABLE app.ingestion_scans IS "
        "'One row per Google Workspace master scan. At most one queued or running scan per source and account.'"
    )


def downgrade() -> None:
    # Drops the scan history with the table; only for rolling back a throwaway or development database.
    op.execute("DROP TABLE app.ingestion_scans")
