"""Contract: the master container's scan API, driven over HTTP exactly as Airflow will, against the mock Google.

The whole chain runs for real: HTTP into the master, its bearer check, the scan row in Postgres, the background
thread, google-auth refreshing against the mock's /token, Gmail calls to the mock, parsing, bronze writes, and the
outcome read back by polling. Only Google is replaced, and the mock is steered through its /_mock controls.

Dataset facts relied on (the mock's datasets/README.md): a full sync stores 9 of the 16 seed messages (spam is
hidden from messages.list; Gmail selection skips the draft and one message per noise rule, with the selection
settings the master under test is given, the same as conftest's GMAIL_SETTINGS). Bronze is append-only and shared
with earlier runs, so assertions use inserted + already_stored.
"""

from __future__ import annotations

import time
import uuid

import requests

POLL_TIMEOUT_SECONDS = 60


def start_scan(api: requests.Session, requested_by: str, source: str = "gmail") -> requests.Response:
    return api.post(f"{api.base_url}/api/scans", json={"source": source, "requested_by": requested_by}, timeout=10)


def poll_until_finished(api: requests.Session, scan_id: str) -> dict:
    """What the ingest DAG does: GET the scan until it succeeds or fails."""
    deadline = time.monotonic() + POLL_TIMEOUT_SECONDS
    while time.monotonic() < deadline:
        scan = api.get(f"{api.base_url}/api/scans/{scan_id}", timeout=10).json()["data"]
        if scan["status"] in ("succeeded", "failed"):
            return scan
        time.sleep(0.2)
    raise AssertionError(f"scan {scan_id} did not finish within {POLL_TIMEOUT_SECONDS}s")


def run_scan(api: requests.Session, requested_by: str) -> dict:
    response = start_scan(api, requested_by)
    assert response.status_code == 201, response.text
    return poll_until_finished(api, response.json()["data"]["scan_id"])


def requester() -> str:
    """A requested_by no other run used, like an Airflow run ID."""
    return f"contract:{uuid.uuid4().hex[:10]}"


def test_master_is_ready_against_the_test_database(master_url, db):
    response = requests.get(f"{master_url}/api/health/ready", timeout=10)

    assert response.status_code == 200, response.text


def test_scan_routes_refuse_a_missing_token(master_url):
    response = requests.post(f"{master_url}/api/scans", json={"source": "gmail", "requested_by": "x"}, timeout=10)

    assert response.status_code == 401 and response.headers.get("WWW-Authenticate") == "Bearer"


def test_a_scan_started_over_http_ingests_the_mailbox(master_api, db):
    scan = run_scan(master_api, requester())

    assert scan["status"] == "succeeded" and scan["mode"] == "full"  # db fixture cleared the cursor first
    assert scan["counts"]["inserted"] + scan["counts"]["already_stored"] == 9
    assert scan["counts"]["skipped_by_label"] == 1 and scan["retryable"] is None
    # The container was given the selection settings: the vendor invoice and the staff label count.
    assert scan["counts"]["skipped_excluded_sender"] == 1


def test_the_next_scan_is_incremental_and_picks_up_new_mail(master_api, db, mock_control):
    run_scan(master_api, requester())
    mock_control(
        "gmail/messages",
        {
            "id": f"msg-master-{uuid.uuid4().hex[:8]}",
            "thread_id": "thr-master",
            "labels": ["INBOX"],
            "sent_at": "2026-11-20T09:30:00+08:00",
            "sender": "New Clinic <owner@new-clinic.example.test>",
            "to": ["sales@soltech.example.test"],
            "subject": "Demo please",
            "body": "May we book a demo?",
        },
    )

    scan = run_scan(master_api, requester())

    assert scan["mode"] == "incremental" and scan["counts"]["inserted"] == 1


def test_overlapping_requests_are_refused_for_others_and_adopted_by_the_same_requester(master_api, db, mock_url):
    # Slow every Gmail call so the first scan is still running when the next requests arrive.
    requests.put(f"{mock_url}/_mock/delays/gmail", json={"delay_ms": 1500}, timeout=10).raise_for_status()
    first_requester = requester()
    first = start_scan(master_api, first_requester).json()["data"]

    other = start_scan(master_api, requester())
    again = start_scan(master_api, first_requester)
    requests.put(f"{mock_url}/_mock/delays/gmail", json={"delay_ms": 0}, timeout=10).raise_for_status()
    finished = poll_until_finished(master_api, first["scan_id"])

    assert other.status_code == 409 and other.json()["active_scan_id"] == first["scan_id"]
    assert again.status_code == 200 and again.json()["data"]["scan_id"] == first["scan_id"]
    assert finished["status"] == "succeeded"


def test_used_up_quota_fails_the_scan_as_retryable(master_api, db, mock_control):
    mock_control("faults", {"target": "gmail", "kind": "daily_quota", "times": 1})

    scan = run_scan(master_api, requester())

    assert (scan["status"], scan["error_code"], scan["retryable"]) == ("failed", "quota_exhausted", True)


def test_revoked_consent_fails_the_scan_as_needing_a_person(master_api, db, mock_control):
    mock_control("oauth/revoke")

    scan = run_scan(master_api, requester())

    assert (scan["status"], scan["error_code"], scan["retryable"]) == ("failed", "auth_required", False)
    assert "secret" not in scan["error_summary"]  # summaries never carry credentials


def test_a_calendar_scan_started_over_http_ingests_the_bookings(master_api, db):
    # SNX-72: calendar scans run like Gmail scans. The db fixture cleared the calendar cursor: a full sync.
    response = start_scan(master_api, requester(), source="google_calendar")
    assert response.status_code == 201, response.text

    scan = poll_until_finished(master_api, response.json()["data"]["scan_id"])

    assert (scan["source"], scan["status"], scan["mode"]) == ("google_calendar", "succeeded", "full")
    # The seed's events with an external attendee; the internal stand-up and the personal block are skipped.
    assert scan["counts"]["inserted"] + scan["counts"]["already_stored"] == 11
    assert scan["counts"]["skipped_not_selected"] == 2
