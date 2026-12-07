"""Startup configuration for the Google Workspace master, validated before it accepts any request.

Settings come from environment variables only. Validation collects every problem at once (not just the first),
groups them by variable with a fix for each, prints an ASCII-only report and exits with status 1, so a
misconfigured deploy fails at boot with one readable message instead of failing later on a real mailbox.

Two rules are deliberately strict outside local, ci and dev ("fail closed"):
- Google's addresses must be https URLs on googleapis.com, so a production master can never be pointed at the
  mock Google server (or anywhere else) by a stray variable. Locally they may point at the mock over http.
- The API token Airflow presents must be at least 32 characters and not a placeholder from .env.example.

Secret values (the API token, the database password) are never echoed in the report.
"""

from __future__ import annotations

import json
import sys
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path
from typing import TextIO
from urllib.parse import urlsplit

# Where relaxed rules apply: running against the mock, plain http, placeholder tokens.
NON_PRODUCTION_ENVIRONMENTS = ("local", "ci", "dev")
ALLOWED_ENVIRONMENTS = (*NON_PRODUCTION_ENVIRONMENTS, "stage", "prod")
ALLOWED_LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")

# Google's real addresses, the defaults. Local runs and contract tests point them at the mock instead.
GOOGLE_GMAIL_API_ROOT = "https://gmail.googleapis.com/gmail/v1/users/me"
GOOGLE_CALENDAR_API_ROOT = "https://www.googleapis.com/calendar/v3"
GOOGLE_TOKEN_URI = "https://oauth2.googleapis.com/token"
# Outside local/ci/dev every Google address must be on this domain.
GOOGLE_API_DOMAIN = "googleapis.com"

MINIMUM_API_TOKEN_LENGTH = 32
# Pooled connections kept free of scans for API requests (polls, starts) and the readiness check.
API_CONNECTION_HEADROOM = 2
# Values that only ever mean "fill me in". Refused outside local/ci/dev even if long enough.
PLACEHOLDER_TOKEN_MARKERS = ("change-me", "changeme", "placeholder", "replace-me", "example", "not-a-real")
# Fields an authorized-user token file (the SNX-21 consent flow's output) must contain.
REQUIRED_TOKEN_FILE_KEYS = ("client_id", "client_secret", "refresh_token")


@dataclass(frozen=True)
class StartupProblem:
    """One thing that stops the master from starting: the variable, what is wrong, and how to fix it."""

    variable: str
    problem: str
    fix: str


@dataclass(frozen=True)
class MasterSettings:
    """Validated settings. Only built by collect_settings_or_problems, so every instance is known-good."""

    environment: str
    log_level: str
    # PostgreSQL URL for the bronze/app schemas the master writes (tables are owned by the API's migrations).
    # repr=False: it contains the database password and must never end up in a log line or traceback.
    database_url: str = field(repr=False)
    # Bearer token Airflow presents to the scan API. repr=False for the same reason.
    api_token: str = field(repr=False)
    # The authorized-user OAuth token file for the connected Google account (mounted read-only).
    google_token_file: Path
    # The Google account that token file must belong to, lowercase. Every scan checks the mailbox it reaches is
    # this one, so a wrong token file mounted by mistake fails the scan instead of ingesting someone else's mail.
    google_account_email: str
    gmail_api_root: str = GOOGLE_GMAIL_API_ROOT
    calendar_api_root: str = GOOGLE_CALENDAR_API_ROOT
    token_uri: str = GOOGLE_TOKEN_URI
    # Most database connections the master holds at once (scans plus API reads).
    database_pool_size: int = 5
    # Optional Gmail label that marks lead mail (e.g. applied by a Gmail filter); None reads the whole mailbox.
    gmail_label_id: str | None = None
    # Gmail search bounding a full sync (the first one, and any resync after a history gap).
    gmail_backfill_query: str | None = "newer_than:30d"
    # Scans that may run at the same time (one per source at most, by the database's own rule).
    max_concurrent_scans: int = 2
    # SolTech's own email domains (GOOGLE_INTERNAL_DOMAINS): calendar attendees there are not external. Required
    # outside local/ci/dev; there it defaults to the connected account's domain.
    google_internal_domains: frozenset[str] = frozenset()
    # Which calendar a calendar scan reads (GOOGLE_CALENDAR_ID): the connected account's own by default.
    google_calendar_id: str = "primary"
    # Days back that the first (and any recovery) full calendar sync reads (GOOGLE_CALENDAR_BACKFILL_DAYS).
    calendar_backfill_days: int = 90
    # Gmail selection (SNX-77): senders whose mail is never client communication (GMAIL_EXCLUDED_SENDERS), full
    # addresses or domains, lowercase; and a label ID staff apply to include anything (GMAIL_INCLUDE_LABEL_ID).
    gmail_excluded_senders: frozenset[str] = frozenset()
    gmail_include_label_id: str | None = None

    @property
    def is_production_like(self) -> bool:
        return self.environment not in NON_PRODUCTION_ENVIRONMENTS


