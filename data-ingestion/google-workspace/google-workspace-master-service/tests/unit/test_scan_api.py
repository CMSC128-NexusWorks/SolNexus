"""Scan API routes in-process with a fake runner: auth, start/adopt/conflict, polling, listing, error mapping."""

from __future__ import annotations

import json
from datetime import UTC, datetime

import pytest
from fastapi.testclient import TestClient

from master_app import build_master_app
from master_database import DatabaseUnavailable
from master_settings import MasterSettings
from services.scan_records import ActiveScanExists, ScanRecord, ScanStartContended
from services.scan_runner import ScanSourceNotImplemented

TOKEN = "ci-scan-api-token"
SCAN_ID = "6f1c1a2e-1111-4a5b-9c3d-000000000001"
NOW = datetime(2026, 11, 29, 1, 0, tzinfo=UTC)


def record(**changes) -> ScanRecord:
    values = {
        "scan_id": SCAN_ID,
        "source": "gmail",
        "source_account_id": "sales@soltech.example.test",
        "status": "queued",
        "requested_by": "airflow:run-1",
        "mode": None,
        "counts": {},
        "error_code": None,
        "error_summary": None,
        "created_at": NOW,
        "started_at": None,
        "finished_at": None,
    }
    return ScanRecord(**{**values, **changes})


class FakeScans:
    """Stands in for ScanRunner. `start_outcome` is returned or raised by start_scan."""

    def __init__(self) -> None:
        self.start_outcome: ScanRecord | Exception = record()
        self.scans: dict[str, ScanRecord] = {SCAN_ID: record()}
        self.started: list[tuple[str, str]] = []
        self.listed: list[tuple[str | None, int]] = []
        self.database_down = False

    def start_scan(self, source, requested_by):
        self.started.append((source, requested_by))
        if isinstance(self.start_outcome, Exception):
            raise self.start_outcome
        return self.start_outcome

    def get_scan(self, scan_id):
        if self.database_down:
            raise DatabaseUnavailable("OperationalError")
        return self.scans.get(scan_id)

    def list_recent_scans(self, source, limit):
        self.listed.append((source, limit))
        return list(self.scans.values())

    def recover_interrupted_scans(self):
        return 0

    def shutdown(self):
        pass


class FakeDatabase:
    def check_reachable(self):
        pass

    def close(self):
        pass


@pytest.fixture
def scans() -> FakeScans:
    return FakeScans()


@pytest.fixture
def client(tmp_path, scans) -> TestClient:
    token_file = tmp_path / "google-token.json"
    token_file.write_text(json.dumps({"client_id": "id", "client_secret": "secret", "refresh_token": "refresh"}))
    settings = MasterSettings(
        environment="ci",
        log_level="INFO",
        database_url="postgresql://unused",
        api_token=TOKEN,
        google_token_file=token_file,
        google_account_email="sales@soltech.example.test",
    )
    client = TestClient(build_master_app(settings, FakeDatabase(), scans))
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    return client


START = {"source": "gmail", "requested_by": "airflow:run-1"}


# --- auth ---


@pytest.mark.parametrize("header", [None, "Bearer wrong-token", f"Basic {TOKEN}", "Bearer"])
def test_scan_routes_need_the_api_token(client, header):
    headers = {"Authorization": header} if header else {}
    if header is None:
        del client.headers["Authorization"]

    response = client.get("/api/scans", headers=headers)

    assert response.status_code == 401 and response.headers["WWW-Authenticate"] == "Bearer"
    assert response.json()["error"] == "UNAUTHORIZED"


def test_health_stays_open_for_docker_without_a_token(client):
    del client.headers["Authorization"]

    assert client.get("/api/health").status_code == 200


# --- starting ---


def test_start_returns_201_with_the_queued_scan(client, scans):
    response = client.post("/api/scans", json=START)

    body = response.json()
    assert response.status_code == 201 and body["success"] is True
    assert body["data"]["scan_id"] == SCAN_ID and body["data"]["status"] == "queued"
    assert "source_account_id" not in body["data"]  # the account address is not exposed
    assert scans.started == [("gmail", "airflow:run-1")]


