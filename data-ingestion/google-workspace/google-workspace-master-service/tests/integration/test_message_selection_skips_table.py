"""app.message_selection_skips enforces its rules in PostgreSQL itself (SNX-77, migration 0031).

Integration: needs SOLNEXUS_TEST_DATABASE_URL (a *_ingest_test database migrated to head). The table is append-only,
so each test uses its own account; refused statements run in a transaction that is rolled back.
"""

from __future__ import annotations

import uuid

import pytest
from psycopg2 import errors


@pytest.fixture
def account() -> str:
    return f"sales-{uuid.uuid4().hex[:10]}@soltech.example.test"


def skip(account: str, **changes) -> dict:
    """One content-free skip record, as the Gmail sync writes it."""
    record = {
        "source_account_id": account,
        "source_message_id": "msg-newsletter",
        "source_thread_id": "thr-newsletter",
        "rule_code": "automated",
        "rules_version": "v1",
        "job_run_id": "scan:test",
    }
    return {**record, **changes}


def insert(db, record: dict) -> int:
    """Insert as the sync will (ON CONFLICT DO NOTHING) and commit; returns how many rows were stored."""
    names = ", ".join(record)
    with db.cursor() as cur:
        cur.execute(
            f"""
            INSERT INTO app.message_selection_skips ({names}) VALUES ({", ".join(["%s"] * len(record))})
            ON CONFLICT ON CONSTRAINT message_selection_skips_decision_key DO NOTHING
            """,
            list(record.values()),
        )
        stored = cur.rowcount
    db.commit()
    return stored


def test_a_replayed_decision_adds_nothing_and_a_new_rules_version_adds_its_own(db, account):
    first = insert(db, skip(account))
    replay = insert(db, skip(account, job_run_id="scan:later"))
    new_version = insert(db, skip(account, rules_version="v2", rule_code="gmail_category"))

    assert (first, replay, new_version) == (1, 0, 1)


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE app.message_selection_skips SET rule_code = 'internal_only' WHERE source_account_id = %s",
        "DELETE FROM app.message_selection_skips WHERE source_account_id = %s",
        "TRUNCATE app.message_selection_skips",
    ],
)
def test_skip_records_cannot_be_changed_deleted_or_truncated(db, account, statement):
    insert(db, skip(account))

    with pytest.raises(errors.RestrictViolation, match="append-only"), db.cursor() as cur:
        cur.execute(statement, (account,) if "%s" in statement else None)
    db.rollback()


@pytest.mark.parametrize(
    ("changes", "constraint"),
    [
        ({"rule_code": "external_contact"}, "message_selection_skips_rule_code_check"),  # an including rule
        ({"source_channel": "google_calendar"}, "message_selection_skips_source_channel_check"),
        ({"rules_version": " "}, "message_selection_skips_ids_check"),
        ({"source_message_id": ""}, "message_selection_skips_ids_check"),
    ],
)
def test_malformed_skip_records_are_refused(db, account, changes, constraint):
    with pytest.raises(errors.CheckViolation) as exc_info:
        insert(db, skip(account, **changes))
    db.rollback()

    assert exc_info.value.diag.constraint_name == constraint


def test_a_mixed_case_account_is_refused(db):
    with pytest.raises(errors.CheckViolation) as exc_info:
        insert(db, skip(f"Sales-{uuid.uuid4().hex[:8]}@SolTech.example.test"))
    db.rollback()

    assert exc_info.value.diag.constraint_name == "message_selection_skips_account_canonical_check"


def test_the_table_has_no_column_for_content(db):
    # A guard on the contract: skip records carry IDs, the rule and its version, never addresses or text.
    with db.cursor() as cur:
        cur.execute(
            "SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = 'app' AND table_name = 'message_selection_skips'"
        )
        columns = {row[0] for row in cur.fetchall()}
    db.commit()

    assert columns == {
        "skip_id",
        "source_channel",
        "source_account_id",
        "source_message_id",
        "source_thread_id",
        "rule_code",
        "rules_version",
        "job_run_id",
        "decided_at",
    }
