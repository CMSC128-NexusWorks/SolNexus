"""One enrichment pass: extract every lead thread whose content changed, store each attempt append-only.

Logs and run counts hold numbers only, never conversation text, addresses or the model's answers.
"""

from __future__ import annotations

import logging
from collections import Counter

from psycopg2.extensions import connection as Connection
from psycopg2.extras import Json

from solnexus_ingest.enrichment.extractor import ConversationExtractor, ExtractionResult, Thread
from solnexus_ingest.enrichment.prompt_v1 import PROMPT_VERSION
from solnexus_ingest.enrichment.select_threads import lead_threads, uncached

log = logging.getLogger(__name__)

# ON CONFLICT targets the partial unique index (the cache): a concurrent identical extraction is dropped, not doubled.
INSERT_EXTRACTION = """
INSERT INTO enrichment.conversation_extractions (
    source_channel, source_account_id, source_thread_id, content_sha256, message_count, last_message_at,
    provider, model, served_model, prompt_version, status, fields, topic, customer_intent, urgency, stage_signal,
    input_tokens, output_tokens, error_summary, airflow_run_id
) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
ON CONFLICT (source_account_id, source_thread_id, content_sha256, provider, model, prompt_version)
    WHERE status <> 'error' DO NOTHING
"""


class EnrichmentUnavailableError(RuntimeError):
    """Every attempt in this run failed at the provider (bad key, quota exhausted, outage). The task fails and retries."""


def insight_fields(thread: Thread, result: ExtractionResult) -> dict | None:
    """The stored JSON: the validated insight, with evidence labels (m1, m2) mapped to raw_message_ids.

    A label the model invented (not in the thread) is dropped rather than stored as evidence.
    """
    if result.insight is None:
        return None
    by_label = {m.label: m.raw_message_id for m in thread.messages}
    fields = result.insight.model_dump()
    fields["evidence_message_ids"] = [by_label[label] for label in fields["evidence_message_ids"] if label in by_label]
    return fields


def store(conn: Connection, thread: Thread, extractor: ConversationExtractor, result: ExtractionResult,
          airflow_run_id: str | None) -> None:
    """Insert one attempt and commit, so a long run keeps what it already paid for if it dies halfway."""
    insight = result.insight
    with conn.cursor() as cur:
        cur.execute(
            INSERT_EXTRACTION,
            (
                thread.source_channel, thread.source_account_id, thread.source_thread_id, thread.content_sha256,
                len(thread.messages), thread.last_message_at,
                extractor.provider, extractor.model, result.served_model, PROMPT_VERSION, result.status,
                Json(insight_fields(thread, result)) if insight else None,
                insight.topic if insight else None,
                insight.customer_intent if insight else None,
                insight.urgency if insight else None,
                insight.stage_signal if insight else None,
                result.input_tokens, result.output_tokens, (result.error_summary or "")[:300] or None, airflow_run_id,
            ),
        )
    conn.commit()


def run_enrichment(
    conn: Connection,
    extractor: ConversationExtractor,
    max_threads: int,
    airflow_run_id: str | None = None,
    silver_schema: str = "silver",
) -> dict[str, int]:
    """Extract up to max_threads changed lead threads; return counts by outcome.

    Raises EnrichmentUnavailableError when threads were attempted and every one failed at the provider, so a bad key
    or an exhausted quota is a visible failure (and an alert after the last retry), not a quiet success.
    """
    threads = lead_threads(conn, silver_schema)
    pending = uncached(conn, threads, extractor.provider, extractor.model, PROMPT_VERSION)
    conn.rollback()  # end the read transaction before the slow provider calls
    batch = pending[:max_threads]
    outcomes: Counter[str] = Counter()
    for thread in batch:
        result = extractor.extract(thread)
        store(conn, thread, extractor, result, airflow_run_id)
        outcomes[result.status] += 1
    counts = {
        "lead_threads": len(threads),
        "already_extracted": len(threads) - len(pending),
        "deferred_over_cap": len(pending) - len(batch),
        "attempted": len(batch),
        **{status: outcomes.get(status, 0) for status in ("succeeded", "refused", "invalid_output", "error")},
    }
    log.info("enrichment counts: %s", counts)
    if batch and outcomes["error"] == len(batch):
        raise EnrichmentUnavailableError(f"all {len(batch)} extraction attempts failed at the provider")
    return counts
