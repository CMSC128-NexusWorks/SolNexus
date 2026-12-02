"""Airflow's client for the Google Workspace master's scan API (SNX-70).

The master owns everything about Google: credentials, cursors, parsing and bronze writes. Airflow only asks it to
scan and waits for the outcome, the way the API contract describes it
(data-ingestion/google-workspace/contracts/master-api.openapi.json):

    POST /api/scans            -> 201 a new queued scan, or 200 this requester's own scan that is still active
    GET  /api/scans/{scan_id}  -> poll until status is succeeded or failed

Every failure ends up as one of two exceptions, so the DAG has a single decision to make:

* ScanRetryLater: the cause clears with time (used-up quota, the master or its database briefly down, another
  scan still active). The task's normal retries handle it.
* ScanNeedsOperator: retrying cannot help (revoked consent, a rejected API token, a wrong account). The DAG fails
  at once instead of burning retries, and the message tells the operator what to fix.

Whether a failed scan is worth retrying is the master's decision (its `retryable` flag), not repeated here.

Retries never start duplicate scans: requested_by is the Airflow run ID, so a retried task that finds its own
scan still running adopts it (200) and resumes polling. Messages carry codes and the master's already-redacted
summaries, never the API token, addresses or message content, because they reach app.pipeline_runs and the
dashboard.
"""

from __future__ import annotations

import logging
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import requests

log = logging.getLogger(__name__)

TERMINAL_STATUSES = frozenset({"succeeded", "failed"})


class ScanRetryLater(Exception):
    """The scan did not succeed for a reason that clears with time; retry the task later."""


class ScanNeedsOperator(Exception):
    """The scan cannot succeed until a person acts; retrying will not help."""


@dataclass(frozen=True)
class MasterScanSettings:
    """Where the master is and how long to wait for it.

    wait_timeout_seconds stays below the task's execution_timeout, so a slow scan ends as a clear
    ScanRetryLater (whose retry adopts the still-running scan) rather than as Airflow killing the task.
    """

    base_url: str
    api_token: str
    poll_interval_seconds: float = 5.0
    wait_timeout_seconds: float = 25 * 60
    # (connect, read) seconds per HTTP request. Starting and reading a scan are quick; the scan itself runs
    # in the master's background.
    request_timeout: tuple[float, float] = (5.0, 30.0)

    @classmethod
    def from_environ(cls, environ: Mapping[str, str]) -> MasterScanSettings:
        """Read the master's address and token. Missing values are an operator problem, not a transient one."""
        base_url = (environ.get("GOOGLE_WORKSPACE_MASTER_URL") or "").strip().rstrip("/")
        api_token = (environ.get("GOOGLE_WORKSPACE_MASTER_API_TOKEN") or "").strip()
        missing = [
            name
            for name, value in (
                ("GOOGLE_WORKSPACE_MASTER_URL", base_url),
                ("GOOGLE_WORKSPACE_MASTER_API_TOKEN", api_token),
            )
            if not value
        ]
        if missing:
            raise ScanNeedsOperator(f"set {' and '.join(missing)} for Airflow (see .env.example)")
        return cls(base_url=base_url, api_token=api_token)


