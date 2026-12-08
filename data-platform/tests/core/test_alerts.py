"""Pipeline failure alerts (FR-18, SNX-42; pipeline-alerts-v1.md).

A fake SMTP class records what would be sent, so no test talks to a mail server. The deduplication tests use the
Postgres-backed app.pipeline_alerts table, since the claim-before-send rule lives in its unique key.
"""

from __future__ import annotations

import os
import smtplib
import uuid
from types import SimpleNamespace

import psycopg2
import pytest

from solnexus_ingest.core import alerts, runs
from solnexus_ingest.core.alerts import AlertSettings, send_failure_alert

CONFIGURED = {
    "ALERT_SMTP_HOST": "mailpit",
    "ALERT_SMTP_PORT": "1025",
    "ALERT_SMTP_STARTTLS": "false",
    "ALERT_FROM": "solnexus-alerts@example.test",
    "ALERT_TO": "dev-one@example.test, dev-two@example.test",
    "ALERT_AIRFLOW_BASE_URL": "http://localhost:8080/",
}


class FakeSMTP:
    """Stands in for smtplib.SMTP; every instance appends to the class-level outbox."""

    outbox: list = []
    fail_with: BaseException | None = None

    def __init__(self, host, port, timeout):
        self.address = (host, port)

    def __enter__(self):
        if FakeSMTP.fail_with:
            raise FakeSMTP.fail_with
        return self

    def __exit__(self, *exc):
        return False

    def starttls(self, context):
        self.tls = True

    def login(self, username, password):
        self.login_name = username

    def send_message(self, message):
        FakeSMTP.outbox.append(message)


@pytest.fixture(autouse=True)
def clean_outbox():
    FakeSMTP.outbox = []
    FakeSMTP.fail_with = None


def context(run_id: str, task_id: str = "build_silver", error: BaseException | None = None) -> dict:
    return {
        "dag": SimpleNamespace(dag_id="transform_bronze_to_silver"),
        "run_id": run_id,
        "ti": SimpleNamespace(task_id=task_id, try_number=3),
        "exception": error or RuntimeError("dbt build failed on 1 node(s): test.solnexus.not_null"),
    }


def dag_context(run_id: str, reason: str = "timed_out") -> dict:
    """What Airflow 2.10 passes a DAG-level on_failure_callback: some task instance's context plus the reason. There is
    no exception, and the task instance is not necessarily the one that hung."""
    return {
        "dag": SimpleNamespace(dag_id="transform_bronze_to_silver"),
        "run_id": run_id,
        "ti": SimpleNamespace(task_id="publish_silver", try_number=0),
        "reason": reason,
    }


def connect_to(db):
    """A new connection to the test database per call, like warehouse_conn(). The db fixture has already checked the
    URL (and skipped without one); psycopg2's conn.dsn hides the password, so the URL is read again here."""
    url = os.environ["SOLNEXUS_TEST_DATABASE_URL"]
    return lambda: psycopg2.connect(url)


def alert_rows(db, run_id):
    with db.cursor() as cur:
        cur.execute(
            "SELECT status, error_summary, sent_at IS NOT NULL FROM app.pipeline_alerts WHERE airflow_run_id = %s",
            (run_id,),
        )
        rows = cur.fetchall()
    db.commit()
    return rows


@pytest.fixture
def run_id():
    return f"test_alert__{uuid.uuid4().hex}"


# --- settings ---


def test_no_host_means_alerts_are_off_not_misconfigured():
    settings = AlertSettings.from_environ({})

    assert not settings.enabled and settings.problems == ()


def test_every_settings_problem_is_reported_at_once_by_name():
    settings = AlertSettings.from_environ(
        {
            "ALERT_SMTP_HOST": "smtp.example.test",
            "ALERT_SMTP_PORT": "smtp",
            "ALERT_SMTP_STARTTLS": "maybe",
            "ALERT_SMTP_USERNAME": "alerts@example.test",
            "ALERT_SMTP_PASSWORD": "replace-me",
            "ALERT_TO": "not-an-address",
        }
    )

    assert len(settings.problems) == 5
    assert "replace-me" not in " ".join(settings.problems)


