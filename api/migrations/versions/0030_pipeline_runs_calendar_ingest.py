"""Record calendar ingestion runs in app.pipeline_runs and app.pipeline_status (SNX-72).

Revision ID: 0030
Revises: 0029
Create Date: 2026-12-02

Calendar ingestion is its own Airflow DAG (ingest_calendar, architecture decision 3), so it is its own pipeline:
'calendar_ingest' beside 'gmail_ingest' and 'silver_publish'. The status view lists every pipeline even before its
first run, so the dashboard's pipeline warning covers a failing calendar ingest with no change of its own.
"""

from alembic import op

revision = "0030"
down_revision = "0029"
branch_labels = None
depends_on = None

# The view of migration 0020 with the pipeline list as a parameter; only that list differs between versions.
STATUS_VIEW = """
    CREATE VIEW app.pipeline_status AS
    SELECT
        p.pipeline,
        latest.status        AS last_run_status,
        latest.started_at    AS last_run_started_at,
        latest.finished_at   AS last_run_finished_at,
        latest.error_summary AS last_run_error_summary,
        ok.finished_at       AS last_succeeded_at,
        ok.data_as_of        AS last_succeeded_data_as_of,
        ok.counts            AS last_succeeded_counts
    FROM (VALUES {pipelines}) AS p (pipeline)
    LEFT JOIN LATERAL (
        SELECT r.status, r.started_at, r.finished_at, r.error_summary
        FROM app.pipeline_runs AS r
        WHERE r.pipeline = p.pipeline
        ORDER BY r.started_at DESC
        LIMIT 1
    ) AS latest ON true
    LEFT JOIN LATERAL (
        SELECT r.finished_at, r.data_as_of, r.counts
        FROM app.pipeline_runs AS r
        WHERE r.pipeline = p.pipeline AND r.status = 'succeeded'
        ORDER BY r.finished_at DESC
        LIMIT 1
    ) AS ok ON true
"""
VIEW_COMMENT = (
    "COMMENT ON VIEW app.pipeline_status IS "
    "'Latest run and last success per pipeline; silver_publish last_succeeded_data_as_of is published_at.'"
)


def upgrade() -> None:
    op.execute(
        """
        ALTER TABLE app.pipeline_runs
            DROP CONSTRAINT pipeline_runs_pipeline_check,
            ADD CONSTRAINT pipeline_runs_pipeline_check
                CHECK (pipeline IN ('gmail_ingest', 'calendar_ingest', 'silver_publish'))
        """
    )
    op.execute("DROP VIEW app.pipeline_status")
    op.execute(STATUS_VIEW.format(pipelines="('gmail_ingest'), ('calendar_ingest'), ('silver_publish')"))
    op.execute(VIEW_COMMENT)


def downgrade() -> None:
    # Before 0030 a calendar run cannot be recorded. Deleting those rows would erase the history the dashboard and
    # operators rely on, so the downgrade refuses instead (concatenation, not RAISE placeholders: see 0003).
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.pipeline_runs WHERE pipeline = 'calendar_ingest') THEN
                RAISE EXCEPTION USING
                    MESSAGE = 'app.pipeline_runs has calendar_ingest runs; downgrading below 0030 would lose them',
                    HINT = 'Archive or remove those run records in a reviewed maintenance step first.';
            END IF;
        END
        $$
        """
    )
    op.execute("DROP VIEW app.pipeline_status")
    op.execute(STATUS_VIEW.format(pipelines="('gmail_ingest'), ('silver_publish')"))
    op.execute(VIEW_COMMENT)
    op.execute(
        """
        ALTER TABLE app.pipeline_runs
            DROP CONSTRAINT pipeline_runs_pipeline_check,
            ADD CONSTRAINT pipeline_runs_pipeline_check CHECK (pipeline IN ('gmail_ingest', 'silver_publish'))
        """
    )
