"""Master app skeleton: liveness, readiness and the error envelope, in-process with a fake database (no Postgres)."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from master_app import build_master_app
from master_database import DatabaseUnavailable
from master_settings import MasterSettings


class FakeDatabase:
    """Stands in for MasterDatabase: reachable or not, and remembers whether the app closed it."""

    def __init__(self, reachable: bool = True) -> None:
        self.reachable = reachable
        self.closed = False

    def check_reachable(self) -> None:
        if not self.reachable:
            raise DatabaseUnavailable("OperationalError")

    def close(self) -> None:
        self.closed = True


class FakeScans:
    """Stands in for ScanRunner: records the startup recovery and the shutdown."""

    def __init__(self, database_down_at_startup: bool = False) -> None:
        self.database_down_at_startup = database_down_at_startup
        self.recovered = False
        self.shut_down = False

    def recover_interrupted_scans(self) -> int:
        if self.database_down_at_startup:
            raise DatabaseUnavailable("OperationalError")
        self.recovered = True
        return 0

    def shutdown(self) -> None:
        self.shut_down = True


@pytest.fixture
def settings(tmp_path) -> MasterSettings:
    token_file = tmp_path / "google-token.json"
    token_file.write_text(json.dumps({"client_id": "id", "client_secret": "secret", "refresh_token": "refresh"}))
    return MasterSettings(
        environment="ci",
        log_level="INFO",
        database_url="postgresql://unused",
        api_token="ci-token",
        google_token_file=token_file,
        google_account_email="sales@soltech.example.test",
    )


def test_liveness_needs_nothing_but_the_process(settings):
    client = TestClient(build_master_app(settings, FakeDatabase(reachable=False), FakeScans()))

    response = client.get("/api/health")

    assert response.status_code == 200 and response.json() == {"status": "ok", "environment": "ci"}


def test_ready_when_the_database_answers_and_the_token_file_reads(settings):
    response = TestClient(build_master_app(settings, FakeDatabase(), FakeScans())).get("/api/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"database": "ok", "google_token_file": "ok"}}


def test_not_ready_names_each_failing_check(settings):
    settings.google_token_file.unlink()

    response = TestClient(build_master_app(settings, FakeDatabase(reachable=False), FakeScans())).get(
        "/api/health/ready"
    )

    assert response.status_code == 503
    assert response.json()["checks"] == {"database": "unavailable", "google_token_file": "unreadable"}


def test_unknown_route_uses_the_error_envelope(settings):
    response = TestClient(build_master_app(settings, FakeDatabase(), FakeScans())).get("/api/nothing")

    assert response.status_code == 404
    assert response.json() == {"success": False, "error": "NOT_FOUND", "message": "Not Found", "status": 404}


def test_unexpected_error_is_a_generic_500_without_internal_details(settings):
    app = build_master_app(settings, FakeDatabase(), FakeScans())

    def broken():
        raise RuntimeError("internal detail that must not leak")

    app.add_api_route("/api/broken", broken)
    response = TestClient(app, raise_server_exceptions=False).get("/api/broken")

    assert response.status_code == 500 and response.json()["error"] == "INTERNAL_ERROR"
    assert "internal detail" not in response.text


def test_shutdown_closes_the_database_pool(settings):
    database = FakeDatabase()

    with TestClient(
        build_master_app(settings, database, FakeScans())
    ):  # entering and leaving runs startup and shutdown
        assert not database.closed

    assert database.closed


def test_startup_recovers_interrupted_scans_and_shutdown_stops_the_runner(settings):
    scans = FakeScans()

    with TestClient(build_master_app(settings, FakeDatabase(), scans)):
        assert scans.recovered and not scans.shut_down

    assert scans.shut_down


def test_a_database_outage_at_startup_does_not_stop_the_master(settings):
    with TestClient(build_master_app(settings, FakeDatabase(reachable=False), FakeScans(True))) as client:
        assert client.get("/api/health").status_code == 200
        assert client.get("/api/health/ready").status_code == 503