def test_the_same_requester_adopts_its_own_active_scan_with_200(client, scans):
    scans.start_outcome = ActiveScanExists(record(status="running", started_at=NOW))

    response = client.post("/api/scans", json=START)

    assert response.status_code == 200 and response.json()["data"]["status"] == "running"


def test_another_requester_gets_409_with_the_active_scan_id(client, scans):
    scans.start_outcome = ActiveScanExists(record(status="running", started_at=NOW, requested_by="manual:someone"))

    response = client.post("/api/scans", json=START)

    body = response.json()
    assert response.status_code == 409 and body["error"] == "CONFLICT" and body["active_scan_id"] == SCAN_ID


def test_calendar_is_501_until_it_is_implemented(client, scans):
    scans.start_outcome = ScanSourceNotImplemented("google_calendar scans are not available yet")

    response = client.post("/api/scans", json={"source": "google_calendar", "requested_by": "airflow:run-1"})

    assert response.status_code == 501 and response.json()["error"] == "NOT_IMPLEMENTED"


def test_database_outage_is_503(client, scans):
    scans.start_outcome = DatabaseUnavailable("OperationalError")

    assert client.post("/api/scans", json=START).status_code == 503


def test_a_start_that_keeps_racing_a_finishing_scan_is_503_not_500(client, scans):
    scans.start_outcome = ScanStartContended("a gmail scan kept finishing as this one started; try again")

    response = client.post("/api/scans", json=START)

    assert response.status_code == 503 and response.json()["error"] == "UNAVAILABLE"


@pytest.mark.parametrize(
    "body",
    [
        {"source": "facebook", "requested_by": "airflow:run-1"},
        {"source": "gmail"},
        {"source": "gmail", "requested_by": ""},
        {**START, "priority": "high"},  # unknown field
    ],
)
def test_bad_start_requests_are_422(client, body):
    response = client.post("/api/scans", json=body)

    assert response.status_code == 422 and response.json()["error"] == "VALIDATION_FAILED"


# --- polling and listing ---


def test_polling_returns_the_scan_and_404_for_an_unknown_one(client):
    found = client.get(f"/api/scans/{SCAN_ID}")
    unknown = client.get("/api/scans/6f1c1a2e-1111-4a5b-9c3d-999999999999")
    malformed = client.get("/api/scans/not-a-uuid")

    assert found.status_code == 200 and found.json()["data"]["scan_id"] == SCAN_ID
    assert unknown.status_code == 404 and unknown.json()["error"] == "NOT_FOUND"
    assert malformed.status_code == 422


def test_polling_during_a_database_outage_is_503(client, scans):
    scans.database_down = True

    assert client.get(f"/api/scans/{SCAN_ID}").status_code == 503


@pytest.mark.parametrize(
    ("error_code", "retryable"),
    [
        ("quota_exhausted", True),
        ("retries_exhausted", True),
        ("interrupted", True),
        ("internal_error", True),
        ("auth_required", False),
        ("permission_denied", False),
        ("account_mismatch", False),
    ],
)
def test_failed_scans_say_whether_a_retry_can_help(client, scans, error_code, retryable):
    scans.scans[SCAN_ID] = record(status="failed", finished_at=NOW, error_code=error_code, error_summary="x")

    assert client.get(f"/api/scans/{SCAN_ID}").json()["data"]["retryable"] is retryable


def test_retryable_is_null_for_scans_that_did_not_fail(client, scans):
    scans.scans[SCAN_ID] = record(
        status="succeeded", started_at=NOW, finished_at=NOW, mode="incremental", counts={"inserted": 2}
    )

    data = client.get(f"/api/scans/{SCAN_ID}").json()["data"]

    assert data["retryable"] is None and data["mode"] == "incremental" and data["counts"] == {"inserted": 2}


def test_listing_passes_source_and_limit_and_bounds_the_limit(client, scans):
    listed = client.get("/api/scans", params={"source": "gmail", "limit": 5})
    too_many = client.get("/api/scans", params={"limit": 101})

    assert listed.status_code == 200 and len(listed.json()["data"]) == 1
    assert scans.listed == [("gmail", 5)]
    assert too_many.status_code == 422
