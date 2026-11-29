"""Airflow's scan-API client against a fake master: start/adopt, polling, and the retry-or-operator decision.

No network and no Airflow: a scripted session stands in for the master and a fake clock stands in for waiting.
The real master behind real HTTP is covered by the Google Workspace contract tests.
"""

from __future__ import annotations

from typing import Any

import pytest
import requests

from solnexus_ingest.master_scans import MasterScanClient, MasterScanSettings, ScanNeedsOperator, ScanRetryLater

SCAN_ID = "6f1c1a2e-1111-4a5b-9c3d-000000000001"
TOKEN = "airflow-test-master-token"


def scan(status: str, **changes: Any) -> dict[str, Any]:
    return {"scan_id": SCAN_ID, "status": status, "mode": None, "counts": {}, "retryable": None, **changes}


class FakeResponse:
    def __init__(self, status_code: int, body: Any = None) -> None:
        self.status_code = status_code
        self._body = body

    def json(self) -> Any:
        if self._body is None:
            raise ValueError("not JSON")
        return self._body


def ok(data: dict[str, Any], status_code: int = 200) -> FakeResponse:
    return FakeResponse(status_code, {"success": True, "data": data})


def error(status_code: int, code: str, message: str = "", **extra: Any) -> FakeResponse:
    return FakeResponse(
        status_code, {"success": False, "error": code, "message": message, "status": status_code, **extra}
    )


class FakeSession:
    """Answers POSTs and GETs from scripted queues and records what was sent. An Exception in a queue is raised."""

    def __init__(self, posts: list[Any], gets: list[Any] | None = None) -> None:
        self.headers: dict[str, str] = {}
        self.posts, self.gets = list(posts), list(gets or [])
        self.sent: list[tuple[str, str, Any]] = []

    def _answer(self, queue: list[Any]) -> FakeResponse:
        answer = queue.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    def post(self, url: str, json: Any, timeout: Any) -> FakeResponse:
        self.sent.append(("POST", url, json))
        return self._answer(self.posts)

    def get(self, url: str, timeout: Any) -> FakeResponse:
        self.sent.append(("GET", url, None))
        return self._answer(self.gets)


class FakeClock:
    """Time moves only when the client sleeps."""

    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds


def make_client(session: FakeSession, wait_timeout_seconds: float = 60) -> MasterScanClient:
    settings = MasterScanSettings(
        base_url="http://master.test",
        api_token=TOKEN,
        poll_interval_seconds=5,
        wait_timeout_seconds=wait_timeout_seconds,
    )
    clock = FakeClock()
    return MasterScanClient(settings, session=session, clock=clock, sleep=clock.sleep)


# --- settings ---


def test_settings_come_from_the_environment_without_a_trailing_slash():
    settings = MasterScanSettings.from_environ(
        {"GOOGLE_WORKSPACE_MASTER_URL": "http://master:8000/", "GOOGLE_WORKSPACE_MASTER_API_TOKEN": TOKEN}
    )

    assert (settings.base_url, settings.api_token) == ("http://master:8000", TOKEN)


def test_missing_settings_need_an_operator_and_are_all_named():
    with pytest.raises(ScanNeedsOperator, match="GOOGLE_WORKSPACE_MASTER_URL and GOOGLE_WORKSPACE_MASTER_API_TOKEN"):
        MasterScanSettings.from_environ({"GOOGLE_WORKSPACE_MASTER_API_TOKEN": "  "})


# --- the happy path ---


def test_a_scan_is_started_polled_and_returned_when_it_succeeds():
    done = scan("succeeded", mode="incremental", counts={"inserted": 3})
    session = FakeSession(posts=[ok(scan("queued"), 201)], gets=[ok(scan("running")), ok(done)])

    result = make_client(session).run_scan("gmail", requested_by="airflow:ingest_email:run-1")

    assert result == done
    assert session.sent[0] == (
        "POST",
        "http://master.test/api/scans",
        {"source": "gmail", "requested_by": "airflow:ingest_email:run-1"},
    )
    assert session.sent[1][1] == f"http://master.test/api/scans/{SCAN_ID}"
    assert session.headers["Authorization"] == f"Bearer {TOKEN}"


def test_a_retry_adopts_its_own_running_scan_and_keeps_polling():
    session = FakeSession(posts=[ok(scan("running"), 200)], gets=[ok(scan("succeeded", mode="full"))])

    assert make_client(session).run_scan("gmail", "airflow:ingest_email:run-1")["status"] == "succeeded"


