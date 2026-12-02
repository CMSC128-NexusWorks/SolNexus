"""What the database already knows about one page of Gmail messages, for selection rules 1 and 2 (SNX-77).

Rules 1 (known_thread) and 2 (known_participant) ask, per message, "is this thread stored?" and "is this person
known?". Asked message by message that is two to four queries each (N+1); here the sync asks once per page:

- one query for which of the page's threads bronze already holds (raw_messages_thread_idx),
- one query for which of the page's external participants are known: an active staff-confirmed mapping, an open
  inquiry, or a clinic's stored email (clinics_email_lookup_idx) for this account.

A known person is only a reason to *include* a message. Linking it to a clinic still needs a staff-confirmed
identity (selection is not resolution; contract, Principles).
"""

from __future__ import annotations

from collections.abc import Iterable

from psycopg2.extensions import connection as Connection

from services.gmail_selection import KnownFacts

SOURCE_CHANNEL = "gmail"


def known_facts(conn: Connection, account: str, thread_ids: Iterable[str], participants: Iterable[str]) -> KnownFacts:
    """The page's known threads and known people, in two queries. Read-only; ends its own transaction."""
    threads = sorted({t for t in thread_ids if t})
    people = sorted({p for p in participants if p})
    known_threads: set[str] = set()
    known_people: set[str] = set()
    with conn.cursor() as cur:
        if threads:
            cur.execute(
                """
                SELECT DISTINCT source_thread_id FROM bronze.raw_messages
                WHERE source_channel = %s AND source_account_id = %s AND source_thread_id = ANY(%s)
                """,
                (SOURCE_CHANNEL, account, threads),
            )
            known_threads = {row[0] for row in cur.fetchall()}
        if people:
            cur.execute(
                """
                SELECT external_participant_id FROM app.clinic_source_identities
                WHERE source_channel = %(channel)s AND source_account_id = %(account)s
                  AND external_participant_id = ANY(%(people)s) AND revoked_at IS NULL
                UNION
                SELECT external_participant_id FROM app.lead_inquiries
                WHERE source_channel = %(channel)s AND source_account_id = %(account)s
                  AND external_participant_id = ANY(%(people)s) AND state = 'open'
                UNION
                -- The expression must stay lower(btrim(email)) to use clinics_email_lookup_idx (migration 0019).
                SELECT lower(btrim(email)) FROM app.clinics WHERE lower(btrim(email)) = ANY(%(people)s)
                """,
                {"channel": SOURCE_CHANNEL, "account": account, "people": people},
            )
            known_people = {row[0] for row in cur.fetchall()}
    conn.commit()  # end the read-only transaction; the page is written in its own
    return KnownFacts(threads=frozenset(known_threads), participants=frozenset(known_people))
