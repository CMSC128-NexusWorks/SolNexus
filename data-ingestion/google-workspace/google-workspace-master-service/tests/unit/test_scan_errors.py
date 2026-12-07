"""How scan failures are classified and summarized (pure functions: no database, no network)."""

from __future__ import annotations

import pytest
from psycopg2 import errors

from services.calendar_sync import CalendarAccountMismatch
from services.gmail_client import HistoryExpired
from services.google_api import GoogleAuthError, GooglePolicyError, GoogleQuotaExhausted, GoogleRetriesExhausted
from services.scan_runner import AccountMismatch, TokenFileUnusable, error_code_for, summarize_scan_error


@pytest.mark.parametrize(
    ("exc", "code"),
    [
        (GoogleAuthError("OAuth refresh failed"), "auth_required"),
        (GooglePolicyError("Gmail refused the request (403 domainPolicy)"), "permission_denied"),
        (GoogleQuotaExhausted("Gmail quota used up (403 dailyLimitExceeded)"), "quota_exhausted"),
        (GoogleRetriesExhausted("gave up after 5 retries (503 backendError)"), "retries_exhausted"),
        (AccountMismatch("wrong mailbox"), "account_mismatch"),
        (CalendarAccountMismatch("wrong calendar"), "account_mismatch"),
        (TokenFileUnusable("the Google token file is unusable (FileNotFoundError)"), "auth_required"),
        # HistoryExpired never reaches here (the sync falls back to a full sync), but if it did it is unexpected.
        (HistoryExpired("expired"), "internal_error"),
        (KeyError("historyId"), "internal_error"),
    ],
)
def test_each_failure_maps_to_its_fixed_error_code(exc, code):
    assert error_code_for(exc) == code


def test_google_errors_are_summarized_as_written_since_they_carry_no_content():
    summary = summarize_scan_error(GooglePolicyError("Gmail refused the request (403 domainPolicy)"))

    assert summary == "GooglePolicyError: Gmail refused the request (403 domainPolicy)"


def test_quoted_values_in_other_errors_are_masked():
    summary = summarize_scan_error(ValueError("bad address 'lead@clinic.example.test' in \"Subject: hello\""))

    assert "example.test" not in summary and "hello" not in summary
    assert summary == "ValueError: bad address <redacted> in <redacted>"


def test_database_errors_keep_only_class_and_sqlstate():
    exc = errors.CheckViolation('new row violates check constraint "x" DETAIL: Failing row contains (secret)')

    summary = summarize_scan_error(exc)

    assert "secret" not in summary and summary.startswith("CheckViolation")


def test_summaries_are_one_line_and_bounded():
    summary = summarize_scan_error(RuntimeError("first line\nsecond line " + "x" * 1000))

    assert "\n" not in summary and "second line" not in summary and len(summary) <= 300
