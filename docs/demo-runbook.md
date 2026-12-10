# Demo runbook: SolNexus final presentation (SNX-67)

How to set up, present and recover the end-to-end demo: six months of synthetic SolTech leads flowing from (mock)
Google Workspace through bronze, silver and gold to the dashboard, with a live inquiry, AI summaries and a failure
alert.

> **Honesty note:** the leads, people and clinics are invented and the dataset is synthetic. The slow-then-fast reply
> speed and its effect on wins are designed into the generator. Say "illustrative synthetic data" on the slide; the
> dashboard shows a "Demo data (synthetic)" badge.

## Set up (once, about 15 minutes)

1. Docker running, `.env` filled from `.env.example`.
2. Optional, for AI summaries: put a Gemini API key in `.env` as `GEMINI_API_KEY`. The demo stack forces
   `LLM_SYNTHETIC_DATA_ONLY=true`, because Gemini's free tier may use its input to improve Google's products
   (decision D7). Without a key everything works except the AI summaries and "What holds clinics back".
3. Run:
   ```bash
   demo/bootstrap.sh
   ```
   The demo login is `staff@example.test`, with the password in `.env` as `DEMO_STAFF_PASSWORD` (`.env.example`
   suggests `example-only`). If that is empty, it asks for one. Then it:
   - creates the `solnexus_demo` database and migrates it;
   - starts the stack, with the mock serving `soltech_demo.json` moved to the current week;
   - ingests about 900 emails and 130 meetings;
   - builds silver;
   - replays about 530 staff actions at their historical times;
   - rebuilds silver, AI enrichment and gold, then prints the URLs.

   It is safe to rerun.

   The login keeps that password across `docker compose down` and `up`: the one-shot `demo-staff-login` service
   reapplies `DEMO_STAFF_PASSWORD` on every start, and leaves the account alone (still signed in) when it already
   matches. To change the password, edit `.env` and run `up` again.
4. Sign in at <http://localhost:5173>, open **Analytics**, and check that every section has numbers.

The demo history ends on the most recent Tuesday morning. The mock moves the data by whole weeks only, so weekdays stay
true, and up to six days may separate the last data from today. The live moment adds a fresh lead today.

## The 7-minute script

| Minute | Show | Say |
|---|---|---|
| 0:00 | Slide: the old spreadsheet and two inboxes | "SolTech's leads lived in a spreadsheet and two inboxes. Replies were slow, and email inquiries went quiet without anyone noticing." |
| 0:45 | Run `python3 demo/live_moment.py`, then look at **Needs clinic name** | "A new clinic is emailing SolTech right now." Within about a minute it appears there as *Clinic name unknown*, with its AI summary if Gemini is on. It has no follow-up date yet, so it is not in Due today. |
| 1:45 | Run `python3 demo/live_moment.py --booking` | "She books a demo through Calendly." The same lead now has a demo booked, and the clinic name is proposed from the booking form. |
| 2:30 | **Analytics** → KPI tiles | "Thirty-day numbers, each compared with the 30 days before, in words: better or worse." |
| 3:15 | Funnel and its *Biggest leak* | "Of every lead that contacts us, this is how many book a demo, hold it, get a proposal and sign. This step loses the most." |
| 4:00 | **Speed wins deals** | "Leads answered within an hour won about three times as often as leads that waited over a business day. That is the case for replying fast." |
| 4:45 | Reply-time trend, hover a week | "Reply time dropped below the 4-hour target once the team used the Due today list." Toggle *Clock time* to show the raw time. |
| 5:15 | **Leads waiting on us** → open one | "These are waiting on us right now, past the target. One click opens the lead." |
| 5:45 | **Why we lose deals** / **What holds clinics back** | "Recorded reasons from staff, and the concerns the AI found in the conversations: internet reliability and price." |
| 6:15 | Mailpit inbox (<http://127.0.0.1:8025>) and the sync badge | "When a pipeline finally fails, the team gets one email, and the dashboard keeps the last good data." Show the alert from the break started earlier. |
| 6:45 | Slide: architecture | Bronze → silver → gold, Airflow and dbt, FastAPI and React. |

**About 25 minutes before the reliability part** (in practice: just before the presentation starts), run
`demo/break_pipeline.sh`. The ingest DAG retries twice with exponential backoff (5 minutes, then longer). The single
alert arrives after the last retry, and none arrives for the retries before it. Afterwards, run
`demo/break_pipeline.sh undo`.

## If something goes wrong live

| Symptom | Recovery |
|---|---|
| The live lead does not appear | In Airflow (<http://localhost:8080>), check that `ingest_email` ran, then `transform_bronze_to_silver`. Refresh the dashboard. Rerunning `live_moment.py` is harmless. |
| Analytics says "Analytics aren't built yet" | Gold has not published. Trigger `transform_silver_to_gold` in Airflow and wait about a minute. |
| Analytics shows the stale note | Gold is older than silver. Same fix as above. Every section still shows the last good numbers. |
| No AI summaries | `GEMINI_API_KEY` is not set, or the free tier's quota ran out. Say so: it is an optional layer, and the rules-based follow-ups still work. |
| No alert email | The final retry has not happened yet (20-25 minutes after the break). Check the `ingest_email` run in Airflow: its task should be *up for retry*. |
| The mock's health shows `"dataset": "synthetic_soltech"` | A test command (`docker compose --profile test run …`) recreated the shared mock container with the default settings, which also clears an injected fault. Run `docker compose -f compose.yaml -f compose.mock.yaml -f compose.demo.yaml --profile mock up -d`. Don't run the test services while the demo is up. |
| The dashboard shows `Can't resolve '@fontsource-…'` (or another package) | The `web_node_modules` volume predates a `package.json` change. Run `docker compose run --rm --no-deps web npm install`, then `docker compose restart web`. |
| The demo password is rejected | Check `DEMO_STAFF_PASSWORD` in `.env`, then run `docker compose -f compose.yaml -f compose.mock.yaml -f compose.demo.yaml --profile mock run --rm --no-deps demo-staff-login`; it says what it changed or what to fix. |
| Anything else | Rerun `demo/bootstrap.sh`: it skips what is done. |

## Start again from zero

```bash
docker compose -f compose.yaml -f compose.mock.yaml -f compose.demo.yaml --profile mock down
set -a; . ./.env; set +a
docker compose up -d postgres
docker compose exec -T postgres psql -U "$POSTGRES_USER" -d "$POSTGRES_DB" -c "DROP DATABASE solnexus_demo"
demo/bootstrap.sh
```

## What is where

| Piece | File |
|---|---|
| Dataset and history generator | [demo/generate_soltech_demo.py](../demo/generate_soltech_demo.py) (`--check` in CI) |
| The mock's whole-week shift | [mock_time_shift.py](../data-ingestion/google-workspace/google-workspace-mock-server/mock_time_shift.py) |
| History replay through the API's own writes | [api/app/demo_history.py](../api/app/demo_history.py) |
| Demo stack overlay | [compose.demo.yaml](../compose.demo.yaml) |
| Live moment, break and undo | [demo/live_moment.py](../demo/live_moment.py), [demo/break_pipeline.sh](../demo/break_pipeline.sh) |
| What the analytics mean | [docs/contracts/gold-analytics-v1.md](contracts/gold-analytics-v1.md) |
