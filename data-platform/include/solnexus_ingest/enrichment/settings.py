"""Enrichment settings, validated once with every problem reported together (conversation-enrichment-v1.md).

No API key is not an error: enrichment is optional, so the DAG run is skipped and the rest of the stack works. A key
with an unsafe or malformed setting is an error, listed with all the others in one message an operator can fix in
one pass.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

PROVIDERS = ("gemini",)
# A current Gemini Flash-Lite model (Google's model list, December 2026); override with LLM_MODEL.
DEFAULT_GEMINI_MODEL = "gemini-3.5-flash-lite"
PLACEHOLDER_PREFIXES = ("replace-", "your-", "changeme", "<")


class EnrichmentSettingsError(ValueError):
    """One or more settings are invalid. The message lists every problem."""

    def __init__(self, problems: list[str]) -> None:
        super().__init__("invalid enrichment settings: " + "; ".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class EnrichmentSettings:
    provider: str
    api_key: str | None
    model: str
    synthetic_data_only: bool
    requests_per_minute: int
    max_threads_per_run: int

    @property
    def enabled(self) -> bool:
        """False when no API key is configured: the DAG skips instead of failing."""
        return bool(self.api_key)

    def __repr__(self) -> str:  # never print the key
        return (
            f"EnrichmentSettings(provider={self.provider!r}, model={self.model!r}, enabled={self.enabled}, "
            f"synthetic_data_only={self.synthetic_data_only}, requests_per_minute={self.requests_per_minute}, "
            f"max_threads_per_run={self.max_threads_per_run})"
        )

    @classmethod
    def from_environ(cls, environ: Mapping[str, str]) -> EnrichmentSettings:
        problems: list[str] = []

        def text(name: str, default: str = "") -> str:
            return (environ.get(name) or "").strip() or default

        def whole(name: str, default: int, low: int, high: int) -> int:
            raw = text(name, str(default))
            if not raw.isdigit() or not low <= int(raw) <= high:
                problems.append(f"{name} must be a whole number from {low} to {high}")
                return default
            return int(raw)

        provider = text("LLM_PROVIDER", "gemini").lower()
        if provider not in PROVIDERS:
            problems.append(f"LLM_PROVIDER must be one of {', '.join(PROVIDERS)}")
        api_key = text("GEMINI_API_KEY") or None
        if api_key and api_key.lower().startswith(PLACEHOLDER_PREFIXES):
            problems.append("GEMINI_API_KEY is still the .env.example placeholder")
        synthetic = text("LLM_SYNTHETIC_DATA_ONLY", "false").lower()
        if synthetic not in ("true", "false"):
            problems.append("LLM_SYNTHETIC_DATA_ONLY must be true or false")
        # Product Owner, December 8, 2026 (D7): free-tier inputs may be used by Google to improve its products, so
        # Gemini may only ever see synthetic conversations. The operator must say so explicitly.
        if provider == "gemini" and api_key and synthetic != "true":
            problems.append(
                "LLM_SYNTHETIC_DATA_ONLY must be true to use the Gemini free tier: it may only receive synthetic "
                "conversations, never SolTech's real client mail"
            )
        settings = cls(
            provider=provider,
            api_key=api_key,
            model=text("LLM_MODEL", DEFAULT_GEMINI_MODEL),
            synthetic_data_only=synthetic == "true",
            requests_per_minute=whole("LLM_REQUESTS_PER_MINUTE", 8, 1, 600),
            max_threads_per_run=whole("LLM_MAX_THREADS_PER_RUN", 300, 1, 10000),
        )
        if problems:
            raise EnrichmentSettingsError(problems)
        return settings


def build_extractor(settings: EnrichmentSettings):
    """The adapter for settings.provider. Imported lazily so the SDK loads only when enrichment actually runs."""
    if settings.provider == "gemini":
        from solnexus_ingest.enrichment.gemini_extractor import GeminiExtractor

        return GeminiExtractor(api_key=settings.api_key or "", model=settings.model,
                               requests_per_minute=settings.requests_per_minute)
    raise ValueError(f"no extractor for provider {settings.provider!r}")