# --- failed scans: the master's retryable flag decides ---


def test_a_failed_scan_the_master_calls_retryable_is_retried_later():
    failed = scan("failed", error_code="quota_exhausted", error_summary="daily quota used up", retryable=True)
    session = FakeSession(posts=[ok(scan("queued"), 201)], gets=[ok(failed)])

    with pytest.raises(ScanRetryLater, match="quota_exhausted: daily quota used up"):
        make_client(session).run_scan("gmail", "airflow:ingest_email:run-1")


def test_a_failed_scan_the_master_calls_not_retryable_needs_an_operator():
    failed = scan("failed", error_code="auth_required", error_summary="consent revoked", retryable=False)
    session = FakeSession(posts=[ok(scan("queued"), 201)], gets=[ok(failed)])

    with pytest.raises(ScanNeedsOperator, match="auth_required"):
        make_client(session).run_scan("gmail", "airflow:ingest_email:run-1")


# --- starting: error responses ---


@pytest.mark.parametrize(
    ("response", "expected"),
    [
        (error(409, "CONFLICT", active_scan_id="other-scan"), ScanRetryLater),
        (error(503, "UNAVAILABLE"), ScanRetryLater),
        (FakeResponse(502), ScanRetryLater),  # a proxy's non-JSON error page
        (requests.ConnectionError("connection refused to http://master.test"), ScanRetryLater),
        (requests.Timeout(), ScanRetryLater),
        (error(401, "UNAUTHORIZED"), ScanNeedsOperator),
        (error(501, "NOT_IMPLEMENTED", "google_calendar scans are not available yet"), ScanNeedsOperator),
        (error(422, "VALIDATION_FAILED"), ScanNeedsOperator),
    ],
)
def test_start_errors_are_sorted_into_retry_later_or_needs_operator(response, expected):
    with pytest.raises(expected):
        make_client(FakeSession(posts=[response])).start_scan("gmail", "airflow:ingest_email:run-1")


def test_a_conflict_names_the_scan_holding_the_account():
    session = FakeSession(posts=[error(409, "CONFLICT", active_scan_id="other-scan")])

    with pytest.raises(ScanRetryLater, match="other-scan"):
        make_client(session).start_scan("gmail", "airflow:ingest_email:run-1")


def test_a_rejected_token_says_which_settings_must_match_without_quoting_it():
    with pytest.raises(ScanNeedsOperator, match="MASTER_API_TOKEN") as raised:
        make_client(FakeSession(posts=[error(401, "UNAUTHORIZED")])).start_scan("gmail", "x")

    assert TOKEN not in str(raised.value)


def test_an_unreachable_master_is_reported_without_its_connection_details():
    session = FakeSession(posts=[requests.ConnectionError("HTTPConnectionPool(host='master.test') refused")])

    with pytest.raises(ScanRetryLater) as raised:
        make_client(session).start_scan("gmail", "x")

    assert str(raised.value) == "the master is unreachable (ConnectionError)"


# --- polling ---


def test_polling_rides_out_network_blips_and_master_restarts():
    session = FakeSession(
        posts=[ok(scan("queued"), 201)],
        gets=[requests.ConnectionError(), error(503, "UNAVAILABLE"), ok(scan("succeeded", mode="full"))],
    )

    assert make_client(session).run_scan("gmail", "x")["status"] == "succeeded"


@pytest.mark.parametrize("response", [error(401, "UNAUTHORIZED"), error(404, "NOT_FOUND")])
def test_polling_stops_on_answers_that_waiting_cannot_change(response):
    session = FakeSession(posts=[ok(scan("queued"), 201)], gets=[response])

    with pytest.raises(ScanNeedsOperator):
        make_client(session).run_scan("gmail", "x")


def test_a_scan_still_running_at_the_deadline_is_retried_later():
    # 60 s wait, 5 s between polls: 13 polls (t = 0, 5, ..., 60), then the deadline.
    session = FakeSession(posts=[ok(scan("queued"), 201)], gets=[ok(scan("running")) for _ in range(13)])

    with pytest.raises(ScanRetryLater, match="still running after 1 min; the retry adopts it"):
        make_client(session, wait_timeout_seconds=60).run_scan("gmail", "x")
    assert session.gets == []
