"""Sync cursors per source, account and scope (app.ingestion_checkpoints after migration 0029, SNX-71).

Integration: needs SOLNEXUS_TEST_DATABASE_URL. Gmail keeps one mailbox-wide cursor; Google Calendar keeps one sync
token per calendar, because a token issued for one calendar means nothing for another. Each test uses its own account
and removes its rows afterwards (this table is not append-only).
"""

from __future__ import annotations

import uuid

import pytest
from psycopg2 import errors

from services.checkpoints import Checkpoint, load_checkpoint, save_checkpoint


@pytest.fixture
def account(db) -> str:
    address = f"sales-{uuid.uuid4().hex[:10]}@soltech.example.test"
    yield address
    db.rollback()
    with db.cursor() as cur:
        cur.execute("DELETE FROM app.ingestion_checkpoints WHERE source_account_id = %s", (address,))
    db.commit()


def save(db, checkpoint: Checkpoint) -> None:
    with db.cursor() as cur:
        save_checkpoint(cur, checkpoint)
    db.commit()


def test_each_calendar_keeps_its_own_sync_token_beside_the_mailbox_cursor(db, account):
    save(db, Checkpoint("gmail", account, "history-100"))
    save(db, Checkpoint("google_calendar", account, "sync-token-primary", source_scope="primary"))
    save(db, Checkpoint("google_calendar", account, "sync-token-bookings", source_scope="bookings@group.example.test"))

    assert load_checkpoint(db, "gmail", account) == "history-100"
    assert load_checkpoint(db, "google_calendar", account, "primary") == "sync-token-primary"
    assert load_checkpoint(db, "google_calendar", account, "bookings@group.example.test") == "sync-token-bookings"


def test_saving_again_moves_only_that_calendars_cursor(db, account):
    save(db, Checkpoint("google_calendar", account, "token-1", source_scope="primary"))
    save(db, Checkpoint("google_calendar", account, "token-2", source_scope="other"))

    save(db, Checkpoint("google_calendar", account, "token-3", source_scope="primary"))

    assert load_checkpoint(db, "google_calendar", account, "primary") == "token-3"
    assert load_checkpoint(db, "google_calendar", account, "other") == "token-2"


def test_a_calendar_never_synced_has_no_cursor(db, account):
    assert load_checkpoint(db, "google_calendar", account, "primary") is None


@pytest.mark.parametrize(
    ("checkpoint", "constraint"),
    [
        (Checkpoint("google_calendar", "x@soltech.example.test", "t"), "ingestion_checkpoints_scope_check"),
        (
            Checkpoint("gmail", "x@soltech.example.test", "h", source_scope="primary"),
            "ingestion_checkpoints_scope_check",
        ),
        (Checkpoint("facebook", "x@soltech.example.test", "c"), "ingestion_checkpoints_source_channel_check"),
    ],
    ids=["calendar-without-a-calendar", "gmail-with-a-scope", "unknown-channel"],
)
def test_cursors_must_say_what_they_cover(db, checkpoint, constraint):
    with pytest.raises(errors.CheckViolation) as exc_info:
        save(db, checkpoint)
    db.rollback()

    assert exc_info.value.diag.constraint_name == constraint
