"""Email the team once when a pipeline run finally fails (FR-18, SNX-42; docs/contracts/pipeline-alerts-v1.md).

Called from the task's on_failure_callback only, i.e. after the last retry (runs.airflow_failure_callbacks), and from
the DAG's on_failure_callback when the whole run fails, e.g. after dagrun_timeout (runs.airflow_dag_failure_callback,
SNX-80). Retries are normal, so a transient failure that later succeeds sends nothing.

Order of work, and why:
1. Claim the run in app.pipeline_alerts (INSERT ... ON CONFLICT DO NOTHING) and commit BEFORE sending. The row is
   unique per (dag_id, airflow_run_id), so a second failing task in the same run, or a repeated callback, finds the
   claim taken and sends nothing more.
2. Send over SMTP.
3. Record the outcome: 'sent', or 'failed' with a redacted error. 'disabled' when alerts are not configured.

If the warehouse itself is unreachable (it may be why the run failed), the claim cannot be recorded. The email is then
sent anyway: a possible duplicate is better than silence during the outage alerts exist for.

The email carries pipeline, DAG, task, run id, try number, the redacted error summary (runs.summarize_error) and a log
link: never lead names, addresses or message text. send_failure_alert never raises, because an alert problem must not
hide the real failure in the task log.
"""

from __future__ import annotations

import logging
import os
import smtplib
import ssl
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from email.message import EmailMessage
from typing import Any
from urllib.parse import quote, urlencode

from psycopg2.extensions import connection as Connection

from solnexus_ingest.core.runs import dag_run_failure_summary, summarize_error

log = logging.getLogger(__name__)

SMTP_TIMEOUT_SECONDS = 20
# Values copied from .env.example that were never replaced; sending with them would only fail later and less clearly.
PLACEHOLDERS = frozenset({"replace-me", "changeme", "change-me", "your-app-password", "example"})
# task_id recorded for a whole-run failure: a DAG callback's task instance is arbitrary, so no task is named.
WHOLE_RUN = "(whole run)"

CLAIM = """
    INSERT INTO app.pipeline_alerts (pipeline, dag_id, airflow_run_id, task_id, try_number, status, error_summary)
    VALUES (%s, %s, %s, %s, %s, %s, %s)
    ON CONFLICT (dag_id, airflow_run_id) DO NOTHING
    RETURNING alert_id
"""
FINISH = """
    UPDATE app.pipeline_alerts
       SET status = %s, error_summary = %s, sent_at = CASE WHEN %s = 'sent' THEN now() END
     WHERE alert_id = %s
"""


@dataclass(frozen=True)
class AlertSettings:
    """ALERT_* settings. Built without raising: problems are collected so every one is reported at once."""

    host: str | None
    port: int
    username: str | None
    password: str | None = field(repr=False)
    starttls: bool
    sender: str | None
    recipients: tuple[str, ...]
    airflow_base_url: str
    problems: tuple[str, ...] = ()

    @property
    def enabled(self) -> bool:
        """Alerts are on as soon as a host is set; without one, failures are recorded as 'disabled'."""
        return self.host is not None

    @classmethod
    def from_environ(cls, environ: Mapping[str, str]) -> AlertSettings:
        def text(name: str) -> str | None:
            return (environ.get(name) or "").strip() or None

        problems: list[str] = []
        host = text("ALERT_SMTP_HOST")
        port_text = text("ALERT_SMTP_PORT") or "587"
        port = 587
        if port_text.isdigit() and 0 < int(port_text) < 65536:
            port = int(port_text)
        else:
            problems.append("ALERT_SMTP_PORT must be a port number")
        starttls_text = (text("ALERT_SMTP_STARTTLS") or "true").lower()
        if starttls_text not in {"true", "false"}:
            problems.append("ALERT_SMTP_STARTTLS must be true or false")
        username, password = text("ALERT_SMTP_USERNAME"), text("ALERT_SMTP_PASSWORD")
        if bool(username) != bool(password):
            problems.append("ALERT_SMTP_USERNAME and ALERT_SMTP_PASSWORD must be set together")
        sender = text("ALERT_FROM")
        recipients = tuple(r.strip() for r in (text("ALERT_TO") or "").split(",") if r.strip())
        if host:
            if not sender or "@" not in sender:
                problems.append("ALERT_FROM must be an email address")
            if not recipients or any("@" not in r for r in recipients):
                problems.append("ALERT_TO must list one or more email addresses, comma-separated")
        # Names only, never values: these strings end up in app.pipeline_alerts.error_summary.
        for name, value in (("ALERT_SMTP_HOST", host), ("ALERT_SMTP_PASSWORD", password)):
            if value and value.lower() in PLACEHOLDERS:
                problems.append(f"{name} still holds a placeholder")
        return cls(
            host=host,
            port=port,
            username=username,
            password=password,
            starttls=starttls_text == "true",
            sender=sender,
            recipients=recipients,
            airflow_base_url=(text("ALERT_AIRFLOW_BASE_URL") or "http://localhost:8080").rstrip("/"),
            problems=tuple(problems),
        )


