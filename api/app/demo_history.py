"""Replay the synthetic demo history: six months of SolTech staff actions, at their historical times (SNX-67, D6).

    python -m app.demo_history /demo/soltech_demo_history.json --actor-email staff@example.test

The demo dataset (demo/generate_soltech_demo.py) gives the mock Google six months of email and bookings, but the funnel
also needs what staff did in the dashboard: confirm a clinic's name, set "awaiting demo" or "proposal sent", close a
lead as won or lost. This replays those actions through the API's own write functions (app.leads.writes), passing each
action's historical time as `at`, so every invariant (evidence rules, close outcomes, audit rows, status events,
identity replay) is the production one and nothing is re-stamped afterwards (the audit tables are append-only).

Why it lives in the API package: it must call the real write functions, and the Backend CI job runs its tests. It is
not reachable over HTTP, and it refuses to run unless BOTH guards hold:
- DEMO_TOOLS_ENABLED=true in the environment (only compose.demo.yaml sets it), and
- the connected database is named `solnexus_demo` (tests pass their own name).
So it can never write synthetic history into the dev, mock or a real database.

Time: the mock moves the dataset forward by whole weeks (MOCK_TIME_SHIFT=whole_weeks). The replay measures that shift on
one reference message in bronze and moves every action by the same amount; a shift that is not whole weeks means the
history and the dataset do not belong together, and it stops.

Idempotent: each action writes `demo-action:<id> ...` as its audit reason; an action whose reason is already recorded is
skipped, so a rerun after a failure continues where it stopped. Output is counts and action ids only, never names or
addresses (NFR: no PII in logs).
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path

from sqlalchemy import Connection, text

from app.errors import ApiError
from app.leads import writes
from app.leads.models import Confirmation, InquiryClose, RowEdit
from app.leads.replay import process_batch

DEMO_DATABASE = "solnexus_demo"
# Opens one transaction and yields its connection: engine.begin in the CLI, a savepoint on the test connection in tests.
Begin = Callable[[], AbstractContextManager[Connection]]
WEEK = timedelta(days=7)


class DemoHistoryError(Exception):
    """The replay cannot go on; the message says why and what to do. Never contains personal data."""


@dataclass
class ReplaySummary:
    applied: int = 0
    skipped: int = 0
    replay_batches: int = 0
    shift_weeks: int = 0
    by_kind: dict[str, int] = field(default_factory=dict)


def check_guards(conn: Connection, environ: dict[str, str], allowed_database: str) -> None:
    """Both guards from the module docstring; refuses with the reason otherwise."""
    if environ.get("DEMO_TOOLS_ENABLED", "").strip().lower() != "true":
        raise DemoHistoryError("DEMO_TOOLS_ENABLED is not true; demo tools only run in the demo stack (compose.demo.yaml)")
    database = conn.execute(text("SELECT current_database()")).scalar_one()
    if database != allowed_database:
        raise DemoHistoryError(f"connected to database {database!r}; demo history is only written to {allowed_database!r}")


def measure_shift(conn: Connection, reference: dict[str, str]) -> timedelta:
    """How far the mock moved the dataset: the reference message's time in bronze minus its time in the history."""
    stored = conn.execute(
        text("""SELECT source_event_at FROM bronze.raw_messages
          WHERE source_channel = 'gmail' AND source_message_id = :id"""),
        {"id": reference["message_id"]},
    ).scalar()
    if stored is None:
        raise DemoHistoryError(
            f"reference message {reference['message_id']} is not in bronze; ingest Gmail from the demo mock first"
        )
    shift = stored - datetime.fromisoformat(reference["sent_at"])
    if shift < timedelta(0) or shift % WEEK:
        raise DemoHistoryError(
            f"bronze is shifted by {shift}, not a whole number of weeks: this history does not match the ingested "
            "dataset (regenerate both with demo/generate_soltech_demo.py)"
        )
    return shift


def already_applied(conn: Connection, action_id: str) -> bool:
    """Whether this action's audit trail exists (its reason starts with demo-action:<id>)."""
    prefix = f"demo-action:{action_id} %"
    return bool(
        conn.execute(
            text("""SELECT EXISTS (SELECT 1 FROM app.clinic_field_events WHERE reason LIKE :prefix)
              OR EXISTS (SELECT 1 FROM app.clinic_status_events WHERE reason LIKE :prefix)"""),
            {"prefix": prefix},
        ).scalar_one()
    )


def find_inquiry(conn: Connection, email: str, action_id: str) -> dict:
    """The lead's inquiry, by its source identity (each demo lead writes from its own address)."""
    row = conn.execute(
        text("""SELECT inquiry_id, version, state, confirmed_clinic_id FROM app.lead_inquiries
          WHERE source_channel = 'gmail' AND lower(external_participant_id) = lower(:email)
          ORDER BY created_at DESC LIMIT 1"""),
        {"email": email},
    ).mappings().first()
    if row is None:
        raise DemoHistoryError(f"{action_id}: the lead's inquiry is not in the database; were Gmail and Calendar ingested?")
    return dict(row)


def message_id(conn: Connection, source_message_id: str, action_id: str):
    found = conn.execute(
        text("SELECT raw_message_id FROM bronze.raw_messages WHERE source_channel = 'gmail' AND source_message_id = :id"),
        {"id": source_message_id},
    ).scalar()
    if found is None:
        raise DemoHistoryError(f"{action_id}: evidence message {source_message_id} is not in bronze")
    return found


