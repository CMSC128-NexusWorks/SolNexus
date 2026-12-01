"""Connector checkpoints: the cursor each source resumes from, in app.ingestion_checkpoints.

One row per (source_channel, source_account_id, source_scope). The cursor is opaque here: Gmail stores one
historyId per mailbox (scope ''), Calendar one sync token per calendar (scope = the calendar ID, because a token
issued for one calendar means nothing for another; migration 0029). Callers decide WHEN to save it; the rule every
connector follows is to save it in the same transaction as the last page it covers, so a crash can never move the
cursor past data that was not stored (see message_store.store_page).
"""

from __future__ import annotations

from dataclasses import dataclass

from psycopg2.extensions import connection as Connection
from psycopg2.extensions import cursor as Cursor


@dataclass(frozen=True)
class Checkpoint:
    source_channel: str
    source_account_id: str
    cursor_value: str
    # '' for Gmail (mailbox-wide); the calendar ID for Google Calendar. The database enforces which is which.
    source_scope: str = ""


def save_checkpoint(cur: Cursor, checkpoint: Checkpoint) -> None:
    cur.execute(
        """
        INSERT INTO app.ingestion_checkpoints (source_channel, source_account_id, source_scope, cursor_value)
        VALUES (%s, %s, %s, %s)
        ON CONFLICT (source_channel, source_account_id, source_scope) DO UPDATE SET cursor_value = EXCLUDED.cursor_value
        """,
        (checkpoint.source_channel, checkpoint.source_account_id, checkpoint.source_scope, checkpoint.cursor_value),
    )


def load_checkpoint(
    conn: Connection, source_channel: str, source_account_id: str, source_scope: str = ""
) -> str | None:
    """The saved cursor, or None when this (channel, account, scope) has never completed a sync."""
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT cursor_value FROM app.ingestion_checkpoints
            WHERE source_channel = %s AND source_account_id = %s AND source_scope = %s
            """,
            (source_channel, source_account_id, source_scope),
        )
        row = cur.fetchone()
    conn.commit()  # end the read-only transaction so the connection does not sit "idle in transaction"
    return row[0] if row else None