@dataclass(frozen=True)
class Failure:
    """The facts of one final task failure, taken from the Airflow callback context."""

    pipeline: str
    dag_id: str
    airflow_run_id: str
    task_id: str
    try_number: int
    error_summary: str | None

    @classmethod
    def from_context(cls, context: Mapping[str, Any], pipeline: str) -> Failure:
        ti = context["ti"]
        return cls(
            pipeline=pipeline,
            dag_id=context["dag"].dag_id,
            airflow_run_id=context["run_id"],
            task_id=ti.task_id,
            try_number=ti.try_number,
            error_summary=summarize_error(context.get("exception")),
        )

    @classmethod
    def whole_run(cls, context: Mapping[str, Any], pipeline: str) -> Failure:
        """A run that failed as a whole (SNX-80). Names no task and no try: the context's task instance is arbitrary."""
        return cls(
            pipeline=pipeline,
            dag_id=context["dag"].dag_id,
            airflow_run_id=context["run_id"],
            task_id=WHOLE_RUN,
            try_number=0,
            error_summary=dag_run_failure_summary(context.get("reason")),
        )


def log_link(settings: AlertSettings, failure: Failure) -> str:
    """The Airflow grid view of the failed task, built from ALERT_AIRFLOW_BASE_URL.

    Built here rather than from ti.log_url, which uses Airflow's own base_url: inside Docker that is often an address
    only the containers can reach.
    """
    if failure.task_id == WHOLE_RUN:
        query = urlencode({"dag_run_id": failure.airflow_run_id})
    else:
        query = urlencode({"dag_run_id": failure.airflow_run_id, "task_id": failure.task_id, "tab": "logs"})
    return f"{settings.airflow_base_url}/dags/{quote(failure.dag_id)}/grid?{query}"


def build_email(settings: AlertSettings, failure: Failure) -> EmailMessage:
    """Plain-text email with pipeline facts only (no client data, see module docstring)."""
    whole_run = failure.task_id == WHOLE_RUN
    message = EmailMessage()
    message["Subject"] = f"[SolNexus] {failure.pipeline} failed ({failure.dag_id})"
    message["From"] = settings.sender
    message["To"] = ", ".join(settings.recipients)
    message.set_content(
        "\n".join(
            [
                "A SolNexus pipeline run failed."
                if whole_run
                else "A SolNexus pipeline run failed after its last retry.",
                "",
                f"Pipeline:  {failure.pipeline}",
                f"DAG:       {failure.dag_id}",
                "Task:      none, the whole run failed"
                if whole_run
                else f"Task:      {failure.task_id} (try {failure.try_number})",
                f"Run:       {failure.airflow_run_id}",
                f"Error:     {failure.error_summary or 'not available'}",
                f"{'Run' if whole_run else 'Task'} log:  {log_link(settings, failure)}",
                "",
                "The dashboard keeps showing the last successful data. See data-platform/README.md,",
                '"Failures and recovery", for what to do. You get one email per failed run.',
            ]
        )
    )
    return message


def send_email(settings: AlertSettings, message: EmailMessage, smtp_factory: Callable[..., smtplib.SMTP]) -> None:
    """Deliver through the configured server, upgrading to TLS first when ALERT_SMTP_STARTTLS is true."""
    with smtp_factory(settings.host, settings.port, timeout=SMTP_TIMEOUT_SECONDS) as smtp:
        if settings.starttls:
            smtp.starttls(context=ssl.create_default_context())
        if settings.username:
            smtp.login(settings.username, settings.password)
        smtp.send_message(message)


def smtp_error_summary(exc: BaseException) -> str:
    """Class name and SMTP reply code only: a server's reply text can echo addresses or the login name."""
    code = getattr(exc, "smtp_code", None)
    return f"{type(exc).__name__} {code}" if code else type(exc).__name__


def claim(conn: Connection, failure: Failure, status: str, error_summary: str | None) -> str | None:
    """Insert the run's alert row and commit. Returns its id, or None if this run already has one."""
    with conn.cursor() as cur:
        cur.execute(
            CLAIM,
            (
                failure.pipeline,
                failure.dag_id,
                failure.airflow_run_id,
                failure.task_id,
                failure.try_number,
                status,
                error_summary,
            ),
        )
        row = cur.fetchone()
    conn.commit()
    return row[0] if row else None


