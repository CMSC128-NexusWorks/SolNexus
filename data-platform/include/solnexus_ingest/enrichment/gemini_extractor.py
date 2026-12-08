"""Gemini adapter for ConversationExtractor (Product Owner, December 8, 2026: Gemini free tier until Claude).

Uses Google's official google-genai SDK, pinned in the Airflow image (data-platform/Dockerfile). Every SDK name here
was checked against the installed 1.55.0 package, not recalled: Client(api_key, http_options), HttpOptions.timeout in
milliseconds, HttpRetryOptions.attempts, GenerateContentConfig(system_instruction, response_mime_type,
response_schema, temperature, max_output_tokens), response.parsed / prompt_feedback.block_reason /
candidates[0].finish_reason / usage_metadata / model_version, and errors.APIError(.code, .status, .details).

Free tier only, synthetic data only. settings.py enforces it: EnrichmentSettings.from_environ and build_extractor
refuse Gemini unless LLM_SYNTHETIC_DATA_ONLY=true, and the DAG calls require_synthetic_database before sending anything,
so the warehouse must also be the demo or mock database.

Status mapping (storage contract):
- blocked prompt, or a safety/recitation stop  -> refused
- an answer that does not fit ConversationInsight, or a truncated one -> invalid_output
- quota (429) and server errors, after MAX_ATTEMPTS, and transport failures -> error (excluded from the cache, so the
  thread is retried on a later run)
"""

from __future__ import annotations

import logging
import random
import re
import time
from collections.abc import Callable

from google import genai
from google.genai import errors, types
from pydantic import ValidationError

from solnexus_ingest.enrichment.extraction_schema import ConversationInsight
from solnexus_ingest.enrichment.extractor import ExtractionResult, RateLimiter, Thread
from solnexus_ingest.enrichment.prompt_v1 import SYSTEM_INSTRUCTION, render_conversation

log = logging.getLogger(__name__)

# Our own retry loop handles 429 (honouring Google's retry delay); the SDK's retries are switched off so the two do
# not multiply.
MAX_ATTEMPTS = 3
RETRYABLE_CODES = {429, 500, 502, 503, 504}
MAX_RETRY_DELAY_SECONDS = 120.0
REQUEST_TIMEOUT_MS = 60_000
MAX_OUTPUT_TOKENS = 2048
REFUSAL_FINISH_REASONS = {"SAFETY", "PROHIBITED_CONTENT", "BLOCKLIST", "SPII", "RECITATION", "LANGUAGE"}
_RETRY_DELAY = re.compile(r"^(\d+(?:\.\d+)?)s$")


def retry_delay_seconds(error: errors.APIError) -> float | None:
    """Google's suggested wait from a 429's RetryInfo detail ("37s"), or None when it gives none."""
    details = error.details if isinstance(error.details, dict) else {}
    body = details.get("error", details)
    for item in body.get("details", []) if isinstance(body, dict) else []:
        if isinstance(item, dict) and str(item.get("@type", "")).endswith("RetryInfo"):
            match = _RETRY_DELAY.match(str(item.get("retryDelay", "")))
            if match:
                return min(float(match.group(1)), MAX_RETRY_DELAY_SECONDS)
    return None


class GeminiExtractor:
    provider = "gemini"

    def __init__(
        self,
        api_key: str,
        model: str,
        requests_per_minute: int,
        client: genai.Client | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.model = model
        self._sleep = sleep
        self._limiter = RateLimiter(requests_per_minute, sleep=sleep)
        self._client = client or genai.Client(
            api_key=api_key,
            http_options=types.HttpOptions(
                timeout=REQUEST_TIMEOUT_MS, retry_options=types.HttpRetryOptions(attempts=1)
            ),
        )
        self._config = types.GenerateContentConfig(
            system_instruction=SYSTEM_INSTRUCTION,
            response_mime_type="application/json",
            response_schema=ConversationInsight,
            # Extraction, not writing: the most likely answer, the same on a rerun.
            temperature=0.0,
            max_output_tokens=MAX_OUTPUT_TOKENS,
        )

    def extract(self, thread: Thread) -> ExtractionResult:
        contents = render_conversation(thread.messages)
        for attempt in range(1, MAX_ATTEMPTS + 1):
            self._limiter.wait()
            try:
                response = self._client.models.generate_content(
                    model=self.model, contents=contents, config=self._config
                )
            except errors.APIError as exc:
                summary = f"{type(exc).__name__} {exc.code} {exc.status or ''}".strip()
                if exc.code in RETRYABLE_CODES and attempt < MAX_ATTEMPTS:
                    # Google's own delay when it gives one, else exponential backoff with jitter.
                    delay = retry_delay_seconds(exc) or (2**attempt + random.uniform(0, 1))
                    log.info("gemini %s; retrying in %.0fs (attempt %d)", summary, delay, attempt)
                    self._sleep(delay)
                    continue
                return ExtractionResult(status="error", error_summary=summary)
            except Exception as exc:  # noqa: BLE001 - transport failures (timeouts, DNS) are one more 'error'
                # Class name only: an exception message could quote request content.
                return ExtractionResult(status="error", error_summary=type(exc).__name__)
            return self._interpret(response)
        raise AssertionError("unreachable")  # the loop either returns or continues

    def _interpret(self, response: types.GenerateContentResponse) -> ExtractionResult:
        usage = response.usage_metadata
        common = {
            "input_tokens": usage.prompt_token_count if usage else None,
            "output_tokens": usage.candidates_token_count if usage else None,
            "served_model": response.model_version,
        }
        feedback = response.prompt_feedback
        if feedback is not None and feedback.block_reason is not None:
            return ExtractionResult(status="refused", error_summary=f"blocked: {feedback.block_reason.name}", **common)
        if not response.candidates:
            return ExtractionResult(status="invalid_output", error_summary="no candidates", **common)
        finish = response.candidates[0].finish_reason
        finish_name = finish.name if finish is not None else None
        if finish_name in REFUSAL_FINISH_REASONS:
            return ExtractionResult(status="refused", error_summary=f"finish: {finish_name}", **common)
        if finish_name == "MAX_TOKENS":
            return ExtractionResult(status="invalid_output", error_summary="finish: MAX_TOKENS", **common)
        # Re-validate even a parsed answer: the provider does not enforce every constraint (string lengths).
        try:
            parsed = response.parsed
            if isinstance(parsed, ConversationInsight):
                insight = ConversationInsight.model_validate(parsed.model_dump())
            else:
                insight = ConversationInsight.model_validate_json(response.text or "")
        except (ValidationError, ValueError) as exc:
            return ExtractionResult(status="invalid_output", error_summary=type(exc).__name__, **common)
        return ExtractionResult(status="succeeded", insight=insight, **common)
