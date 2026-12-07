#!/usr/bin/env python3
"""The demo's live moment: a new clinic emails SolTech during the presentation, then books a demo.

    python3 demo/live_moment.py             # step 1: the email arrives now, and Gmail ingestion runs
    python3 demo/live_moment.py --booking   # step 2: the same person books a Calendly demo, and Calendar ingestion runs

Within a few minutes the inquiry shows on the dashboard (Due today and All leads, "Clinic name unknown"), with an AI
summary if GEMINI_API_KEY is set; after step 2 it has a demo booked and the clinic name proposed from the booking form.
After gold rebuilds, the Analytics page's "New leads" grows by one.

How: the mock's control API adds the message (or event) with the current time, then the Airflow REST API triggers the
ingest DAG instead of waiting for its hourly schedule. Scripted changes in the dataset would keep their dataset times,
which is why this posts its own. Everything is synthetic (example.test), and the clinic is invented. Standard library
only; reads AIRFLOW_ADMIN_USER / AIRFLOW_ADMIN_PASSWORD from the environment or .env.
"""

from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

MOCK = "http://127.0.0.1:18090"
AIRFLOW = "http://localhost:8080/api/v1"
MANILA = timezone(timedelta(hours=8))
MAILBOX = "sales@soltech.example.test"
# An invented clinic on its own example.test domain: a new identity, so ingestion opens a new inquiry.
PROSPECT = {"name": "Dr. Rhea Matias", "email": "rhea.matias@dalisaymaternity.example.test",
            "clinic": "Dalisay Maternity Clinic", "phone": "0917 000 0999"}


def env(name: str) -> str:
    """A setting from the environment, else from the repo's .env (the demo runs from a checkout)."""
    if os.environ.get(name):
        return os.environ[name]
    dotenv = Path(__file__).resolve().parents[1] / ".env"
    for line in dotenv.read_text(encoding="utf-8").splitlines() if dotenv.exists() else []:
        key, _, value = line.partition("=")
        if key.strip() == name:
            return value.strip().strip('"')
    raise SystemExit(f"{name} is not set (environment or .env)")


def post(url: str, body: dict, auth: str | None = None) -> dict:
    request = urllib.request.Request(url, data=json.dumps(body).encode(), method="POST",
                                     headers={"Content-Type": "application/json"})
    if auth:
        request.add_header("Authorization", f"Basic {auth}")
    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.loads(response.read() or b"{}")
    except urllib.error.HTTPError as error:
        # The mock answers 409 when the step already ran (same id): rerunning is harmless.
        if error.code == 409:
            return {"already": True}
        raise SystemExit(f"{url} answered {error.code}: {error.read().decode(errors='replace')[:300]}") from error


def trigger(dag_id: str) -> None:
    auth = base64.b64encode(f"{env('AIRFLOW_ADMIN_USER')}:{env('AIRFLOW_ADMIN_PASSWORD')}".encode()).decode()
    run = post(f"{AIRFLOW}/dags/{dag_id}/dagRuns", {"conf": {}}, auth)
    print(f"Triggered {dag_id} ({run.get('dag_run_id', 'queued')}); watch it at http://localhost:8080")


def email_arrives(now: datetime) -> None:
    result = post(f"{MOCK}/_mock/gmail/messages", {
        "id": "live-001",
        "thread_id": "live-thr-001",
        "labels": ["INBOX"],
        "sent_at": now.isoformat(),
        "sender": f"{PROSPECT['name']} <{PROSPECT['email']}>",
        "to": [f"SolTech <{MAILBOX}>"],
        "subject": "EMR for our maternity clinic: offline charting and YAKAP?",
        "body": (
            "Good afternoon! We run a small maternity clinic in Lipa with two OB-GYNs and about 400 patients a month. "
            "Our internet drops most afternoons, so we need charting that keeps working offline. Can your system also "
            "file YAKAP claims? We'd like to decide before the next PhilHealth deadline, so a demo this week would be "
            "great.\n\nThank you,\nDr. Rhea Matias"
        ),
    })
    print("The email is in the mock inbox." if not result.get("already") else "The email was already sent.")
    trigger("ingest_email")


def booking_arrives(now: datetime) -> None:
    starts = (now + timedelta(days=2)).replace(hour=10, minute=0, second=0, microsecond=0)
    result = post(f"{MOCK}/_mock/calendar/events", {
        "id": "live-evt-001",
        "summary": f"30 Minute Meeting between SolTech Sales and {PROSPECT['name'][4:]}",
        "description": (
            "Event Name: 30 Minute Meeting\n\nLocation: This is a Google Meet web conference.\n"
            f"https://meet.example.test/sol-live-demo\n\nInvitee: {PROSPECT['name'][4:]}\n"
            f"Invitee Email: {PROSPECT['email']}\n\nClinic/Hospital Name: {PROSPECT['clinic']}\n"
            f"Cellphone/Contact Number: {PROSPECT['phone']}\n\nNeed to make changes to this event?\n"
            "Cancel: https://calendly.example.test/cancellations/live-demo\n"
            "Reschedule: https://calendly.example.test/reschedulings/live-demo\n\nPowered by Calendly.com"
        ),
        "organizer": MAILBOX,
        "attendees": [{"email": MAILBOX, "response_status": "accepted"},
                      {"email": PROSPECT["email"], "response_status": "accepted"}],
        "start": {"date_time": starts.replace(tzinfo=None).isoformat(), "time_zone": "Asia/Manila"},
        "end": {"date_time": (starts + timedelta(minutes=30)).replace(tzinfo=None).isoformat(),
                "time_zone": "Asia/Manila"},
    })
    print("The demo booking is in the mock calendar." if not result.get("already") else "Already booked.")
    trigger("ingest_calendar")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--booking", action="store_true", help="step 2: the same person books a demo")
    args = parser.parse_args(argv)
    now = datetime.now(MANILA).replace(microsecond=0)
    booking_arrives(now) if args.booking else email_arrives(now)
    return 0


if __name__ == "__main__":
    sys.exit(main())