class MasterScanClient:
    """Start a scan on the master and wait until it finishes.

    session, clock and sleep are injectable so the tests run with a fake HTTP session and no real waiting.
    """

    def __init__(
        self,
        settings: MasterScanSettings,
        session: requests.Session | None = None,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._settings = settings
        self._session = session or requests.Session()
        self._session.headers["Authorization"] = f"Bearer {settings.api_token}"
        self._clock = clock
        self._sleep = sleep

    def run_scan(self, source: str, requested_by: str) -> dict[str, Any]:
        """Start (or adopt) a scan, wait for it, and return it if it succeeded. Raises otherwise."""
        scan = self.start_scan(source, requested_by)
        log.info("master scan %s is %s", scan["scan_id"], scan["status"])
        finished = self.wait_for_scan(scan["scan_id"])
        if finished["status"] == "succeeded":
            return finished
        reason = f"{finished.get('error_code')}: {finished.get('error_summary')}"
        if finished.get("retryable"):
            raise ScanRetryLater(f"scan {finished['scan_id']} failed, retry later ({reason})")
        raise ScanNeedsOperator(f"scan {finished['scan_id']} failed and needs operator action ({reason})")

    def start_scan(self, source: str, requested_by: str) -> dict[str, Any]:
        """POST /api/scans. 201 starts a scan; 200 hands back this requester's own active scan."""
        try:
            response = self._session.post(
                f"{self._settings.base_url}/api/scans",
                json={"source": source, "requested_by": requested_by},
                timeout=self._settings.request_timeout,
            )
        except requests.RequestException as exc:
            # Exception class only: its text can include the full URL and connection details.
            raise ScanRetryLater(f"the master is unreachable ({type(exc).__name__})") from exc
        if response.status_code in (200, 201):
            return response.json()["data"]
        if response.status_code == 409:
            # Someone else's scan (a manual one, or one left running by an earlier, killed task) holds the
            # account. It finishes on its own; the next try can start.
            active = _error_body(response).get("active_scan_id")
            raise ScanRetryLater(f"another scan is still active on the master (scan {active})")
        raise self._unexpected(response, "starting a scan")

    def wait_for_scan(self, scan_id: str) -> dict[str, Any]:
        """Poll GET /api/scans/{scan_id} until the scan succeeds or fails, or the wait times out.

        A failed poll (network blip, master restarting, database briefly down) does not fail the task: the scan
        keeps running in the master, so polling just continues until the deadline.
        """
        deadline = self._clock() + self._settings.wait_timeout_seconds
        url = f"{self._settings.base_url}/api/scans/{scan_id}"
        while True:
            try:
                response = self._session.get(url, timeout=self._settings.request_timeout)
            except requests.RequestException as exc:
                log.warning("polling scan %s failed (%s); still waiting", scan_id, type(exc).__name__)
            else:
                if response.status_code == 200:
                    scan = response.json()["data"]
                    if scan["status"] in TERMINAL_STATUSES:
                        return scan
                elif response.status_code >= 500:
                    log.warning("polling scan %s returned %s; still waiting", scan_id, response.status_code)
                else:
                    # 401 (token rejected) or 404 (the scan is gone: Airflow and the master disagree about the
                    # database) will not change by waiting.
                    raise self._unexpected(response, f"polling scan {scan_id}")
            if self._clock() >= deadline:
                minutes = round(self._settings.wait_timeout_seconds / 60)
                raise ScanRetryLater(
                    f"scan {scan_id} was still running after {minutes} min; the retry adopts it and keeps waiting"
                )
            self._sleep(self._settings.poll_interval_seconds)

    @staticmethod
    def _unexpected(response: requests.Response, doing: str) -> Exception:
        """Map an error response to retry-later (5xx except 501) or needs-operator (everything else)."""
        body = _error_body(response)
        detail = f"{response.status_code} {body.get('error', '')}".strip()
        # 503 (the master's database is down) and other 5xx pass. 501 is a 5xx too, but it stays true until the
        # source is implemented, so retrying it only delays the real message.
        if response.status_code >= 500 and response.status_code != 501:
            return ScanRetryLater(f"the master failed while {doing} ({detail})")
        if response.status_code == 401:
            return ScanNeedsOperator(
                f"the master rejected Airflow's token while {doing}; GOOGLE_WORKSPACE_MASTER_API_TOKEN must match "
                "the master's MASTER_API_TOKEN"
            )
        return ScanNeedsOperator(f"the master refused {doing} ({detail}): {body.get('message', '')}".rstrip(": "))


def _error_body(response: requests.Response) -> dict[str, Any]:
    """The master's error envelope, or {} when the body is not JSON (e.g. a proxy's HTML error page)."""
    try:
        body = response.json()
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}
