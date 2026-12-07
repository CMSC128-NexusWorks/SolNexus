"""Known threads and known people for one page of Gmail messages (services.selection_lookup, SNX-77).

Integration: needs SOLNEXUS_TEST_DATABASE_URL. Each test uses its own account and people (bronze and the audit
tables cannot be cleaned up), so facts from other tests never leak in.
"""

from __future__ import annotations

import uuid

import pytest

from services.selection_lookup import known_facts
from tests.integration.conftest import STAFF_USER_ID


@pytest.fixture
def tag() -> str:
    return uuid.uuid4().hex[:10]


def run(db, sql: str, *params):
    with db.cursor() as cur:
        cur.execute(sql, params)
        rows = cur.fetchall() if cur.description else []
    db.commit()
    return rows


def store_message(db, account: str, thread: str, participant: str) -> str:
    return run(
        db,
        """
        INSERT INTO bronze.raw_messages (source_channel, source_account_id, source_message_id, source_thread_id,
                                         direction, external_participant_id, raw_payload_bytes)
        VALUES ('gmail', %s, %s, %s, 'inbound', %s, 'Subject: hi') RETURNING raw_message_id
        """,
        account,
        f"msg-{uuid.uuid4().hex[:8]}",
        thread,
        participant,
    )[0][0]


def a_clinic(db, email: str | None = None) -> str:
    return run(
        db,
        "INSERT INTO app.clinics (clinic_name, origin, email) VALUES ('Bright Smile Dental', 'manual', %s) "
        "RETURNING clinic_id",
        email,
    )[0][0]


def test_threads_with_a_stored_message_are_known(db, tag):
    account = f"sales-{tag}@soltech.example.test"
    store_message(db, account, f"thr-stored-{tag}", f"owner-{tag}@clinic.example.test")

    facts = known_facts(db, account, [f"thr-stored-{tag}", f"thr-new-{tag}"], [])

    assert facts.threads == frozenset({f"thr-stored-{tag}"})


def test_another_accounts_thread_is_not_known(db, tag):
    store_message(db, f"other-{tag}@soltech.example.test", f"thr-{tag}", f"owner-{tag}@clinic.example.test")

    assert known_facts(db, f"sales-{tag}@soltech.example.test", [f"thr-{tag}"], []).threads == frozenset()


def test_people_are_known_by_mapping_open_inquiry_or_clinic_email(db, tag):
    account = f"sales-{tag}@soltech.example.test"
    mapped, inquiring, emailed, stranger = (
        f"{who}-{tag}@clinic.example.test" for who in ("mapped", "ask", "mail", "new")
    )
    run(
        db,
        """
        INSERT INTO app.clinic_source_identities
            (source_channel, source_account_id, external_participant_id, clinic_id, confirmed_by)
        VALUES ('gmail', %s, %s, %s, %s) RETURNING mapping_id
        """,
        account,
        mapped,
        a_clinic(db),
        STAFF_USER_ID,
    )
    origin = store_message(db, account, f"thr-ask-{tag}", inquiring)
    run(
        db,
        """
        INSERT INTO app.lead_inquiries
            (source_channel, source_account_id, external_participant_id, origin_raw_message_id)
        VALUES ('gmail', %s, %s, %s) RETURNING inquiry_id
        """,
        account,
        inquiring,
        origin,
    )
    a_clinic(db, email=f"  {emailed.upper()} ")  # stored loosely; compared the way the email index is built

    facts = known_facts(db, account, [], [mapped, inquiring, emailed, stranger])

    assert facts.participants == frozenset({mapped, inquiring, emailed})


def test_revoked_mappings_and_closed_inquiries_do_not_make_a_person_known(db, tag):
    account = f"sales-{tag}@soltech.example.test"
    revoked, closed = f"revoked-{tag}@clinic.example.test", f"closed-{tag}@clinic.example.test"
    run(
        db,
        """
        INSERT INTO app.clinic_source_identities
            (source_channel, source_account_id, external_participant_id, clinic_id, confirmed_by,
             revoked_at, revoked_by)
        VALUES ('gmail', %s, %s, %s, %s, now(), %s) RETURNING mapping_id
        """,
        account,
        revoked,
        a_clinic(db),
        STAFF_USER_ID,
        STAFF_USER_ID,
    )
    origin = store_message(db, account, f"thr-closed-{tag}", closed)
    run(
        db,
        """
        INSERT INTO app.lead_inquiries (source_channel, source_account_id, external_participant_id,
                                        origin_raw_message_id, state, closed_at)
        VALUES ('gmail', %s, %s, %s, 'closed', now()) RETURNING inquiry_id
        """,
        account,
        closed,
        origin,
    )

    assert known_facts(db, account, [], [revoked, closed]).participants == frozenset()


class CountingConnection:
    """The real connection, counting every statement its cursors execute (psycopg2's own cursor is read-only)."""

    def __init__(self, conn):
        self._conn = conn
        self.statements: list[str] = []

    def cursor(self):
        counter, real = self, self._conn.cursor()

        class Cursor:
            def __enter__(self):
                return self

            def __exit__(self, *exc):
                real.close()

            def execute(self, sql, params=None):
                counter.statements.append(sql)
                return real.execute(sql, params)

            def fetchall(self):
                return real.fetchall()

        return Cursor()

    def commit(self):
        self._conn.commit()


def test_a_whole_page_costs_two_queries_not_one_per_message(db, tag):
    counting = CountingConnection(db)
    threads = [f"thr-{tag}-{n}" for n in range(50)]
    people = [f"p{n}-{tag}@clinic.example.test" for n in range(50)]

    known_facts(counting, f"sales-{tag}@soltech.example.test", threads, people)

    assert len(counting.statements) == 2  # 50 messages: one thread query and one people query


def test_an_empty_page_has_no_known_facts(db, tag):
    facts = known_facts(db, f"sales-{tag}@soltech.example.test", [], [])

    assert facts.threads == frozenset() and facts.participants == frozenset()
