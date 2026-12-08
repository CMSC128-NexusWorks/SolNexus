"""Enrichment against Postgres (FR-13): only lead threads are sent, the cache prevents repeat calls, every attempt is
stored append-only, and logs carry counts only.

Each test builds its own silver stand-in schema and synthetic bronze messages with unique ids, because bronze is
append-only and the *_ingest_test database is shared.
"""

from __future__ import annotations

import logging
import uuid
from datetime import datetime, timedelta, timezone

import pytest

from solnexus_ingest.enrichment.extraction_schema import ConversationInsight
from solnexus_ingest.enrichment.extractor import ExtractionResult
from solnexus_ingest.enrichment.run import EnrichmentUnavailableError, run_enrichment

SILVER = "silver_enrich_test"
T0 = datetime(2026, 11, 2, 1, 0, tzinfo=timezone.utc)
SECRET_TEXT = "Our clinic code is ZEBRA-7781"


def execute(db, statement, params=None):
    with db.cursor() as cur:
        cur.execute(statement, params)
        rows = cur.fetchall() if cur.description else None
    db.commit()
    return rows


class RecordingExtractor:
    provider = "fake"

    def __init__(self, status="succeeded"):
        self.model = f"model-{uuid.uuid4().hex[:8]}"  # unique per test, so other tests' cache rows never match
        self.status = status
        self.seen: list[str] = []

    def extract(self, thread):
        self.seen.append(thread.source_thread_id)
        if self.status != "succeeded":
            return ExtractionResult(status=self.status, error_summary="ClientError 429 RESOURCE_EXHAUSTED")
        return ExtractionResult(
            status="succeeded",
            insight=ConversationInsight(
                summary="Wants a demo.", topic="Demo", customer_intent="demo_request", urgency="high",
                clinic_type="dental", pain_points=[], objections=["price"], stage_signal="demo_requested",
                sentiment="positive", suggested_next_step="Call back today.", evidence_message_ids=["m1"],
            ),
            input_tokens=100,
            output_tokens=30,
            served_model="fake-001",
        )


@pytest.fixture
def threads(db):
    """Two lead threads and one unlinked thread, with unique ids; silver stand-in links the first two."""
    account = f"mbox-{uuid.uuid4().hex[:8]}"
    ids = {name: f"{name}-{uuid.uuid4().hex[:8]}" for name in ("lead", "inquiry", "noise")}
    execute(db, f"DROP SCHEMA IF EXISTS {SILVER} CASCADE")
    execute(db, f"CREATE SCHEMA {SILVER}")
    execute(
        db,
        f"""CREATE TABLE {SILVER}.interactions (source_channel text, source_account_id text, source_thread_id text,
            clinic_id uuid, inquiry_id uuid)""",
    )
    for offset, (name, thread_id) in enumerate(ids.items()):
        execute(
            db,
            """INSERT INTO bronze.raw_messages (source_channel, source_account_id, source_message_id, source_thread_id,
                   direction, external_participant_id, source_event_at, raw_payload_bytes, parsed_payload)
               VALUES ('gmail', %s, %s, %s, 'inbound', %s, %s, '\\x00', %s::jsonb)""",
            (account, f"msg-{thread_id}", thread_id, f"{name}@example.test", T0 + timedelta(hours=offset),
             '{"subject": "Demo", "text_plain": "%s"}' % SECRET_TEXT),
        )
    execute(
        db,
        f"INSERT INTO {SILVER}.interactions VALUES ('gmail', %s, %s, gen_random_uuid(), NULL), "
        f"('gmail', %s, %s, NULL, gen_random_uuid()), ('gmail', %s, %s, NULL, NULL)",
        (account, ids["lead"], account, ids["inquiry"], account, ids["noise"]),
    )
    yield account, ids
    execute(db, f"DROP SCHEMA IF EXISTS {SILVER} CASCADE")


def stored(db, account):
    return execute(
        db,
        """SELECT source_thread_id, status, topic, urgency, fields ->> 'summary', input_tokens
           FROM enrichment.conversation_extractions WHERE source_account_id = %s ORDER BY source_thread_id""",
        (account,),
    )


def test_only_lead_threads_are_sent_and_every_result_is_stored(db, threads):
    account, ids = threads
    extractor = RecordingExtractor()

    counts = run_enrichment(db, extractor, max_threads=10, silver_schema=SILVER)

    assert sorted(extractor.seen) == sorted([ids["inquiry"], ids["lead"]])  # newest first; never the noise thread
    assert counts["succeeded"] == 2 and counts["attempted"] == 2
    rows = stored(db, account)
    assert [r[1:] for r in rows] == [("succeeded", "Demo", "high", "Wants a demo.", 100)] * 2


def test_a_rerun_with_unchanged_threads_calls_the_provider_zero_times(db, threads):
    account, _ = threads
    extractor = RecordingExtractor()
    run_enrichment(db, extractor, max_threads=10, silver_schema=SILVER)
    extractor.seen.clear()

    counts = run_enrichment(db, extractor, max_threads=10, silver_schema=SILVER)

    assert extractor.seen == [] and counts["attempted"] == 0 and counts["already_extracted"] == 2


def test_the_cap_defers_the_rest_to_the_next_run(db, threads):
    extractor = RecordingExtractor()

    counts = run_enrichment(db, extractor, max_threads=1, silver_schema=SILVER)

    assert (counts["attempted"], counts["deferred_over_cap"]) == (1, 1)


def test_a_run_where_every_call_fails_is_a_failure_and_errors_are_retried_later(db, threads):
    account, _ = threads
    failing = RecordingExtractor(status="error")

    with pytest.raises(EnrichmentUnavailableError):
        run_enrichment(db, failing, max_threads=10, silver_schema=SILVER)

    assert [r[1] for r in stored(db, account)] == ["error", "error"]
    # Errors are outside the cache, so the same threads are attempted again.
    failing.seen.clear()
    with pytest.raises(EnrichmentUnavailableError):
        run_enrichment(db, failing, max_threads=10, silver_schema=SILVER)
    assert len(failing.seen) == 2


def test_logs_carry_counts_never_conversation_text(db, threads, caplog):
    caplog.set_level(logging.DEBUG)

    run_enrichment(db, RecordingExtractor(), max_threads=10, silver_schema=SILVER)

    assert SECRET_TEXT not in caplog.text and "@example.test" not in caplog.text