def collect_settings_or_problems(environ: Mapping[str, str]) -> tuple[MasterSettings | None, list[StartupProblem]]:
    """Read and check every setting. Returns (settings, []) when valid, or (None, every problem found).

    Takes the environment as a plain mapping, not os.environ, so unit tests can pass a dict.
    """
    problems: list[StartupProblem] = []

    environment = environ.get("MASTER_ENVIRONMENT", "local").strip().lower()
    if environment not in ALLOWED_ENVIRONMENTS:
        problems.append(
            StartupProblem(
                "MASTER_ENVIRONMENT",
                f"got {ascii(environment)}; must be one of: {', '.join(ALLOWED_ENVIRONMENTS)}",
                "set MASTER_ENVIRONMENT to the environment this master runs in.",
            )
        )
    # Until the environment is known to be valid, apply the strict rules: failing closed is the safe default.
    production_like = environment not in NON_PRODUCTION_ENVIRONMENTS

    log_level = environ.get("MASTER_LOG_LEVEL", "INFO").strip().upper()
    if log_level not in ALLOWED_LOG_LEVELS:
        problems.append(
            StartupProblem(
                "MASTER_LOG_LEVEL",
                f"got {ascii(log_level)}; must be one of: {', '.join(ALLOWED_LOG_LEVELS)}",
                "set MASTER_LOG_LEVEL=INFO, or leave it unset.",
            )
        )

    database_url = environ.get("DATABASE_URL", "").strip()
    if urlsplit(database_url).scheme not in ("postgresql", "postgres"):
        problems.append(
            StartupProblem(
                "DATABASE_URL",
                "missing, or not a postgresql:// URL (value not shown: it contains a password)",
                "set DATABASE_URL=postgresql://user:password@host:5432/database for the SolNexus database.",
            )
        )

    api_token = environ.get("MASTER_API_TOKEN", "").strip()
    problems += problems_with_api_token(api_token, production_like)

    google_token_file = Path(environ.get("GOOGLE_TOKEN_FILE", "").strip() or "/run/secrets/google-token.json")
    problems += problems_with_token_file(google_token_file)

    gmail_api_root = environ.get("GOOGLE_GMAIL_API_ROOT", GOOGLE_GMAIL_API_ROOT).strip().rstrip("/")
    calendar_api_root = environ.get("GOOGLE_CALENDAR_API_ROOT", GOOGLE_CALENDAR_API_ROOT).strip().rstrip("/")
    token_uri = environ.get("GOOGLE_TOKEN_URI", GOOGLE_TOKEN_URI).strip()
    for variable, address in (
        ("GOOGLE_GMAIL_API_ROOT", gmail_api_root),
        ("GOOGLE_CALENDAR_API_ROOT", calendar_api_root),
        ("GOOGLE_TOKEN_URI", token_uri),
    ):
        problems += problems_with_google_address(variable, address, production_like)

    problems_before_sizes = len(problems)
    database_pool_size = read_int_in_range(environ, "MASTER_DB_POOL_SIZE", 5, 1, 50, problems)
    max_concurrent_scans = read_int_in_range(environ, "MASTER_MAX_CONCURRENT_SCANS", 2, 1, 4, problems)
    needed = max_concurrent_scans + API_CONNECTION_HEADROOM
    # Compared only when both are valid numbers: otherwise the range problem above already says what to fix.
    if len(problems) == problems_before_sizes and database_pool_size < needed:
        problems.append(
            StartupProblem(
                "MASTER_DB_POOL_SIZE",
                f"is {database_pool_size}, but each of the {max_concurrent_scans} concurrent scan(s) holds a "
                "connection for its whole run, leaving none for status polls and readiness",
                f"set MASTER_DB_POOL_SIZE to at least {needed} (MASTER_MAX_CONCURRENT_SCANS + "
                f"{API_CONNECTION_HEADROOM}), or lower MASTER_MAX_CONCURRENT_SCANS.",
            )
        )

    google_account_email = environ.get("GOOGLE_ACCOUNT_EMAIL", "").strip().lower()
    local_part, _, domain = google_account_email.partition("@")
    if not local_part or "." not in domain:
        problems.append(
            StartupProblem(
                "GOOGLE_ACCOUNT_EMAIL",
                f"got {ascii(google_account_email)}; not an email address",
                "set GOOGLE_ACCOUNT_EMAIL to the Google account the token file was consented for.",
            )
        )
    google_internal_domains = read_internal_domains(environ, google_account_email, production_like, problems)
    google_calendar_id = environ.get("GOOGLE_CALENDAR_ID", "").strip() or "primary"
    calendar_backfill_days = read_int_in_range(environ, "GOOGLE_CALENDAR_BACKFILL_DAYS", 90, 1, 3650, problems)

    # Empty strings (e.g. from Compose defaults) mean "not set", as the Airflow DAG treated them before.
    gmail_label_id = environ.get("GMAIL_LABEL_ID", "").strip() or None
    gmail_backfill_query = environ.get("GMAIL_BACKFILL_QUERY", "newer_than:30d").strip() or None
    gmail_excluded_senders = read_excluded_senders(environ, problems)
    gmail_include_label_id = environ.get("GMAIL_INCLUDE_LABEL_ID", "").strip() or None

    if problems:
        return None, problems
    return (
        MasterSettings(
            environment=environment,
            log_level=log_level,
            database_url=database_url,
            api_token=api_token,
            google_token_file=google_token_file,
            gmail_api_root=gmail_api_root,
            calendar_api_root=calendar_api_root,
            token_uri=token_uri,
            database_pool_size=database_pool_size,
            google_account_email=google_account_email,
            gmail_label_id=gmail_label_id,
            gmail_backfill_query=gmail_backfill_query,
            max_concurrent_scans=max_concurrent_scans,
            google_internal_domains=google_internal_domains,
            google_calendar_id=google_calendar_id,
            calendar_backfill_days=calendar_backfill_days,
            gmail_excluded_senders=gmail_excluded_senders,
            gmail_include_label_id=gmail_include_label_id,
        ),
        [],
    )


