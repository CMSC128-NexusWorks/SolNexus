"""The scan API through the real app, connection pool, runner and PostgreSQL, with an in-memory Gmail.

Integration: needs SOLNEXUS_TEST_DATABASE_URL. Exercises exactly what Airflow will do: POST a scan, poll it until it
finishes, and read the outcome. Each test uses its own mailbox and removes its scan rows afterwards.
"""

from __future__ import annotations

import json
import os
import threading
import time

import pytest
from fastapi.testclient import TestClient

from master_app import build_master_app
from master_database import MasterDatabase
from master_settings import MasterSettings
from services.scan_runner import GmailScanConfig, ScanRunner
from tests.fake_gmail import FakeMailbox
from tests.gmail_messages import inbound, outbound

TOKEN = "integration-scan-api-token"


@pytest.fixture
def mailbox(db, parties) -> FakeMailbox:
    box = FakeMailbox(parties.mailbox)
    box.add(inbound("m1", sender=parties.lead, mailbox=parties.mailbox))
    box.add(outbound("m2", to=parties.lead, mailbox=parties.mailbox))
    yield box
    with db.cursor() as cur:
        cur.execute("DELETE FROM app.ingestion_scans WHERE source_account_id = %s", (parties.mailbox,))
    db.commit()


def make_client(tmp_path, parties, gmail_client) -> tuple[TestClient, ScanRunner]:
    token_file = tmp_path / "google-token.json"
    token_file.write_text(json.dumps({"client_id": "id", "client_secret": "secret", "refresh_token": "refresh"}))
    settings = MasterSettings(
        environment="ci",
        log_level="INFO",
        database_url=os.environ["SOLNEXUS_TEST_DATABASE_URL"],
        api_token=TOKEN,
        google_token_file=token_file,
        google_account_email=parties.mailbox,
    )
    database = MasterDatabase(settings.database_url, pool_size=4)
    runner = ScanRunner(
        database,
        GmailScanConfig(token_file, "http://unused/token", "http://unused/gmail", parties.mailbox, None, None),
        gmail_client_factory=lambda _config: gmail_client,
    )
    client = TestClient(build_master_app(settings, database, runner))
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    return client, runner


def poll_until_finished(client: TestClient, scan_id: str, timeout: float = 30) -> dict:
    """What Airflow does: GET the scan until it succeeds or fails."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        scan = client.get(f"/api/scans/{scan_id}").json()["data"]
        if scan["status"] in ("succeeded", "failed"):
            return scan
        time.sleep(0.05)
    raise AssertionError(f"scan {scan_id} did not finish within {timeout}s")


def test_start_then_poll_until_the_scan_succeeds(tmp_path, db, parties, mailbox):
    client, _runner = make_client(tmp_path, parties, mailbox)
    with client:
        started = client.post("/api/scans", json={"source": "gmail", "requested_by": "airflow:e2e-1"})
        scan = poll_until_finished(client, started.json()["data"]["scan_id"])
        listed = client.get("/api/scans", params={"source": "gmail"}).json()["data"]

    assert started.status_code == 201
    assert scan["status"] == "succeeded" and scan["mode"] == "full" and scan["counts"]["inserted"] == 2
    assert scan["retryable"] is None and scan["scan_id"] in [s["scan_id"] for s in listed]


def test_overlap_is_refused_for_others_and_adopted_by_the_same_requester(tmp_path, db, parties, mailbox):
    release = threading.Event()

    class SlowMailbox(FakeMailbox):
        def get_profile(self):
            release.wait(timeout=30)
            return super().get_profile()

    client, _runner = make_client(tmp_path, parties, SlowMailbox(parties.mailbox))
    with client:
        first = client.post("/api/scans", json={"source": "gmail", "requested_by": "airflow:run-A"}).json()["data"]
        other = client.post("/api/scans", json={"source": "gmail", "requested_by": "airflow:run-B"})
        retry = client.post("/api/scans", json={"source": "gmail", "requested_by": "airflow:run-A"})
        release.set()
        poll_until_finished(client, first["scan_id"])

    assert other.status_code == 409 and other.json()["active_scan_id"] == first["scan_id"]
    assert retry.status_code == 200 and retry.json()["data"]["scan_id"] == first["scan_id"]
