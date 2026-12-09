# Release regression on the frozen candidate (SNX-44)

**Date:** 2026-12-09
**Candidate:** `main` at `23d07f8`. That's after #38 to #42: the Sol design, the closed-lead archive, import review, lead export and UI verification.
**Outcome:** **GO for the Phase 1 code**, on synthetic data. One defect was found and fixed (SNX-84). Three residual items are listed at the end.

This report replaces the "not run" sections for SNX-44 in PR #35. That PR was written in an environment that couldn't run anything. Everything below was run. Live Google accounts and a deployed host weren't part of this run: those stay with SNX-43, SNX-46, SNX-47 and SNX-76.

## 1. Every CI suite, on the candidate

These are the results of GitHub Actions run 48298886384 on `23d07f8`: a clean Ubuntu runner, throwaway Postgres and no secrets. Nothing was skipped. The Postgres-backed Airflow and Google Workspace tests ran against a real database.

| Suite | What it covers | Result |
|---|---|---|
| Frontend | Typecheck, lint, format check, vitest, production build | 18 files, **113 passed** |
| Backend | Migrations round-tripped, then the API against real Postgres | **266 passed** |
| Airflow | DAG wiring, failure recording, alert email rules | **132 passed** |
| Google Workspace | Master service lint and tests, then the demo dataset `--check` | **381 passed** |
| | Mock Google server unit tests | **163 passed** |
| | Contract tests: the master against the running mock | **31 passed** |
| dbt | Silver and gold built on an empty migrated database, plus data tests and unit tests | **52 + 54 + 15 PASS**, 0 errors |

The Google Workspace log contains Postgres `ERROR … violates check constraint` lines. These are the tests that prove the database refuses bad rows, not failures.

**Reproduced locally** on Windows 11 with Docker Desktop:
- The frontend checks pass: 113 tests and the build. Prettier reports differences only for CRLF line endings, because the checkout has `core.autocrlf=true`. With `--end-of-line auto` every file passes, and CI's Linux checkout passes `format:check`.
- The backend passes: **268 passed**, the 266 above plus the date-boundary test in section 3.

## 2. End to end on the running stack

I ran `demo/bootstrap.sh` on a fresh `solnexus_demo` database. It covers mock Google Workspace → master → bronze → Airflow → dbt silver → staff-history replay through the API → silver → gold → FastAPI → dashboard. The data is the synthetic six-month SolTech dataset.

| Step | Result |
|---|---|
| Ingest mail and bookings | 818 messages and 130 calendar events in bronze, none quarantined |
| First silver build | Published |
| Replay of staff actions | **Failed on Windows.** This is defect SNX-84 below. After the fix: 535 actions applied (123 confirmations, 386 status changes, 26 inquiries closed as lost) |
| Silver, then gold | Both published |
| Sign in against the real API | `POST /auth/login` 200, then the dashboard loads |
| All leads | 156 rows: 123 clinics and 33 inquiries (26 lost and 7 open), over 2 pages |
| Due today | 9 rows |
| Download leads | 200, an `.xlsx` of 18.6 KB |
| Pipeline status | Succeeded and not stale |
| Analytics | 200. The overview includes KPIs, funnel, channels, speed-to-lead, lost reasons, objections, heatmap and coverage |
| Live inquiry (`demo/live_moment.py`) | A new email from an invented clinic became an inquiry with "Clinic name unknown", listed under **Needs clinic name** |
| Live booking (`demo/live_moment.py --booking`) | A Calendly-style booking from the same person attached to the **same** inquiry. It shows the proposed name "Dalisay Maternity Clinic", the meeting time and the `confirm_proposed_name` action, and `clinic_name` stays blank |

## 3. The scenarios the ticket names

