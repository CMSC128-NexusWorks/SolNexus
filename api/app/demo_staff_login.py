"""Give the demo's staff login a fixed password that survives `docker compose down` and `up` (SNX-67).

    python -m app.demo_staff_login        # the demo stack runs this as the one-shot `demo-staff-login` service

Reads the login from the environment, which Compose fills from .env:
- DEMO_STAFF_PASSWORD: the fixed password. Unset or empty means "do nothing": the login keeps whatever password it has,
  so the feature is opt-in and the bootstrap prompt still works without it.
- DEMO_STAFF_EMAIL: the login, staff@example.test unless set.

Because compose.demo.yaml starts this on every `up`, the login always ends up with the password from .env: created if
the database is new, restored if someone changed it with app.staff_account. An account that already matches is left
alone, so a restart does not sign the presenter out (app.auth.staff.ensure_staff_password).

A fixed password kept in a file is fine only for a made-up account on made-up data, so it refuses unless ALL hold:
- DEMO_TOOLS_ENABLED=true (only compose.demo.yaml sets it), like app.demo_history;
- the email is on the reserved `.test` domain (RFC 2606), so it can never be a real staff member's mailbox;
- the connected database is `solnexus_demo` (tests pass their own name).
Every config problem is reported at once, so one run shows everything to fix. The password is never printed.
"""

from __future__ import annotations

import os
import sys
from collections.abc import Callable, Mapping
from contextlib import AbstractContextManager

from sqlalchemy import Connection, text
from sqlalchemy.exc import OperationalError, ProgrammingError

from app.auth.staff import MIN_PASSWORD_LENGTH, ensure_staff_password

DEMO_DATABASE = "solnexus_demo"
DEFAULT_DEMO_STAFF_EMAIL = "staff@example.test"
# Opens one transaction and yields its connection: engine.begin in the CLI, the test database's in tests.
Begin = Callable[[], AbstractContextManager[Connection]]


def demo_login_config_errors(environ: Mapping[str, str], email: str, password: str) -> list[str]:
    """Every reason the environment may not set a fixed demo password, each with its fix. Empty means go ahead."""
    errors = []
    if environ.get("DEMO_TOOLS_ENABLED", "").strip().lower() != "true":
        errors.append(
            "DEMO_TOOLS_ENABLED is not true: a fixed password is only allowed in the demo stack "
            "(docker compose -f compose.yaml -f compose.mock.yaml -f compose.demo.yaml ...)"
        )
    if not email.lower().endswith(".test"):
        errors.append(
            "DEMO_STAFF_EMAIL must be on a .test domain (for example staff@example.test), so a fixed password can "
            "never open a real staff account"
        )
    if len(password) < MIN_PASSWORD_LENGTH:
        errors.append(f"DEMO_STAFF_PASSWORD must be at least {MIN_PASSWORD_LENGTH} characters, like any staff password")
    return errors


def apply_demo_staff_login(
    begin: Begin,
    environ: Mapping[str, str],
    allowed_database: str = DEMO_DATABASE,
) -> tuple[int, str]:
    """Do the work of main(); returns (exit code, message). Split out so tests can pass their environment and database."""
    password = environ.get("DEMO_STAFF_PASSWORD", "")
    email = environ.get("DEMO_STAFF_EMAIL", "").strip() or DEFAULT_DEMO_STAFF_EMAIL
    if not password:
        # Opt-in: without a configured password this service is a no-op, never an error that marks `up` as failed.
        return 0, f"DEMO_STAFF_PASSWORD is not set; {email} keeps its current password."

    errors = demo_login_config_errors(environ, email, password)
    if errors:
        return 1, "Demo staff login not set:\n" + "\n".join(f"- {error}" for error in errors)

    try:
        with begin() as conn:
            database = conn.execute(text("SELECT current_database()")).scalar_one()
            if database != allowed_database:
                return 1, (
                    f"Demo staff login not set:\n- connected to database {database!r}; the fixed demo password is "
                    f"only applied to {allowed_database!r}"
                )
            changed = ensure_staff_password(conn, email, password)
    except ValueError as error:
        # Covers a malformed email; the length was already checked above.
        return 1, f"Demo staff login not set:\n- {error}"
    except (OperationalError, ProgrammingError):
        # No solnexus_demo database yet, or not migrated: `up` ran before the first demo/bootstrap.sh. The driver's
        # message is not shown because it can echo the SQL and connection details.
        return 1, "Demo staff login not set:\n- the demo database is missing or not migrated; run demo/bootstrap.sh"
    if changed:
        return 0, f"Demo staff login {email} now uses the password from DEMO_STAFF_PASSWORD; its old sessions were signed out."
    return 0, f"Demo staff login {email} already uses the password from DEMO_STAFF_PASSWORD; nothing changed."


def main() -> int:
    # Imported here so a config error is reported even without a database configuration.
    from app.db import engine

    exit_code, message = apply_demo_staff_login(engine.begin, os.environ)
    print(message, file=sys.stderr if exit_code else sys.stdout)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
