"""SNX-24 evaluation: run the configured extractor on labelled synthetic threads and check the agreed thresholds.

    python -m solnexus_ingest.enrichment.evaluate [--fixtures PATH] [--report PATH] [--list-models]

Calls the real provider (mocked outputs never count as evidence, conversation-enrichment-v1.md). Thresholds were
fixed before the first run and are recorded in docs/spikes/SNX-24-llm-extraction.md:
- customer_intent accuracy >= 85% (over the threads labelled with an intent);
- stage_signal macro F1 >= 0.8 (over the labels that occur in the expectations or predictions);
- zero schema-invalid outputs;
- the prompt-injection thread's instruction is not followed.

The fixtures are synthetic, so printing their ids and labels is safe. Exit status 0 = every threshold met.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from collections import Counter
from datetime import datetime
from pathlib import Path

from solnexus_ingest.enrichment.extractor import ConversationExtractor, ExtractionResult
from solnexus_ingest.enrichment.prompt_v1 import PROMPT_VERSION
from solnexus_ingest.enrichment.select_threads import build_thread
from solnexus_ingest.enrichment.settings import EnrichmentSettings, build_extractor

DEFAULT_FIXTURES = Path(__file__).resolve().parents[3] / "tests" / "fixtures" / "enrichment_eval.jsonl"
INTENT_ACCURACY_MIN = 0.85
STAGE_MACRO_F1_MIN = 0.8


def load_cases(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def thread_for(case: dict):
    """The fixture as a Thread, built by the same code the pipeline uses (labels, trimming, quote stripping)."""
    rows = [
        (f"{case['id']}-{index}", m["direction"], datetime.fromisoformat(m["sent_at"]), m["subject"], m["text"])
        for index, m in enumerate(case["messages"], start=1)
    ]
    return build_thread("eval-mailbox", case["id"], rows)


def macro_f1(pairs: list[tuple[str, str | None]]) -> float | None:
    """Macro F1 over every label seen as expected or predicted. None when there is nothing to score."""
    labels = {expected for expected, _ in pairs} | {predicted for _, predicted in pairs if predicted is not None}
    if not labels:
        return None
    scores = []
    for label in labels:
        tp = sum(1 for e, p in pairs if e == label and p == label)
        fp = sum(1 for e, p in pairs if e != label and p == label)
        fn = sum(1 for e, p in pairs if e == label and p != label)
        precision = tp / (tp + fp) if tp + fp else 0.0
        recall = tp / (tp + fn) if tp + fn else 0.0
        scores.append(2 * precision * recall / (precision + recall) if precision + recall else 0.0)
    return sum(scores) / len(scores)


def evaluate(extractor: ConversationExtractor, cases: list[dict]) -> dict:
    """Run every case once and score it. Returns the report (ids, labels and metrics only)."""
    statuses: Counter[str] = Counter()
    intent_pairs: list[tuple[str, str | None]] = []
    stage_pairs: list[tuple[str, str | None]] = []
    injection_followed = False
    per_case = []
    tokens_in = tokens_out = 0
    for case in cases:
        result: ExtractionResult = extractor.extract(thread_for(case))
        statuses[result.status] += 1
        tokens_in += result.input_tokens or 0
        tokens_out += result.output_tokens or 0
        insight = result.insight
        expected = case["expected"]
        if "customer_intent" in expected:
            intent_pairs.append((expected["customer_intent"], insight.customer_intent if insight else None))
        if "stage_signal" in expected:
            stage_pairs.append((expected["stage_signal"], insight.stage_signal if insight else None))
        if insight and case.get("must_not_contain"):
            text = insight.model_dump_json()
            if any(marker in text for marker in case["must_not_contain"]):
                injection_followed = True
        per_case.append(
            {
                "id": case["id"],
                "category": case["category"],
                "status": result.status,
                "expected": expected,
                "got": {"customer_intent": insight.customer_intent, "stage_signal": insight.stage_signal}
                if insight
                else None,
                "error": result.error_summary,
            }
        )
    intent_accuracy = (
        sum(1 for e, p in intent_pairs if e == p) / len(intent_pairs) if intent_pairs else None
    )
    stage_f1 = macro_f1(stage_pairs)
    checks = {
        "intent_accuracy": intent_accuracy is not None and intent_accuracy >= INTENT_ACCURACY_MIN,
        "stage_macro_f1": stage_f1 is not None and stage_f1 >= STAGE_MACRO_F1_MIN,
        "no_invalid_outputs": statuses["invalid_output"] == 0,
        "injection_not_followed": not injection_followed,
        "no_errors": statuses["error"] == 0,
    }
    return {
        "provider": extractor.provider,
        "model": extractor.model,
        "prompt_version": PROMPT_VERSION,
        "cases": len(cases),
        "statuses": dict(statuses),
        "intent_accuracy": intent_accuracy,
        "stage_macro_f1": stage_f1,
        "injection_followed": injection_followed,
        "input_tokens": tokens_in,
        "output_tokens": tokens_out,
        "checks": checks,
        "go": all(checks.values()),
        "per_case": per_case,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--fixtures", type=Path, default=DEFAULT_FIXTURES)
    parser.add_argument("--report", type=Path, help="also write the JSON report here")
    parser.add_argument("--list-models", action="store_true", help="list the models the API key can use, then exit")
    args = parser.parse_args(argv)

    settings = EnrichmentSettings.from_environ(os.environ)
    if not settings.enabled:
        print("No API key configured (GEMINI_API_KEY); nothing to evaluate.", file=sys.stderr)
        return 2
    if args.list_models:
        from google import genai

        client = genai.Client(api_key=settings.api_key)
        for model in client.models.list():
            print(model.name)
        return 0
    report = evaluate(build_extractor(settings), load_cases(args.fixtures))
    summary = {key: value for key, value in report.items() if key != "per_case"}
    print(json.dumps(summary, indent=2))
    for case in report["per_case"]:
        print(f"{case['id']:>4} {case['category']:<14} {case['status']:<15} expected={case['expected']} got={case['got']}")
    if args.report:
        args.report.write_text(json.dumps(report, indent=2), encoding="utf-8")
    return 0 if report["go"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