def read_internal_domains(
    environ: Mapping[str, str], account_email: str, production_like: bool, problems: list[StartupProblem]
) -> frozenset[str]:
    """GOOGLE_INTERNAL_DOMAINS: comma-separated domains, lowercase. Decides who counts as external on a calendar.

    Outside local/ci/dev it is required: guessing SolTech's domains in production could make staff look like
    prospects (every internal meeting ingested) or prospects look like staff (bookings dropped). Locally it defaults
    to the connected account's domain, which is right for the single-domain test accounts.
    """
    raw = environ.get("GOOGLE_INTERNAL_DOMAINS", "").strip()
    fix = "set GOOGLE_INTERNAL_DOMAINS to SolTech's email domain(s), comma-separated, e.g. soltech.example.test."
    if not raw:
        if production_like:
            problems.append(StartupProblem("GOOGLE_INTERNAL_DOMAINS", "missing", fix))
            return frozenset()
        return frozenset({account_email.rpartition("@")[2]}) if "@" in account_email else frozenset()
    domains = [part.strip().lower().lstrip("@") for part in raw.split(",")]
    bad = [d for d in domains if not d or "." not in d or "@" in d or " " in d]
    if bad:
        problems.append(StartupProblem("GOOGLE_INTERNAL_DOMAINS", f"{len(bad)} entr(y/ies) are not domain names", fix))
        return frozenset()
    return frozenset(domains)


def read_excluded_senders(environ: Mapping[str, str], problems: list[StartupProblem]) -> frozenset[str]:
    """GMAIL_EXCLUDED_SENDERS: comma-separated full addresses or domains whose mail is never client communication.

    Malformed entries are reported rather than silently ignored: an entry that matches nothing would let the very
    mail it was meant to exclude open "Clinic name unknown" inquiries.
    """
    raw = environ.get("GMAIL_EXCLUDED_SENDERS", "").strip()
    if not raw:
        return frozenset()
    entries = [part.strip().lower() for part in raw.split(",")]
    bad = [
        entry
        for entry in entries
        if not entry
        or " " in entry
        or entry.count("@") > 1
        or "." not in entry.rpartition("@")[2]
        or entry.startswith("@")
        or entry.endswith("@")
    ]
    if bad:
        problems.append(
            StartupProblem(
                "GMAIL_EXCLUDED_SENDERS",
                f"{len(bad)} entr(y/ies) are neither an address nor a domain",
                "list full addresses (billing@vendor.example.test) or domains (vendor.example.test), comma-separated.",
            )
        )
        return frozenset()
    return frozenset(entries)


