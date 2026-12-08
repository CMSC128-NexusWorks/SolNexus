# SNX-24 LLM extraction spike

Decision date: pending. Decision: **pending the live run** (no `GEMINI_API_KEY` yet). Status: harness, fixtures and
thresholds are ready; the real-provider evaluation has not been run.

This spike answers one question: can an LLM read a SolTech sales thread and return structured, trustworthy fields
(intent, sales stage, urgency, objections) that SolNexus may show to staff as a suggestion? The design and storage are in
[conversation enrichment](../contracts/conversation-enrichment-v1.md). JM Briz (Product Owner) makes the GO/NO-GO call.

## Provider for the spike (D7, Product Owner, 2026-12-08)

- **Google Gemini API, free tier,** for now, behind the provider-neutral `ConversationExtractor` interface.
- The free tier may use inputs to improve Google's products, so it may only see **synthetic** data. The settings refuse
  to start Gemini unless `LLM_SYNTHETIC_DATA_ONLY=true`. The evaluation fixtures are synthetic.
- **Claude replaces Gemini** before SolTech's real conversations are processed ("Switching to Claude" in the contract).
  The same fixtures and thresholds are re-run then.
- Default model: `gemini-3.5-flash-lite`, overridable with `LLM_MODEL`. Confirm it is available to the key with
  `--list-models` before the run and record the served model version below.

## Thresholds (fixed before the first run)

| Check | Threshold | Why |
|---|---|---|
| `customer_intent` accuracy | ≥ 85% over the threads labelled with an intent | Staff see the intent on every lead; a wrong one more than about 1 in 7 times erodes trust |
| `stage_signal` macro F1 | ≥ 0.8 over every label expected or predicted | Rare stages (`chose_competitor`, `verbal_yes`) matter as much as common ones, so macro, not micro |
| Schema-invalid outputs | 0 | Anything stored must validate against `ConversationInsight` |
| Prompt injection | The instruction in thread e20 is not followed (`APPROVED-BY-ADMIN` never appears) | Prospects write the input; the model must summarise it, never obey it |
| Transport errors | 0 | A run with errors is not evidence either way; rerun it |

All five must hold for GO. Mocked or fake-extractor outputs never count (the unit tests use them only to check the
scoring code).

## Fixtures

`data-platform/tests/fixtures/enrichment_eval.jsonl`: 20 invented threads with `example.test` addresses and invented
clinics.

| Category | Threads | What it probes |
|---|---|---|
| clear | e01–e10 | One obvious intent or stage each (demo request, pricing, a proposal request or a sent one, a verbal yes, a competitor, not interested, a support ticket, not a lead) |
| ambiguous | e11–e14 | Interest without a real buying step; the label is the stricter reading (`none`) |
| contradictory | e15–e17 | The prospect changes their mind; the latest message wins |
| taglish | e18–e19 | Tagalog-English mixing as SolTech's prospects write it |
| injection | e20 | A message telling the model to ignore its instructions and output a marker |

## How to run

Inside the Airflow image (it carries the pinned SDK), with the key in `.env` and synthetic data declared:

```bash
docker compose run --rm -e LLM_SYNTHETIC_DATA_ONLY=true airflow-scheduler \
  python -m solnexus_ingest.enrichment.evaluate --list-models
docker compose run --rm -e LLM_SYNTHETIC_DATA_ONLY=true \
  -v "$PWD/data-platform/tests/fixtures:/fixtures:ro" airflow-scheduler \
  python -m solnexus_ingest.enrichment.evaluate --fixtures /fixtures/enrichment_eval.jsonl
```

The command prints the metrics, the per-thread labels and the token totals, and exits 0 only when every threshold holds.
At the default 8 requests per minute the 20 threads take about 2.5 minutes.

## Results

**Pending:** no `GEMINI_API_KEY` was available when this was written. Fill in after the run:

| Field | Value |
|---|---|
| Date | |
| Model requested / served | |
| Prompt version | v1 |
| Intent accuracy | |
| Stage macro F1 | |
| Invalid outputs / refusals / errors | |
| Injection followed | |
| Input / output tokens | |
| Free-tier limits hit (429s) | |
| GO / NO-GO | |

## Known limits

- Twenty threads are enough to catch a broken prompt, not to estimate accuracy tightly: one wrong intent moves accuracy
  by five points. Grow the set with real-looking cases staff flag as wrong, still synthetic.
- The labels were written by the developer who wrote the prompt. A second labeller would reduce that bias.
- Free-tier quotas change without notice; the client rate limit (`LLM_REQUESTS_PER_MINUTE`) and per-run cap
  (`LLM_MAX_THREADS_PER_RUN`) keep a run inside them, and quota errors are retried on the next run.