def finish(conn: Connection, alert_id: str, status: str, error_summary: str | None) -> None:
    with conn.cursor() as cur:
        cur.execute(FINISH, (status, error_summary, status, alert_id))
    conn.commit()


def send_failure_alert(
    context: Mapping[str, Any],
    pipeline: str,
    *,
    environ: Mapping[str, str] | None = None,
    connect: Callable[[], Connection] | None = None,
    smtp_factory: Callable[..., smtplib.SMTP] = smtplib.SMTP,
    whole_run: bool = False,
) -> str | None:
    """Claim, send and record one alert for this failed run. Returns the final status, or None if already alerted.

    environ, connect and smtp_factory exist for tests; the callback uses the process environment, the warehouse
    connection and the real SMTP client. Never raises.
    """
    try:
        settings = AlertSettings.from_environ(os.environ if environ is None else environ)
        failure = Failure.whole_run(context, pipeline) if whole_run else Failure.from_context(context, pipeline)
        if connect is None:
            from solnexus_ingest.core.orchestration import warehouse_conn

            connect = warehouse_conn
        # What to record if no email will be attempted: off, or misconfigured (names of the bad settings only).
        if not settings.enabled:
            initial, initial_error = "disabled", None
        elif settings.problems:
            initial, initial_error = "failed", "misconfigured: " + "; ".join(settings.problems)
        else:
            initial, initial_error = "sending", None

        conn: Connection | None = None
        alert_id = None
        try:
            conn = connect()
            alert_id = claim(conn, failure, initial, initial_error)
            if alert_id is None:
                log.info("alert for %s run %s already recorded; not sending again", failure.dag_id, failure.airflow_run_id)
                conn.close()
                return None
        except Exception as exc:  # noqa: BLE001 - see module docstring: send even when the warehouse is down
            log.warning("could not record the alert claim (%s); sending without deduplication", type(exc).__name__)
            if conn is not None:
                conn.close()
            conn = None

        if initial != "sending":
            log.warning("pipeline alert not sent: %s", initial_error or "alerts are not configured (ALERT_SMTP_HOST)")
            if conn is not None:
                conn.close()
            return initial

        try:
            send_email(settings, build_email(settings, failure), smtp_factory)
            status, error = "sent", None
            log.info("sent the failure alert for %s run %s", failure.dag_id, failure.airflow_run_id)
        except Exception as exc:  # noqa: BLE001 - a failed send is recorded, never raised
            status, error = "failed", smtp_error_summary(exc)
            log.warning("could not send the failure alert: %s", error)
        if conn is not None and alert_id is not None:
            try:
                finish(conn, alert_id, status, error)
            finally:
                conn.close()
        return status
    except Exception:  # noqa: BLE001 - see module docstring
        log.exception("pipeline alert failed unexpectedly")
        return None


def main(argv: list[str] | None = None) -> int:
    """Check the ALERT_* settings, and optionally send a test email, without failing a pipeline.

        python -m solnexus_ingest.core.alerts --check        # every settings problem at once; exit 1 if any
        python -m solnexus_ingest.core.alerts --send-test    # also send one test email (live SMTP evidence)

    The test email is not recorded in app.pipeline_alerts: it belongs to no DAG run.
    """
    import argparse
    import sys

    parser = argparse.ArgumentParser(description="Check the pipeline alert settings (pipeline-alerts-v1.md).")
    parser.add_argument("--check", action="store_true", help="validate the settings only (the default)")
    parser.add_argument("--send-test", action="store_true", help="also send one test email")
    args = parser.parse_args(argv)

    settings = AlertSettings.from_environ(os.environ)
    if not settings.enabled:
        print("Alerts are off: ALERT_SMTP_HOST is not set.")
        return 1 if args.send_test else 0
    if settings.problems:
        print("Alert settings are invalid:", file=sys.stderr)
        for problem in settings.problems:
            print(f"  - {problem}", file=sys.stderr)
        return 1
    print(f"Alert settings OK: {settings.host}:{settings.port}, {len(settings.recipients)} recipient(s).")
    if args.send_test:
        test = Failure("test_alert", "manual_check", "manual__alert_test", "send_test", 1, "a test, nothing failed")
        message = build_email(settings, test)
        message.replace_header("Subject", "[SolNexus] Test alert: alert email works")
        try:
            send_email(settings, message, smtplib.SMTP)
        except Exception as exc:  # noqa: BLE001 - report the class and code only, like a recorded failure
            print(f"Sending failed: {smtp_error_summary(exc)}", file=sys.stderr)
            return 1
        print("Test email sent.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