| Scenario | Executed evidence |
|---|---|
| **Duplicate replay** | **Live:** I ran the whole bootstrap a second time. Bronze stayed at 818 messages and 130 events, and replaying the staff history again applied 0 of 535. **Tests:** `test_a_replayed_sync_stores_nothing_new`, `test_a_rerun_with_nothing_new_changes_nothing`, `test_a_replayed_page_stores_nothing_new`, `test_a_replayed_version_stores_nothing_and_a_new_etag_stores_a_new_version`, `test_history_gap_falls_back_to_a_full_resync_without_duplicates`, `test_an_expired_token_triggers_a_full_resync_without_duplicates`, `test_a_rerun_skips_what_is_already_applied`, `test_bounded_replay_resumes_and_preserves_conflicting_evidence`. |
| **Partial failures** | `test_a_failure_mid_run_keeps_committed_pages_and_saves_no_token` (a sync that dies mid-run keeps what it committed and resumes). Also `test_the_calendar_phase_resumes_from_its_cursor_in_bounded_batches`, `test_ingest_email_triggers_silver_and_records_failures`, `test_every_dag_fails_and_alerts_a_stuck_run_but_never_a_slow_healthy_one`, `test_a_task_failure_then_the_run_failing_sends_one_email` and `test_a_published_gold_with_a_missing_table_is_503_not_500`. In the UI, failed and stale pipeline states show their banners (SNX-45 evidence). |
| **Date boundaries** | **New:** `test_due_today_follows_the_manila_calendar_not_utc`. It freezes the clock at 23:59 and 00:30 Manila time; the second is still the previous day in UTC. A follow-up dated the 10th becomes due at Manila midnight, and one dated the 11th doesn't. I checked that the test bites: switching the due query to the UTC date fails it. **Existing:** `test_due_rules_and_readthrough` (overdue, today, future, closed and undated), `test_an_all_day_event_starts_at_midnight_in_the_calendars_time_zone`, `test_response_times_cover_the_requested_weeks_oldest_first`, and the dbt follow-up signal unit tests. |
| **Missing source data** | `test_message_deleted_after_listing_returns_none`, `test_a_booking_with_a_missing_answer_is_still_a_booking`, `test_an_invitee_missing_from_the_attendees_falls_back_to_the_single_external_rule`, `test_a_cancellation_of_an_event_never_stored_is_skipped`, `test_due_pagination_unknown_and_missing`, and `test_before_the_first_gold_build_every_section_is_empty_not_zero`. The contract's rule that a missing provider time stays null shows up live: open inquiries have no `last_contact_at` (see residual item 2). |
| **Cross-channel history** | **Live:** the email and the booking from one person landed on one inquiry (section 2). **Tests:** `test_create_reschedule_and_cancel_give_three_versions_and_one_resolution`, the dbt unit tests `meetings_fold_versions_into_one_row_per_event` and `interactions_attach_unlinked_mail_to_its_open_inquiry`, `test_revocation_hides_published_history_and_last_contact`, and `test_rows_from_both_sheets_naming_one_clinic_are_candidates_of_each_other`. |

## 4. Defects

### SNX-84: the demo bootstrap stopped at the staff-history replay on Windows (fixed)

| | |
|---|---|
| **Severity** | High for the demo, none for the product. The dashboard, API and pipeline were unaffected. |
| **Affected** | `docs/demo-runbook.md` setup (SNX-47 and SNX-67) |
| **Reproduction** | Run `DEMO_STAFF_PASSWORD=… demo/bootstrap.sh` in Git Bash on Windows |
| **Expected** | All 7 steps complete |
| **Actual** | Step 5 failed with `FileNotFoundError: 'C:/Program Files/Git/demo/soltech_demo_history.json'`. The demo was left with no staff history and no gold analytics. |
| **Cause** | Git Bash rewrites an argument that looks like a POSIX path into a Windows path before `docker.exe` receives it. The container path was the only such argument in the script. |
| **Fix** | `MSYS_NO_PATHCONV=1` on that one command. Linux and macOS ignore the variable. |
| **Verified** | The bootstrap was rerun from the top and all 7 steps passed. There's no automated test, because CI runs on Linux, where the bug can't occur. |

No other failure was observed, so no other defect records were created.

## 5. Fixed along the way: the demo runbook

- The runbook told the presenter to find the live inquiry in **Due today**. It appears in **Needs clinic name**, which is correct per the contract: it has no follow-up date yet. The runbook now says so.
- The runbook gained a recovery row for `Can't resolve '@fontsource-…'`. The demo laptop hit this: the Docker volume `web_node_modules` still held the packages from before #38 added the fonts, so the dashboard showed a build error instead of the sign-in page. The fix is documented in `web/README.md`, but the presenter reads the runbook.

## 6. Residual items (not blocking)

1. **Live Google and a deployed host are not covered here.** Google ran only through the mock and its contract tests. Real Gmail and Calendar runs stay with SNX-76 and SNX-43; hosting, HTTPS and rollback stay with SNX-47 and SNX-46.
2. **Open inquiries show "No dated contact".** The contract derives `last_contact_at` only from interactions linked to a clinic. So an inquiry whose first email has a timestamp still shows no last contact: 0 of 7 open inquiries have one, and all 123 clinics do. This behaves as the contract says. Whether inquiries should show their latest email is a product question for the Product Owner, not a bug fix.
3. **Performance wasn't graded.** No workload or latency target has been agreed (SNX-46). For reference only, the full demo bootstrap took about 15 minutes on a laptop. Response times weren't measured.

## Phase 2 extensions, checked separately

- **Gold analytics:** built and served, with every overview section present.
- **Alerting:** covered by the Airflow tests above. The live alert email (`demo/break_pipeline.sh`) wasn't triggered in this run.
- **AI enrichment:** not exercised live, because no `GEMINI_API_KEY` was configured. Its tests pass in the Airflow suite: provider calls, reruns and the synthetic-data guard.
