"""Which conversations to send, and exactly what is sent (conversation-enrichment-v1.md, "What is sent").

A thread qualifies when the published silver links at least one of its messages to a lead (a clinic, or an open
inquiry). Unlinked mail awaiting review, newsletters and internal mail are never sent. The thread's text comes from
bronze, because silver deliberately holds no message content.

What is sent is also what is hashed: each message's id, direction, time, subject and text, after quoted replies are
stripped and long threads trimmed. The hash is part of the cache key, so a thread is sent again exactly when what the
provider would read changes.
"""

from __future__ import annotations

import hashlib
import json
import re
from collections.abc import Iterable
from datetime import datetime, timezone

from psycopg2 import sql
from psycopg2.extensions import connection as Connection

from solnexus_ingest.enrichment.extractor import Thread, ThreadMessage

# Cost and token ceilings per thread: the most recent messages carry the current state of the deal.
MAX_MESSAGES_PER_THREAD = 30
MAX_CHARS_PER_MESSAGE = 3000

LEAD_THREAD_MESSAGES = """
WITH lead_threads AS (
    SELECT DISTINCT source_account_id, source_thread_id
    FROM {silver}.interactions
    WHERE source_channel = 'gmail' AND source_thread_id IS NOT NULL
      AND (clinic_id IS NOT NULL OR inquiry_id IS NOT NULL)
)
SELECT m.raw_message_id::text, m.source_account_id, m.source_thread_id, m.direction, m.source_event_at,
       coalesce(m.parsed_payload ->> 'subject', ''), coalesce(m.parsed_payload ->> 'text_plain', '')
FROM bronze.raw_messages AS m
JOIN lead_threads AS t USING (source_account_id, source_thread_id)
WHERE m.source_channel = 'gmail'
ORDER BY m.source_account_id, m.source_thread_id, m.source_event_at NULLS LAST, m.raw_message_id
"""

CACHED_KEYS = """
SELECT source_account_id, source_thread_id, content_sha256
FROM enrichment.conversation_extractions
WHERE provider = %s AND model = %s AND prompt_version = %s AND status <> 'error'
"""

# The usual reply headers that introduce the quoted earlier message, in English and Gmail's Filipino locale.
_QUOTE_HEADER = re.compile(
    r"^\s*(On .{3,200} wrote:|Noong .{3,200} ay sumulat si .{1,200}:|-{2,} ?Original Message ?-{2,}|"
    r"-{2,} ?Forwarded message ?-{2,}|From: .+)\s*$",
    re.IGNORECASE,
)


def strip_quoted_reply(text: str) -> str:
    """The new part of a message: everything before the first quote header, without '>' lines."""
    kept: list[str] = []
    for line in text.splitlines():
        if _QUOTE_HEADER.match(line):
            break
        if line.lstrip().startswith(">"):
            continue
        kept.append(line)
    return "\n".join(kept).strip()


def content_sha256(messages: Iterable[ThreadMessage]) -> str:
    """SHA-256 of the canonical JSON of what is sent: sorted keys, no whitespace, UTF-8."""
    canonical = [
        {
            "id": m.raw_message_id,
            "direction": m.direction,
            "time": m.sent_at.isoformat() if m.sent_at else None,
            "subject": m.subject,
            "text": m.text,
        }
        for m in messages
    ]
    encoded = json.dumps(canonical, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def build_thread(account: str, thread_id: str, rows: list[tuple]) -> Thread:
    """A Thread from ordered (raw_message_id, direction, sent_at, subject, text) rows, trimmed and labelled."""
    recent = rows[-MAX_MESSAGES_PER_THREAD:]
    messages = tuple(
        ThreadMessage(
            label=f"m{index}",
            raw_message_id=raw_id,
            direction=direction,
            sent_at=sent_at,
            subject=(subject or "")[:300],
            text=strip_quoted_reply(text or "")[:MAX_CHARS_PER_MESSAGE],
        )
        for index, (raw_id, direction, sent_at, subject, text) in enumerate(recent, start=1)
    )
    return Thread(
        source_channel="gmail",
        source_account_id=account,
        source_thread_id=thread_id,
        messages=messages,
        content_sha256=content_sha256(messages),
    )


def lead_threads(conn: Connection, silver_schema: str = "silver") -> list[Thread]:
    """Every lead thread in its current form, newest activity first (so a fresh inquiry is enriched first).

    silver_schema is the published "silver" in production; tests point it at a schema of their own.
    """
    grouped: dict[tuple[str, str], list[tuple]] = {}
    with conn.cursor() as cur:
        cur.execute(sql.SQL(LEAD_THREAD_MESSAGES).format(silver=sql.Identifier(silver_schema)))
        for raw_id, account, thread_id, direction, sent_at, subject, text in cur:
            grouped.setdefault((account, thread_id), []).append((raw_id, direction, sent_at, subject, text))
    threads = [build_thread(account, thread_id, rows) for (account, thread_id), rows in grouped.items()]
    oldest = datetime.min.replace(tzinfo=timezone.utc)
    threads.sort(key=lambda t: t.last_message_at or oldest, reverse=True)
    return threads


def uncached(conn: Connection, threads: list[Thread], provider: str, model: str, prompt_version: str) -> list[Thread]:
    """The threads whose current content has no stored extraction (other than an error) for this provider setup."""
    with conn.cursor() as cur:
        cur.execute(CACHED_KEYS, (provider, model, prompt_version))
        cached = {tuple(row) for row in cur.fetchall()}
    return [t for t in threads if (t.source_account_id, t.source_thread_id, t.content_sha256) not in cached]