def problems_with_api_token(token: str, production_like: bool) -> list[StartupProblem]:
    """The bearer token Airflow presents. Required everywhere; long and non-placeholder outside local/ci/dev."""
    fix = "set MASTER_API_TOKEN to a long random value (e.g. `openssl rand -hex 32`), the same one Airflow uses."
    if not token:
        return [StartupProblem("MASTER_API_TOKEN", "missing", fix)]
    if production_like:
        if len(token) < MINIMUM_API_TOKEN_LENGTH:
            return [StartupProblem("MASTER_API_TOKEN", f"shorter than {MINIMUM_API_TOKEN_LENGTH} characters", fix)]
        if any(marker in token.lower() for marker in PLACEHOLDER_TOKEN_MARKERS):
            return [StartupProblem("MASTER_API_TOKEN", "is a placeholder value (not shown)", fix)]
    return []


def problems_with_token_file(path: Path) -> list[StartupProblem]:
    """The OAuth token file must exist and look like an authorized-user file. Its contents are never shown."""
    fix = (
        "mount the authorized-user token file from the consent flow (api/spikes/README.md) and set "
        "GOOGLE_TOKEN_FILE to its path inside the container."
    )
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return [StartupProblem("GOOGLE_TOKEN_FILE", f"no file at {ascii(str(path))}", fix)]
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        return [StartupProblem("GOOGLE_TOKEN_FILE", f"cannot be read as JSON ({type(exc).__name__})", fix)]
    missing = [key for key in REQUIRED_TOKEN_FILE_KEYS if not (isinstance(data, dict) and data.get(key))]
    if missing:
        return [StartupProblem("GOOGLE_TOKEN_FILE", f"missing field(s): {', '.join(missing)}", fix)]
    return []


def problems_with_google_address(variable: str, address: str, production_like: bool) -> list[StartupProblem]:
    """A Google address: any http(s) URL locally (e.g. the mock); https on googleapis.com everywhere else."""
    parts = urlsplit(address)
    if parts.scheme not in ("http", "https") or not parts.hostname:
        return [
            StartupProblem(variable, f"got {ascii(address)}; not an http(s) URL", f"unset {variable} to use Google's.")
        ]
    if production_like:
        host = parts.hostname
        on_google = host == GOOGLE_API_DOMAIN or host.endswith("." + GOOGLE_API_DOMAIN)
        if parts.scheme != "https" or not on_google:
            return [
                StartupProblem(
                    variable,
                    f"got {ascii(address)}; outside local/ci/dev it must be an https URL on {GOOGLE_API_DOMAIN}",
                    f"unset {variable} to use Google's. Only local, ci and dev may point at the mock Google server.",
                )
            ]
    return []


def read_int_in_range(
    environ: Mapping[str, str], variable: str, default: int, lowest: int, highest: int, problems: list[StartupProblem]
) -> int:
    """An integer setting within bounds; a bad value is recorded (validation goes on) and the default returned."""
    raw = environ.get(variable, str(default)).strip()
    try:
        value = int(raw)
    except ValueError:
        value = None
    if value is None or not lowest <= value <= highest:
        problems.append(
            StartupProblem(
                variable,
                f"got {ascii(raw)}; must be a whole number from {lowest} to {highest}",
                f"set {variable} within range, or leave it unset for {default}.",
            )
        )
        return default
    return value


def format_startup_report(problems: list[StartupProblem]) -> str:
    """The ASCII-only startup error report, grouped by variable, with a fix under each problem."""
    lines = [
        f"Google Workspace master: configuration is invalid ({len(problems)} problem(s)). Nothing was started.",
        "",
    ]
    by_variable: dict[str, list[StartupProblem]] = {}
    for problem in problems:
        by_variable.setdefault(problem.variable, []).append(problem)
    for variable, variable_problems in by_variable.items():
        lines.append(variable)
        for problem in variable_problems:
            lines.append(f"  - {problem.problem}")
            lines.append(f"    fix: {problem.fix}")
    return "\n".join(lines) + "\n"


def load_master_settings_or_exit(environ: Mapping[str, str], stderr: TextIO = sys.stderr) -> MasterSettings:
    """Settings for startup: valid settings, or the full report on stderr and exit status 1 (before the port opens)."""
    settings, problems = collect_settings_or_problems(environ)
    if settings is None:
        stderr.write(format_startup_report(problems))
        sys.exit(1)
    return settings