def test_the_password_never_appears_in_the_settings_repr():
    settings = AlertSettings.from_environ({**CONFIGURED, "ALERT_SMTP_USERNAME": "a@example.test", "ALERT_SMTP_PASSWORD": "s3cret-value"})

    assert "s3cret-value" not in repr(settings)


# --- the email ---


def test_the_email_names_the_failure_and_links_its_log_but_carries_no_client_data():
    settings = AlertSettings.from_environ(CONFIGURED)
    failure = alerts.Failure.from_context(
        context("manual__2026-12-08", error=ValueError("bad row for 'Clinica Uno <owner@clinic.example.test>'")),
        runs.SILVER_PUBLISH,
    )

    message = alerts.build_email(settings, failure)
    body = message.get_content()

    assert message["Subject"] == "[SolNexus] silver_publish failed (transform_bronze_to_silver)"
    assert message["To"] == "dev-one@example.test, dev-two@example.test"
    assert "build_silver (try 3)" in body and "manual__2026-12-08" in body
    assert "http://localhost:8080/dags/transform_bronze_to_silver/grid?dag_run_id=manual__2026-12-08" in body
    # The error passes through runs.summarize_error, which masks quoted values.
    assert "owner@clinic.example.test" not in body and "Clinica Uno" not in body


# --- sending and recording (Postgres-backed) ---


def test_a_final_failure_sends_one_email_and_records_it_sent(db, run_id):
    status = send_failure_alert(
        context(run_id), runs.SILVER_PUBLISH, environ=CONFIGURED, connect=connect_to(db), smtp_factory=FakeSMTP
    )

    assert status == "sent" and len(FakeSMTP.outbox) == 1
    assert alert_rows(db, run_id) == [("sent", None, True)]


def test_a_second_failing_task_or_repeated_callback_in_the_run_sends_nothing_more(db, run_id):
    for task_id in ("build_silver", "build_silver", "publish_silver"):
        send_failure_alert(
            context(run_id, task_id), runs.SILVER_PUBLISH, environ=CONFIGURED, connect=connect_to(db),
            smtp_factory=FakeSMTP,
        )

    assert len(FakeSMTP.outbox) == 1 and len(alert_rows(db, run_id)) == 1


def test_smtp_down_is_recorded_as_failed_and_never_raises(db, run_id):
    FakeSMTP.fail_with = smtplib.SMTPAuthenticationError(535, b"5.7.8 rejected for dev-one@example.test")

    status = send_failure_alert(
        context(run_id), runs.SILVER_PUBLISH, environ=CONFIGURED, connect=connect_to(db), smtp_factory=FakeSMTP
    )

    assert status == "failed"
    assert alert_rows(db, run_id) == [("failed", "SMTPAuthenticationError 535", False)]


def test_without_settings_the_failure_is_recorded_as_disabled(db, run_id):
    status = send_failure_alert(context(run_id), runs.SILVER_PUBLISH, environ={}, connect=connect_to(db), smtp_factory=FakeSMTP)

    assert status == "disabled" and FakeSMTP.outbox == []
    assert alert_rows(db, run_id) == [("disabled", None, False)]


def test_a_partial_configuration_is_recorded_as_misconfigured(db, run_id):
    partial = {"ALERT_SMTP_HOST": "mailpit"}

    status = send_failure_alert(context(run_id), runs.SILVER_PUBLISH, environ=partial, connect=connect_to(db), smtp_factory=FakeSMTP)

    assert status == "failed" and FakeSMTP.outbox == []
    [(row_status, summary, _)] = alert_rows(db, run_id)
    assert row_status == "failed" and summary.startswith("misconfigured: ALERT_FROM")


def test_with_the_warehouse_down_the_email_is_still_sent():
    def unreachable():
        raise psycopg2.OperationalError("could not connect")

    status = send_failure_alert(
        context("any-run"), runs.SILVER_PUBLISH, environ=CONFIGURED, connect=unreachable, smtp_factory=FakeSMTP
    )

    assert status == "sent" and len(FakeSMTP.outbox) == 1


