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
    client = TestClient(build_master_app(settings, FakeDatabase(reachable=False)))

    response = client.get("/api/health")

    assert response.status_code == 200 and response.json() == {"status": "ok", "environment": "ci"}


def test_ready_when_the_database_answers_and_the_token_file_reads(settings):
    response = TestClient(build_master_app(settings, FakeDatabase())).get("/api/health/ready")

    assert response.status_code == 200
    assert response.json() == {"status": "ready", "checks": {"database": "ok", "google_token_file": "ok"}}


def test_not_ready_names_each_failing_check(settings):
    settings.google_token_file.unlink()

    response = TestClient(build_master_app(settings, FakeDatabase(reachable=False))).get("/api/health/ready")

    assert response.status_code == 503
    assert response.json()["checks"] == {"database": "unavailable", "google_token_file": "unreadable"}


def test_unknown_route_uses_the_error_envelope(settings):
    response = TestClient(build_master_app(settings, FakeDatabase())).get("/api/nothing")

    assert response.status_code == 404
    assert response.json() == {"success": False, "error": "NOT_FOUND", "message": "Not Found", "status": 404}


def test_unexpected_error_is_a_generic_500_without_internal_details(settings):
    app = build_master_app(settings, FakeDatabase())

    def broken():
        raise RuntimeError("internal detail that must not leak")

    app.add_api_route("/api/broken", broken)
    response = TestClient(app, raise_server_exceptions=False).get("/api/broken")

    assert response.status_code == 500 and response.json()["error"] == "INTERNAL_ERROR"
    assert "internal detail" not in response.text


def test_shutdown_closes_the_database_pool(settings):
    database = FakeDatabase()

    with TestClient(build_master_app(settings, database)):  # entering and leaving runs startup and shutdown
        assert not database.closed

    assert database.closed
