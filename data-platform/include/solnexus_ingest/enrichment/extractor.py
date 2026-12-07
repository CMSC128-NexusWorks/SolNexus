"""The provider-neutral extraction interface (conversation-enrichment-v1.md, "Provider").

A ConversationExtractor turns one Thread into one ExtractionResult. Adapters (gemini_extractor.py now, a Claude
adapter later) translate provider responses into the four statuses the storage contract knows, so nothing downstream
depends on a provider's SDK, error types or vocabulary.
"""

from __future__ import annotations

import time
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal, Protocol

from solnexus_ingest.enrichment.extraction_schema import ConversationInsight

ExtractionStatus = Literal["succeeded", "refused", "invalid_output", "error"]


@dataclass(frozen=True)
class ThreadMessage:
    """One message as sent to the provider. label (m1, m2, ...) is what the model cites as evidence."""

    label: str
    raw_message_id: str
    direction: str
    sent_at: datetime | None
    subject: str
    text: str


@dataclass(frozen=True)
class Thread:
    """One lead conversation thread, already trimmed and hashed exactly as it will be sent."""

    source_channel: str
    source_account_id: str
    source_thread_id: str
    messages: tuple[ThreadMessage, ...]
    content_sha256: str

    @property
    def last_message_at(self) -> datetime | None:
        times = [m.sent_at for m in self.messages if m.sent_at is not None]
        return max(times) if times else None


@dataclass(frozen=True)
class ExtractionResult:
    """What one attempt produced. insight is set exactly when status is 'succeeded'.

    error_summary never contains conversation text: adapters build it from status codes and exception class names.
    """

    status: ExtractionStatus
    insight: ConversationInsight | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    served_model: str | None = None
    error_summary: str | None = None


class ConversationExtractor(Protocol):
    """A provider adapter. provider and model are part of the cache key, so they must be stable strings."""

    provider: str
    model: str

    def extract(self, thread: Thread) -> ExtractionResult:
        """Extract one thread. Never raises for a provider-side failure: it returns status 'error' instead."""
        ...


@dataclass
class RateLimiter:
    """Spaces requests evenly to stay under a requests-per-minute limit (the free tier's is low).

    Client-side, so the pipeline slows itself down instead of collecting 429s. clock and sleep are injectable so tests
    run instantly.
    """

    requests_per_minute: int
    clock: Callable[[], float] = time.monotonic
    sleep: Callable[[float], None] = time.sleep
    _next_allowed: float = field(default=0.0, init=False)

    def wait(self) -> None:
        now = self.clock()
        if now < self._next_allowed:
            self.sleep(self._next_allowed - now)
            now = self._next_allowed
        self._next_allowed = now + 60.0 / self.requests_per_minute
