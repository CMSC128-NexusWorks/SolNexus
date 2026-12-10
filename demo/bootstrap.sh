#!/usr/bin/env bash
# Build the SolTech demo from nothing: database, staff login, six months of synthetic leads through the real pipeline,
# the staff history replayed on top, then silver, AI enrichment and gold. Safe to rerun: every step skips or repeats
# harmlessly (the history replay skips actions it already applied).
#
#   demo/bootstrap.sh                      # uses DEMO_STAFF_PASSWORD from .env, or prompts for one
#   DEMO_STAFF_PASSWORD=... demo/bootstrap.sh
#
# With DEMO_STAFF_PASSWORD in .env the demo login keeps that password across `docker compose down` and `up`: the
# demo-staff-login service (compose.demo.yaml) reapplies it on every start.
#
# Needs: Docker, a filled .env (copy .env.example). Optional: GEMINI_API_KEY in .env for AI summaries (synthetic data
# only, decision D7). The runbook is docs/demo-runbook.md.
set -euo pipefail
cd "$(dirname "$0")/.."
set -a; . ./.env; set +a

DEMO=(docker compose -f compose.yaml -f compose.mock.yaml -f compose.demo.yaml --profile mock)
STAFF_EMAIL=${DEMO_STAFF_EMAIL:-staff@example.test}
DB=solnexus_demo

say() { printf '\n== %s\n' "$*"; }
psql_demo() { docker compose exec -T postgres psql -U "$POSTGRES_USER" -d "$DB" -tAq -c "$1"; }
airflow() { "${DEMO[@]}" exec -T -e USER=airflow airflow-scheduler airflow "$@" >/dev/null; }

# Wait until a pipeline has a successful run that finished after $2 (a database timestamp). Fails on a failed run, so
# the script stops at the step that broke instead of printing URLs to an empty dashboard.
wait_for() {
  local pipeline=$1 since=$2 limit=${3:-900} waited=0 status
  printf '   waiting for %s' "$pipeline"
  while (( waited < limit )); do
    status=$(psql_demo "SELECT status FROM app.pipeline_runs WHERE pipeline = '$pipeline' AND started_at > '$since'
      ORDER BY started_at DESC LIMIT 1")
    case "$status" in
      succeeded) printf ' ok\n'; return 0 ;;
      failed) printf ' FAILED (see Airflow: http://localhost:8080)\n'; return 1 ;;
    esac
    sleep 5; waited=$((waited + 5)); printf '.'
  done
  printf ' timed out after %ss\n' "$limit"; return 1
}
now() { psql_demo "SELECT now()"; }

say "1/7 Database $DB, migrations and the staff login"
docker compose up -d postgres >/dev/null
until docker compose exec -T postgres pg_isready -U "$POSTGRES_USER" >/dev/null 2>&1; do sleep 1; done
if [[ -z $(docker compose exec -T postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -tAc \
      "SELECT 1 FROM pg_database WHERE datname = '$DB'") ]]; then
  docker compose exec -T postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -qc "CREATE DATABASE $DB"
fi
"${DEMO[@]}" run --rm --no-deps -T api alembic upgrade head
if [[ -z ${DEMO_STAFF_PASSWORD:-} ]]; then
  read -rsp "Password for the demo staff login $STAFF_EMAIL: " DEMO_STAFF_PASSWORD; echo
fi
# Exported so Compose hands a typed password to demo-staff-login here and in step 2's `up`; a password from .env is
# already exported by the `set -a` above. Later plain `up`s read .env only: with no password there, the service
# leaves the login as it is.
export DEMO_STAFF_PASSWORD DEMO_STAFF_EMAIL=$STAFF_EMAIL
"${DEMO[@]}" run --rm --no-deps -T demo-staff-login

say "2/7 Starting the demo stack (mock Google with the six-month dataset, master, Airflow, API, dashboard, Mailpit)"
"${DEMO[@]}" up -d --build
until curl -fsS http://127.0.0.1:18090/_mock/health >/dev/null 2>&1; do sleep 2; done
echo "   mock data moved to the week of: $(curl -fsS http://127.0.0.1:18090/_mock/health | python3 -c 'import json,sys; print(json.load(sys.stdin)["seeded_at"][:10])')"
until "${DEMO[@]}" exec -T -e USER=airflow airflow-scheduler airflow dags list >/dev/null 2>&1; do sleep 3; done

say "3/7 Ingesting six months of mail and bookings into bronze"
for dag in ingest_email ingest_calendar transform_bronze_to_silver enrich_conversations transform_silver_to_gold; do
  airflow dags unpause "$dag"
done
since=$(now)
airflow dags trigger ingest_calendar
wait_for calendar_ingest "$since"
airflow dags trigger ingest_email
wait_for gmail_ingest "$since"

say "4/7 Building silver once, so the dashboard's write path has its snapshot"
wait_for silver_publish "$since"

say "5/7 Replaying six months of staff actions at their historical times"
# The history file's path is inside the container. Git Bash on Windows would rewrite it into a Windows path
# (C:/Program Files/Git/demo/...) before docker sees it, so path conversion is off for this one command.
# Linux and macOS ignore the variable.
MSYS_NO_PATHCONV=1 "${DEMO[@]}" run --rm --no-deps -T api python -m app.demo_history /demo/soltech_demo_history.json \
  --actor-email "$STAFF_EMAIL"

say "6/7 Rebuilding silver, then AI enrichment (if GEMINI_API_KEY is set) and gold analytics"
since=$(now)
airflow dags trigger transform_bronze_to_silver
wait_for silver_publish "$since"
wait_for gold_publish "$since" 1200

say "7/7 Ready"
psql_demo "SELECT 'journeys: ' || count(*) || ', won: ' || count(*) FILTER (WHERE outcome = 'won')
  || ', lost: ' || count(*) FILTER (WHERE outcome = 'lost') FROM gold.lead_journeys"
cat <<EOF
   Dashboard          http://localhost:5173   (sign in as $STAFF_EMAIL)
   Analytics          http://localhost:5173/analytics
   Airflow            http://localhost:8080   (admin from .env)
   Alert inbox        http://127.0.0.1:8025
   Live moment        python3 demo/live_moment.py            (a new clinic emails now)
   Break the pipeline demo/break_pipeline.sh                  (and: demo/break_pipeline.sh undo)
EOF
