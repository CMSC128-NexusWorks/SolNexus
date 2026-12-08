#!/usr/bin/env bash
# The demo's reliability moment (FR-18, pipeline-alerts-v1.md): make Gmail fail, and show that SolTech gets ONE email
# after the last retry (none for the retries before it), while the dashboard keeps the last good data.
#
#   demo/break_pipeline.sh          # Gmail starts answering 503 and an ingest run starts
#   demo/break_pipeline.sh undo     # Gmail recovers and an ingest run catches up
#
# How: the mock Google server's fault injection answers every Gmail call with 503 Service Unavailable (an outage, as
# Google sends it), instead of stopping the container, which would lose the mock's in-memory changes such as the live
# moment's email. The ingest DAG retries twice with exponential backoff (5 minutes, then longer), so the alert lands
# about 20-25 minutes after the break: start it before the presentation begins (docs/demo-runbook.md).
set -euo pipefail
cd "$(dirname "$0")/.."
DEMO=(docker compose -f compose.yaml -f compose.mock.yaml -f compose.demo.yaml --profile mock)
MOCK=http://127.0.0.1:18090

case "${1:-break}" in
  break)
    curl -fsS -X POST "$MOCK/_mock/faults" -H 'Content-Type: application/json' \
      -d '{"target": "gmail", "kind": "service_unavailable", "times": 1000}' >/dev/null
    "${DEMO[@]}" exec -T -e USER=airflow airflow-scheduler airflow dags trigger ingest_email >/dev/null
    cat <<EOF
Gmail now answers 503 for every call, and ingest_email is running.
- Airflow retries it twice with growing delays (about 20-25 minutes in all): http://localhost:8080 (DAG ingest_email)
- After the last retry, one alert email arrives: http://127.0.0.1:8025
- The dashboard shows when the data was last synced and keeps the last good leads.
Undo with: demo/break_pipeline.sh undo
EOF
    ;;
  undo)
    curl -fsS -X DELETE "$MOCK/_mock/faults" >/dev/null
    "${DEMO[@]}" exec -T -e USER=airflow airflow-scheduler airflow dags trigger ingest_email >/dev/null
    echo "Gmail is healthy again and ingest_email is catching up; the sync status turns green when it succeeds."
    ;;
  *)
    echo "usage: demo/break_pipeline.sh [break|undo]" >&2
    exit 2
    ;;
esac
