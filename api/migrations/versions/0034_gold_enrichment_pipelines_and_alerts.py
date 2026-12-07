"""Record gold and enrichment runs, and create app.pipeline_alerts (FR-15, FR-13, FR-18).

Revision ID: 0034
Revises: 0033
Create Date: 2026-12-08

Two new Airflow DAGs record their runs like the others: `gold_publish` (transform_silver_to_gold, SNX-40) and
`conversation_enrich` (enrich_conversations, SNX-38). A gold publication, like a silver one, has a snapshot time:
gold is evaluated at the published silver's snapshot, so its data_as_of says which silver it describes.

app.pipeline_alerts deduplicates the failure email (SNX-42, pipeline-alerts-v1.md): one row per DAG run, inserted and
committed before the send, so a second failing task in the same run or a repeated callback sends nothing more.
"""

from alembic import op

revision = "0034"
down_revision = "0033"
branch_labels = None
depends_on = None

# The view of migrations 0020/0030 with the pipeline list as a parameter; only that list differs between versions.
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
    "'Latest run and last success per pipeline; silver_publish and gold_publish last_succeeded_data_as_of are "
    "their published_at.'"
)
NEW_PIPELINES = "('gmail_ingest'), ('calendar_ingest'), ('silver_publish'), ('conversation_enrich'), ('gold_publish')"
OLD_PIPELINES = "('gmail_ingest'), ('calendar_ingest'), ('silver_publish')"
# Publications (a schema swapped in) have a snapshot time; ingest and enrichment runs do not.
PUBLICATIONS = "('silver_publish', 'gold_publish')"


def upgrade() -> None:
    op.execute(
        f"""
        ALTER TABLE app.pipeline_runs
            DROP CONSTRAINT pipeline_runs_pipeline_check,
            ADD CONSTRAINT pipeline_runs_pipeline_check CHECK (
                pipeline IN ('gmail_ingest', 'calendar_ingest', 'silver_publish', 'conversation_enrich', 'gold_publish')
            ),
            DROP CONSTRAINT pipeline_runs_data_as_of_check,
            ADD CONSTRAINT pipeline_runs_data_as_of_check CHECK (
                CASE WHEN pipeline IN {PUBLICATIONS} AND status = 'succeeded' THEN data_as_of IS NOT NULL
                     WHEN pipeline NOT IN {PUBLICATIONS} THEN data_as_of IS NULL
                     ELSE true END
            )
        """
    )
    op.execute("DROP VIEW app.pipeline_status")
    op.execute(STATUS_VIEW.format(pipelines=NEW_PIPELINES))
    op.execute(VIEW_COMMENT)

    # One alert per Airflow DAG run. Written by Airflow callbacks only; status moves sending -> sent | failed, or is
    # 'disabled' when no SMTP host is configured. error_summary is redacted like pipeline_runs.error_summary.
    op.execute(
        """
        CREATE TABLE app.pipeline_alerts (
            alert_id       uuid        NOT NULL DEFAULT gen_random_uuid(),
            pipeline       text        NOT NULL,
            dag_id         text        NOT NULL,
            airflow_run_id text        NOT NULL,
            task_id        text        NOT NULL,
            try_number     integer     NOT NULL,
            status         text        NOT NULL,
            error_summary  text        NULL,
            created_at     timestamptz NOT NULL DEFAULT now(),
            sent_at        timestamptz NULL,
            CONSTRAINT pipeline_alerts_pkey PRIMARY KEY (alert_id),
            CONSTRAINT pipeline_alerts_run_key UNIQUE (dag_id, airflow_run_id),
            CONSTRAINT pipeline_alerts_status_check CHECK (status IN ('sending', 'sent', 'failed', 'disabled')),
            CONSTRAINT pipeline_alerts_sent_check CHECK ((status = 'sent') = (sent_at IS NOT NULL))
        )
        """
    )
    op.execute(
        "COMMENT ON TABLE app.pipeline_alerts IS "
        "'One failure alert per Airflow DAG run (SNX-42); deduplicates the email and records whether it was sent.'"
    )


def downgrade() -> None:
    # Before 0034 these runs cannot be recorded; refuse rather than delete run history (see 0030).
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT 1 FROM app.pipeline_runs
                       WHERE pipeline IN ('conversation_enrich', 'gold_publish')) THEN
                RAISE EXCEPTION USING
                    MESSAGE = 'app.pipeline_runs has gold or enrichment runs; downgrading below 0034 would lose them',
                    HINT = 'Archive or remove those run records in a reviewed maintenance step first.';
            END IF;
        END
        $$
        """
    )
    op.execute("DROP TABLE app.pipeline_alerts")
    op.execute("DROP VIEW app.pipeline_status")
    op.execute(STATUS_VIEW.format(pipelines=OLD_PIPELINES))
    op.execute(
        "COMMENT ON VIEW app.pipeline_status IS "
        "'Latest run and last success per pipeline; silver_publish last_succeeded_data_as_of is published_at.'"
    )
    op.execute(
        """
        ALTER TABLE app.pipeline_runs
            DROP CONSTRAINT pipeline_runs_data_as_of_check,
            ADD CONSTRAINT pipeline_runs_data_as_of_check CHECK (
                CASE WHEN pipeline = 'silver_publish' AND status = 'succeeded' THEN data_as_of IS NOT NULL
                     WHEN pipeline <> 'silver_publish' THEN data_as_of IS NULL
                     ELSE true END
            ),
            DROP CONSTRAINT pipeline_runs_pipeline_check,
            ADD CONSTRAINT pipeline_runs_pipeline_check
                CHECK (pipeline IN ('gmail_ingest', 'calendar_ingest', 'silver_publish'))
        """
    )
