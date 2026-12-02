"""The Google Workspace master's HTTP service: health, readiness and the scan API Airflow calls (SNX-70).

The master is the only part of SolNexus that talks to Google. Airflow asks it to run scans over HTTP instead of
importing its code, so the master is a long-running service with its own settings, database pool and health
checks. Its routes, apart from health, require Airflow's bearer token.

Scans run in the background (services.scan_runner); at startup the runner marks scans a previous process left
unfinished as interrupted, and at shutdown its thread pool stops.

Routes:
- GET /api/health        liveness: the process is up. No dependencies, so a database outage never restarts it.
- GET /api/health/ready  readiness: the database answers and the Google token file is readable. 503 otherwise,
                         naming the failing checks (never their secret details).
- /api/scans             start and poll scans, behind Airflow's bearer token (scan_api).

The OpenAPI document of these routes is the machine-readable contract, exported to
data-ingestion/google-workspace/contracts/master-api.openapi.json (export_openapi.py) and checked by a test.

Every error uses one envelope, {"success": false, "error": CODE, "message": ..., "status": N}, with no stack trace.
"""

from __future__ import annotations

import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Protocol

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

import scan_api
from master_database import DatabaseUnavailable, MasterDatabase
from master_settings import MasterSettings, load_master_settings_or_exit, problems_with_token_file
from services.scan_runner import CalendarScanConfig, GmailScanConfig, ScanRunner

log = logging.getLogger("google_workspace_master")

ERROR_CODE_BY_STATUS = {
    400: "BAD_REQUEST",
    401: "UNAUTHORIZED",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    409: "CONFLICT",
    422: "VALIDATION_FAILED",
    500: "INTERNAL_ERROR",
    501: "NOT_IMPLEMENTED",
    503: "UNAVAILABLE",
}


class ReachableDatabase(Protocol):
    """What the app needs from its database: tests pass a fake with the same two methods, no Postgres needed."""

    def check_reachable(self) -> None: ...

    def close(self) -> None: ...


class BackgroundScans(scan_api.ScanService, Protocol):
    """What the app needs from the scan runner: the scan routes' methods plus startup and shutdown."""

    def recover_interrupted_scans(self) -> int: ...

    def shutdown(self) -> None: ...


def error_envelope(status: int, message: str, headers: dict[str, str] | None = None) -> JSONResponse:
    """The master's error response. Never includes exception text or a stack trace."""
    code = ERROR_CODE_BY_STATUS.get(status, f"HTTP_{status}")
    return JSONResponse(
        status_code=status,
        content={"success": False, "error": code, "message": message, "status": status},
        headers=headers,
    )


def register_error_handlers(app: FastAPI) -> None:
    @app.exception_handler(StarletteHTTPException)
    async def http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        # Keep the exception's headers: a 401 must carry WWW-Authenticate (RFC 7235) so clients know how to
        # authenticate, and rebuilding the body is exactly where that header gets dropped.
        return error_envelope(exc.status_code, str(exc.detail), headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # A count, not FastAPI's detail list: the details can echo submitted values back.
        return error_envelope(422, f"request failed validation ({len(exc.errors())} problem(s))")

    @app.exception_handler(Exception)
    async def unexpected_error(_: Request, exc: Exception) -> JSONResponse:
        # The traceback goes to the log for debugging; the caller only learns that something failed.
        log.exception("Unhandled error in the master (%s)", type(exc).__name__)
        return error_envelope(500, "the master hit an unexpected error; see its log")


def build_master_app(settings: MasterSettings, database: ReachableDatabase, scans: BackgroundScans) -> FastAPI:
    """Build the app from validated settings, a database and a scan runner. Tests call this directly with fakes."""

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        try:
            scans.recover_interrupted_scans()
        except DatabaseUnavailable:
            # Postgres down at boot: start anyway (readiness reports it). The runner retries recovery before it
            # reads or starts any scan, so a dead process's leftover scans cannot block the account.
            log.warning("Could not check for interrupted scans at startup (database unavailable); will retry")
        yield
        # On shutdown: stop taking scan work, let running scans finish briefly and mark the rest interrupted (the
        # pool must still be open for that), then give pooled connections back to Postgres for good.
        scans.shutdown()
        database.close()

    app = FastAPI(
        title="SolNexus Google Workspace master",
        description="Reads Gmail and Google Calendar for SolTech and writes them to bronze. Called by Airflow.",
        # The scan API contract's version; bump it on any change Airflow would notice.
        version="1.0.0",
        docs_url="/api/docs",
        openapi_url="/api/openapi.json",
        redoc_url=None,
        lifespan=lifespan,
    )
    register_error_handlers(app)
    app.state.settings = settings
    app.state.database = database
    app.state.scans = scans
    app.include_router(scan_api.router)

    @app.get("/api/health")
    def liveness() -> dict[str, str]:
        """The process is up. Deliberately checks nothing else, so a database outage never gets it restarted."""
        return {"status": "ok", "environment": settings.environment}

    @app.get("/api/health/ready")
    def readiness() -> JSONResponse:
        """Whether the master can do its job right now: database reachable and Google token file readable."""
        checks = {"database": "ok", "google_token_file": "ok"}
        try:
            database.check_reachable()
        except DatabaseUnavailable:
            checks["database"] = "unavailable"
        if problems_with_token_file(settings.google_token_file):
            checks["google_token_file"] = "unreadable"
        ready = all(result == "ok" for result in checks.values())
        return JSONResponse(
            status_code=200 if ready else 503,
            content={"status": "ready" if ready else "not_ready", "checks": checks},
        )

    return app


def build_master_app_from_environment() -> FastAPI:
    """Uvicorn entry point (`uvicorn --factory master_app:build_master_app_from_environment`).

    Validates configuration first: on any invalid setting it prints the full report and exits with status 1 before
    the server starts listening.
    """
    settings = load_master_settings_or_exit(os.environ)
    logging.basicConfig(level=settings.log_level, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # Environment and where Google calls go; never the database URL or the token (MasterSettings hides them).
    log.info(
        "Google Workspace master starting (environment=%s, gmail=%s, calendar=%s, token endpoint=%s)",
        settings.environment,
        settings.gmail_api_root,
        settings.calendar_api_root,
        settings.token_uri,
    )
    database = MasterDatabase(settings.database_url, settings.database_pool_size)
    scans = ScanRunner(
        database,
        GmailScanConfig(
            token_file=settings.google_token_file,
            token_uri=settings.token_uri,
            api_root=settings.gmail_api_root,
            account=settings.google_account_email,
            label_id=settings.gmail_label_id,
            backfill_query=settings.gmail_backfill_query,
            internal_domains=settings.google_internal_domains,
            excluded_senders=settings.gmail_excluded_senders,
            include_label_id=settings.gmail_include_label_id,
        ),
        max_concurrent_scans=settings.max_concurrent_scans,
        calendar=CalendarScanConfig(
            token_file=settings.google_token_file,
            token_uri=settings.token_uri,
            api_root=settings.calendar_api_root,
            account=settings.google_account_email,
            calendar_id=settings.google_calendar_id,
            internal_domains=settings.google_internal_domains,
            backfill_days=settings.calendar_backfill_days,
        ),
    )
    return build_master_app(settings, database, scans)