def booking_version(conn: Connection, source_event_id: str, action_id: str):
    """The booking's newest stored version that names a clinic, as staff would pick in the dashboard."""
    found = conn.execute(
        text("""SELECT raw_calendar_event_id FROM bronze.raw_calendar_events
          WHERE source_event_id = :id AND nullif(btrim(parsed_payload->'calendly'->>'clinic_name'), '') IS NOT NULL
          ORDER BY source_updated_at DESC NULLS LAST, ingested_at DESC LIMIT 1"""),
        {"id": source_event_id},
    ).scalar()
    if found is None:
        raise DemoHistoryError(f"{action_id}: booking {source_event_id} is not in bronze")
    return found


def apply_action(conn: Connection, action: dict, lead: dict, actor: str, shift: timedelta) -> None:
    """One staff action through the real write function, at its (shifted) historical time."""
    at = datetime.fromisoformat(action["at"]) + shift
    reason = f"demo-action:{action['id']} {action['note']}"
    if action.get("reason_text"):
        reason += f": {action['reason_text']}"
    inquiry = find_inquiry(conn, lead["email"], action["id"])
    kind = action["kind"]
    if kind == "confirm":
        evidence = action["evidence"]
        body = Confirmation(
            version=inquiry["version"],
            clinic_name=action["clinic_name"],
            question_message_id=message_id(conn, evidence["question"], action["id"]) if "question" in evidence else None,
            reply_message_id=message_id(conn, evidence["reply"], action["id"]) if "reply" in evidence else None,
            booking_event_id=booking_version(conn, evidence["booking"], action["id"]) if "booking" in evidence else None,
            confirm_source_mapping=True,
            reason=reason,
        )
        writes.confirm(conn, str(inquiry["inquiry_id"]), body, actor, at=at)
    elif kind == "status":
        clinic_id = inquiry["confirmed_clinic_id"]
        if clinic_id is None:
            raise DemoHistoryError(f"{action['id']}: a status change before the lead's clinic was confirmed")
        version = conn.execute(
            text("SELECT version FROM app.clinics WHERE clinic_id = :id"), {"id": clinic_id}
        ).scalar_one()
        changes = {k: action[k] for k in ("status_code", "close_outcome", "lost_reason") if k in action}
        if "next_action_date" in action:
            # A date moves with the data by the same whole weeks, so "due Thursday" stays a Thursday.
            changes["next_action_date"] = date.fromisoformat(action["next_action_date"]) + timedelta(days=shift.days)
        writes.edit(conn, "clinic", str(clinic_id), RowEdit(version=version, reason=reason, **changes), actor, at=at)
    elif kind == "close_inquiry":
        body = InquiryClose(version=inquiry["version"], lost_reason=action["lost_reason"], reason=reason)
        writes.close_inquiry(conn, str(inquiry["inquiry_id"]), body, actor, at=at)
    else:
        raise DemoHistoryError(f"{action['id']}: unknown action kind {kind!r}")


def replay(
    begin: Begin,
    history: dict,
    actor_email: str,
    *,
    environ: dict[str, str] | None = None,
    allowed_database: str = DEMO_DATABASE,
) -> ReplaySummary:
    """Apply every action not yet applied, each in its own transaction (like one dashboard request), then finish the
    identity replay jobs the confirmations queued. Stops at the first failing action and says which one."""
    environ = dict(os.environ) if environ is None else environ
    summary = ReplaySummary()
    with begin() as conn:
        check_guards(conn, environ, allowed_database)
        if conn.execute(text("SELECT to_regclass('silver.leads')")).scalar() is None:
            raise DemoHistoryError("silver is not published yet; run the silver DAG once before replaying the history")
        actor = conn.execute(
            text("SELECT user_id FROM app.staff_users WHERE email = :email"), {"email": actor_email}
        ).scalar()
        if actor is None:
            raise DemoHistoryError("no staff account with that email; create it with python -m app.staff_account")
        shift = measure_shift(conn, history["clock_reference"])
    summary.shift_weeks = shift // WEEK
    for action in history["actions"]:
        with begin() as conn:
            if already_applied(conn, action["id"]):
                summary.skipped += 1
                continue
            try:
                apply_action(conn, action, history["leads"][action["lead"]], str(actor), shift)
            except ApiError as error:
                # The API's own refusal (evidence rules, versions): report its code, which carries no personal data.
                raise DemoHistoryError(f"{action['id']} ({action['kind']}) refused: {error.code}") from error
        summary.applied += 1
        summary.by_kind[action["kind"]] = summary.by_kind.get(action["kind"], 0) + 1
    # Confirmations link small histories immediately; anything larger waits in bounded replay jobs. Finish them now so
    # the next silver build sees every message on its clinic.
    while True:
        with begin() as conn:
            if not process_batch(conn):
                break
        summary.replay_batches += 1
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.demo_history", description=__doc__.splitlines()[0])
    parser.add_argument("history", type=Path, help="demo/soltech_demo_history.json (mounted at /demo in the demo stack)")
    parser.add_argument("--actor-email", required=True, help="the staff account the actions are recorded under")
    args = parser.parse_args(argv)
    # Imported here so --help works without a database configuration.
    from app.db import engine

    try:
        history = json.loads(args.history.read_text(encoding="utf-8"))
        summary = replay(engine.begin, history, args.actor_email.strip())
    except DemoHistoryError as error:
        print(f"Demo history not replayed: {error}", file=sys.stderr)
        return 1
    print(
        f"Demo history: {summary.applied} action(s) applied, {summary.skipped} already applied, "
        f"{summary.replay_batches} replay batch(es); dataset shifted by {summary.shift_weeks} week(s). "
        f"By kind: {json.dumps(summary.by_kind, sort_keys=True)}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
