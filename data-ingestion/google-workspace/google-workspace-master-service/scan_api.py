"""The scan API Airflow calls: start a scan, then poll it until it finishes (SNX-70).

    POST /api/scans            start a scan (201), or adopt this requester's own active scan (200)
    GET  /api/scans/{scan_id}  one scan's status, counts and outcome
    GET  /api/scans            recent scans, newest first

Every route needs `Authorization: Bearer <MASTER_API_TOKEN>`; the token is compared in constant time, so response
timing reveals nothing about how much of a guess was right. Responses use the master's envelope:
{"success": true, "data": ...} or {"success": false, "error": CODE, "message": ..., "status": N}.

Retries without duplicates: Airflow sends requested_by = its run ID. If that same requester asks again while its
scan is still active (a task retry after a timeout, say), it gets that scan back with 200 instead of a 409, so it
resumes polling rather than failing or starting a second scan. Anyone else gets 409 with the active scan's ID.

Whether a failed scan is worth retrying is decided here, once, from its error_code (`retryable`), so Airflow does
not need its own copy of that rule. The scanned account's address is deliberately not returned.
"""

from __future__ import annotations

import hmac
from datetime import datetime
from typing import Annotated, Any, Literal, Protocol
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from master_database import DatabaseUnavailable
from services.scan_records import ActiveScanExists, ScanRecord, ScanStartContended
from services.scan_runner import ScanSourceNotImplemented

# Failed scans Airflow should retry later (the cause clears with time), versus those that need a person:
# revoked consent (auth_required), a policy or scope refusal (permission_denied), a wrong token file.
RETRYABLE_ERROR_CODES = frozenset({"quota_exhausted", "retries_exhausted", "interrupted", "internal_error"})


class ScanService(Protocol):
    """What the routes need from the scan runner (tests pass a fake)."""

    def start_scan(self, source: str, requested_by: str) -> ScanRecord: ...

    def get_scan(self, scan_id: str) -> ScanRecord | None: ...

    def list_recent_scans(self, source: str | None, limit: int) -> list[ScanRecord]: ...


class StartScanRequest(BaseModel):
    """Body of POST /api/scans. Unknown fields are refused, so a typo is a 422 rather than silently ignored."""

    model_config = ConfigDict(extra="forbid")

    source: Literal["gmail", "google_calendar"]
    # Who is asking, e.g. "airflow:ingest_email:<run_id>". Lets a retry adopt its own active scan.
    requested_by: str = Field(min_length=1, max_length=200)


class Scan(BaseModel):
    """A scan as the API returns it."""

    scan_id: str
    source: Literal["gmail", "google_calendar"]
    status: Literal["queued", "running", "succeeded", "failed"]
    requested_by: str
    mode: Literal["full", "incremental", "full_resync"] | None
    counts: dict[str, int]
    error_code: str | None
    error_summary: str | None
    # True: failed for a reason that clears with time, retry later. False: a person must act. None: not failed.
    retryable: bool | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class ScanEnvelope(BaseModel):
    success: Literal[True] = True
    data: Scan


class ScanListEnvelope(BaseModel):
    success: Literal[True] = True
    data: list[Scan]


def scan_from_record(record: ScanRecord) -> Scan:
    retryable = (record.error_code in RETRYABLE_ERROR_CODES) if record.status == "failed" else None
    return Scan(
        scan_id=record.scan_id,
        source=record.source,
        status=record.status,
        requested_by=record.requested_by,
        mode=record.mode,
        counts=record.counts,
        error_code=record.error_code,
        error_summary=record.error_summary,
        retryable=retryable,
        created_at=record.created_at,
        started_at=record.started_at,
        finished_at=record.finished_at,
    )


def require_api_token(request: Request, authorization: Annotated[str | None, Header()] = None) -> None:
    """The caller must present the master's API token as a bearer token. Constant-time comparison."""
    scheme, _, presented = (authorization or "").partition(" ")
    expected = request.app.state.settings.api_token
    if scheme.lower() != "bearer" or not hmac.compare_digest(presented.strip().encode(), expected.encode()):
        # The same answer for a missing and a wrong token: no hint about which it was.
        raise HTTPException(
            status_code=401, detail="a valid bearer token is required", headers={"WWW-Authenticate": "Bearer"}
        )


router = APIRouter(prefix="/api/scans", tags=["scans"], dependencies=[Depends(require_api_token)])


def scan_service(request: Request) -> ScanService:
    return request.app.state.scans


def envelope_error(status: int, code: str, message: str, **extra: Any) -> JSONResponse:
    """The error envelope with extra machine-readable fields (e.g. active_scan_id on a 409)."""
    return JSONResponse(
        status_code=status,
        content={"success": False, "error": code, "message": message, "status": status, **extra},
    )


@router.post(
    "",
    status_code=201,
    response_model=ScanEnvelope,
    responses={
        200: {"model": ScanEnvelope, "description": "This requester's own scan was already active; it is returned"},
        409: {"description": "Another requester's scan is active for this source (active_scan_id in the body)"},
        501: {"description": "This source is not configured on this master"},
        503: {"description": "The database is unavailable, or the start collided with a scan finishing; try again"},
    },
)
def start_scan(body: StartScanRequest, request: Request) -> Any:
    """Start a scan in the background and return it at once (status queued); poll GET /api/scans/{scan_id}."""
    scans = scan_service(request)
    try:
        record = scans.start_scan(body.source, body.requested_by)
    except ActiveScanExists as exc:
        if exc.existing.requested_by == body.requested_by:
            return JSONResponse(
                status_code=200, content=ScanEnvelope(data=scan_from_record(exc.existing)).model_dump(mode="json")
            )
        return envelope_error(
            409,
            "CONFLICT",
            f"a {exc.existing.source} scan is already {exc.existing.status}",
            active_scan_id=exc.existing.scan_id,
        )
    except ScanSourceNotImplemented as exc:
        return envelope_error(501, "NOT_IMPLEMENTED", str(exc))
    except ScanStartContended as exc:
        # Transient by nature: 503 tells Airflow to retry, where a 500 would read as a bug.
        return envelope_error(503, "UNAVAILABLE", str(exc))
    except DatabaseUnavailable:
        return envelope_error(503, "UNAVAILABLE", "the database is unavailable; try again later")
    return ScanEnvelope(data=scan_from_record(record))


@router.get("/{scan_id}", response_model=ScanEnvelope, responses={404: {"description": "No such scan"}})
def get_scan(scan_id: UUID, request: Request) -> Any:
    """One scan. A malformed ID is a 422; an unknown one a 404."""
    try:
        record = scan_service(request).get_scan(str(scan_id))
    except DatabaseUnavailable:
        return envelope_error(503, "UNAVAILABLE", "the database is unavailable; try again later")
    if record is None:
        raise HTTPException(status_code=404, detail="no scan with this ID")
    return ScanEnvelope(data=scan_from_record(record))


@router.get("", response_model=ScanListEnvelope)
def list_scans(
    request: Request,
    source: Literal["gmail", "google_calendar"] | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 20,
) -> Any:
    """Recent scans, newest first, optionally for one source."""
    try:
        records = scan_service(request).list_recent_scans(source, limit)
    except DatabaseUnavailable:
        return envelope_error(503, "UNAVAILABLE", "the database is unavailable; try again later")
    return ScanListEnvelope(data=[scan_from_record(record) for record in records])