# --- wiring into the task callbacks ---


def test_only_the_final_failure_callback_alerts(monkeypatch):
    sent: list[str] = []
    monkeypatch.setattr(alerts, "send_failure_alert", lambda ctx, pipeline: sent.append(pipeline))
    # The status write is not under test here; make it a no-op so no warehouse is needed.
    monkeypatch.setattr(runs, "mark_unfinished", lambda *args, **kwargs: None)
    monkeypatch.setattr("solnexus_ingest.core.orchestration.warehouse_conn", lambda: SimpleNamespace(close=lambda: None))
    callbacks = runs.airflow_failure_callbacks(runs.GOLD_PUBLISH)

    callbacks["on_retry_callback"](context("r1"))
    assert sent == []
    callbacks["on_failure_callback"](context("r1"))
    assert sent == [runs.GOLD_PUBLISH]



def test_the_check_command_lists_every_problem_and_fails(monkeypatch, capsys):
    for name, value in {"ALERT_SMTP_HOST": "mailpit", "ALERT_FROM": "", "ALERT_TO": ""}.items():
        monkeypatch.setenv(name, value)

    assert alerts.main(["--check"]) == 1
    assert "ALERT_FROM" in capsys.readouterr().err


def test_the_check_command_sends_a_test_email(monkeypatch):
    for name, value in CONFIGURED.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(alerts.smtplib, "SMTP", FakeSMTP)

    assert alerts.main(["--send-test"]) == 0
    assert FakeSMTP.outbox[0]["Subject"] == "[SolNexus] Test alert: alert email works"


# --- whole-run failures (SNX-80): a run that passes its dagrun_timeout fails without any task callback ---


def test_a_timed_out_run_sends_one_email_that_names_the_whole_run(db, run_id):
    status = send_failure_alert(
        dag_context(run_id), runs.SILVER_PUBLISH, whole_run=True, environ=CONFIGURED, connect=connect_to(db),
        smtp_factory=FakeSMTP,
    )

    assert status == "sent" and len(FakeSMTP.outbox) == 1
    body = FakeSMTP.outbox[0].get_content()
    assert "the whole run failed" in body and "time limit" in body
    # The task instance in a DAG callback's context is arbitrary, so the email must not blame it.
    assert "publish_silver" not in body
    assert alert_rows(db, run_id) == [("sent", None, True)]


def test_a_task_failure_then_the_run_failing_sends_one_email(db, run_id):
    send_failure_alert(context(run_id), runs.SILVER_PUBLISH, environ=CONFIGURED, connect=connect_to(db), smtp_factory=FakeSMTP)
    status = send_failure_alert(
        dag_context(run_id, reason="task_failure"), runs.SILVER_PUBLISH, whole_run=True, environ=CONFIGURED,
        connect=connect_to(db), smtp_factory=FakeSMTP,
    )

    assert status is None and len(FakeSMTP.outbox) == 1 and len(alert_rows(db, run_id)) == 1


def test_the_dag_failure_callback_marks_the_run_failed_then_alerts(monkeypatch):
    calls: list[tuple] = []
    monkeypatch.setattr(
        runs, "mark_run_failed", lambda conn, pipeline, dag_id, run_id, *, error_summary: calls.append(
            ("mark", pipeline, dag_id, run_id, error_summary)
        )
    )
    monkeypatch.setattr(
        alerts, "send_failure_alert", lambda ctx, pipeline, *, whole_run: calls.append(("alert", pipeline, whole_run))
    )
    monkeypatch.setattr("solnexus_ingest.core.orchestration.warehouse_conn", lambda: SimpleNamespace(close=lambda: None))

    runs.airflow_dag_failure_callback(runs.GOLD_PUBLISH)(dag_context("r1"))

    assert calls == [
        ("mark", runs.GOLD_PUBLISH, "transform_bronze_to_silver", "r1", "the run passed its time limit (dagrun_timeout)"),
        ("alert", runs.GOLD_PUBLISH, True),
    ]
