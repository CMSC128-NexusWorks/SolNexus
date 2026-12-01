"""What the database knows about one source identity: staff-confirmed mappings and candidate clinics.

Shared by the message store and the calendar store (SNX-72). A calendar booking resolves through the **Gmail**
identity key of the same Google account (docs/contracts/phase1-identity-v1.md, Calendar events), so both stores
ask the same questions about the same (channel, account, participant) key.
"""

from __future__ import annotations

from typing import Any

from psycopg2.extensions import cursor as Cursor


def active_mappings(
    cur: Cursor, source_channel: str, source_account_id: str, participant: str | None
) -> list[tuple[Any, Any]]:
    """(mapping_id, clinic_id) of unrevoked staff confirmations for this exact source identity key."""
    if participant is None:
        return []
    cur.execute(
        """
        SELECT mapping_id, clinic_id FROM app.clinic_source_identities
        WHERE source_channel = %s AND source_account_id = %s AND external_participant_id = %s
          AND revoked_at IS NULL
        """,
        (source_channel, source_account_id, participant),
    )
    return cur.fetchall()


def candidate_clinics(cur: Cursor, participant: str | None) -> list[Any]:
    """Clinics whose stored email equals the participant: candidate evidence only, never a link.

    The WHERE expression must stay lower(btrim(email)) to use clinics_email_lookup_idx (migration 0019).
    """
    if participant is None:
        return []
    cur.execute("SELECT clinic_id FROM app.clinics WHERE lower(btrim(email)) = %s", (participant,))
    return [row[0] for row in cur.fetchall()]


def jsonb_safe(value: Any) -> Any:
    """Remove NUL characters, which PostgreSQL jsonb cannot store; a stray NUL would fail the page."""
    if isinstance(value, str):
        return value.replace("\x00", "")
    if isinstance(value, dict):
        return {k: jsonb_safe(v) for k, v in value.items()}
    if isinstance(value, list):
        return [jsonb_safe(v) for v in value]
    return value
