"""Master startup settings: every problem at once, ASCII-only, secrets never shown, strict outside local/ci/dev."""

from __future__ import annotations

import io
import json

import pytest

from master_settings import (
    GOOGLE_GMAIL_API_ROOT,
    collect_settings_or_problems,
    format_startup_report,
    load_master_settings_or_exit,
)

SECRET_TOKEN = "s3cr3t-token-value-0123456789-abcdefgh"
DATABASE_URL = "postgresql://solnexus:db-password-xyz@postgres:5432/solnexus"


@pytest.fixture
def token_file(tmp_path):
    path = tmp_path / "google-token.json"
    path.write_text(json.dumps({"client_id": "id", "client_secret": "secret", "refresh_token": "refresh"}))
    return path


def environment(token_file, **overrides) -> dict[str, str]:
    base = {
        "MASTER_ENVIRONMENT": "local",
        "DATABASE_URL": DATABASE_URL,
        "MASTER_API_TOKEN": SECRET_TOKEN,
        "GOOGLE_TOKEN_FILE": str(token_file),
        "GOOGLE_ACCOUNT_EMAIL": "Sales@SolTech.example.test",
        # Required outside local/ci/dev (SNX-72), so a complete configuration always names it.
        "GOOGLE_INTERNAL_DOMAINS": "soltech.example.test",
    }
    return {**base, **overrides}


def variables(problems) -> set[str]:
    return {problem.variable for problem in problems}


def test_minimal_local_settings_are_valid_and_default_to_real_google(token_file):
    settings, problems = collect_settings_or_problems(environment(token_file))

    assert problems == []
    assert settings.gmail_api_root == GOOGLE_GMAIL_API_ROOT and settings.token_uri.startswith("https://oauth2.")
    assert not settings.is_production_like


def test_secrets_never_appear_in_the_settings_repr(token_file):
    settings, _ = collect_settings_or_problems(environment(token_file))

    assert SECRET_TOKEN not in repr(settings) and "db-password-xyz" not in repr(settings)


def test_every_problem_is_reported_at_once(token_file, tmp_path):
    _, problems = collect_settings_or_problems(
        {
            "MASTER_ENVIRONMENT": "production",
            "DATABASE_URL": "mysql://nope",
            "GOOGLE_TOKEN_FILE": str(tmp_path / "missing.json"),
            "MASTER_DB_POOL_SIZE": "0",
        }
    )

    assert variables(problems) >= {
        "GOOGLE_ACCOUNT_EMAIL",
        "MASTER_ENVIRONMENT",
        "DATABASE_URL",
        "MASTER_API_TOKEN",
        "GOOGLE_TOKEN_FILE",
        "MASTER_DB_POOL_SIZE",
    }


def test_report_is_ascii_grouped_with_a_fix_each_and_hides_secrets(token_file):
    _, problems = collect_settings_or_problems(
        environment(token_file, MASTER_ENVIRONMENT="prod", MASTER_API_TOKEN="change-me", DATABASE_URL="nope:pässword")
    )

    report = format_startup_report(problems)

    assert report.isascii() and "Nothing was started" in report
    assert "change-me" not in report and "pässword" not in report and "nope" not in report
    assert report.count("    fix: ") == len(problems)


@pytest.mark.parametrize("token", ["short", "change-me-0123456789-0123456789-0123456789", "x" * 31])
def test_weak_or_placeholder_tokens_are_refused_outside_local_ci_dev(token_file, token):
    _, problems = collect_settings_or_problems(
        environment(token_file, MASTER_ENVIRONMENT="prod", MASTER_API_TOKEN=token)
    )

    assert variables(problems) == {"MASTER_API_TOKEN"}


def test_short_tokens_are_accepted_locally_but_a_token_is_always_required(token_file):
    local, local_problems = collect_settings_or_problems(environment(token_file, MASTER_API_TOKEN="dev"))
    _, missing = collect_settings_or_problems(environment(token_file, MASTER_API_TOKEN=""))

    assert local_problems == [] and local.api_token == "dev"
    assert variables(missing) == {"MASTER_API_TOKEN"}


def test_local_may_point_at_the_mock_google_server(token_file):
    settings, problems = collect_settings_or_problems(
        environment(
            token_file,
            GOOGLE_GMAIL_API_ROOT="http://google-workspace-mock:8090/gmail/v1/users/me/",
            GOOGLE_TOKEN_URI="http://google-workspace-mock:8090/token",
        )
    )

    assert problems == []
    assert settings.gmail_api_root == "http://google-workspace-mock:8090/gmail/v1/users/me"  # trailing / dropped


@pytest.mark.parametrize(
    "address",
    [
        "http://google-workspace-mock:8090/token",  # the mock
        "http://oauth2.googleapis.com/token",  # Google, but not https
        "https://oauth2.googleapis.com.attacker.example.test/token",  # look-alike host
    ],
)
def test_production_refuses_any_token_endpoint_but_googles_over_https(token_file, address):
    token = "a-long-random-production-token-0123456789"
    _, problems = collect_settings_or_problems(
        environment(token_file, MASTER_ENVIRONMENT="prod", MASTER_API_TOKEN=token, GOOGLE_TOKEN_URI=address)
    )

    assert variables(problems) == {"GOOGLE_TOKEN_URI"}


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("not json", "cannot be read as JSON (JSONDecodeError)"),
        (json.dumps({"client_id": "id"}), "missing field(s): client_secret, refresh_token"),
    ],
)
def test_token_file_must_be_an_authorized_user_file(tmp_path, content, expected):
    path = tmp_path / "token.json"
    path.write_text(content)

    _, problems = collect_settings_or_problems(environment(path))

    assert [p.problem for p in problems if p.variable == "GOOGLE_TOKEN_FILE"] == [expected]


def test_invalid_settings_print_the_report_and_exit_1(tmp_path):
    stderr = io.StringIO()

    with pytest.raises(SystemExit) as exit_info:
        load_master_settings_or_exit({"GOOGLE_TOKEN_FILE": str(tmp_path / "missing.json")}, stderr=stderr)

    assert exit_info.value.code == 1 and "configuration is invalid" in stderr.getvalue()


def test_account_is_lowercased_and_gmail_selection_defaults_match_the_old_dag(token_file):
    settings, _ = collect_settings_or_problems(environment(token_file, GMAIL_LABEL_ID=""))

    assert settings.google_account_email == "sales@soltech.example.test"
    assert settings.gmail_label_id is None and settings.gmail_backfill_query == "newer_than:30d"
    assert settings.max_concurrent_scans == 2


@pytest.mark.parametrize("value", ["", "not-an-email", "sales@localhost"])
def test_account_must_be_an_email_address(token_file, value):
    _, problems = collect_settings_or_problems(environment(token_file, GOOGLE_ACCOUNT_EMAIL=value))

    assert variables(problems) == {"GOOGLE_ACCOUNT_EMAIL"}


@pytest.mark.parametrize(("pool_size", "scans", "accepted"), [("3", "1", True), ("4", "2", True), ("3", "2", False)])
def test_the_pool_must_leave_connections_for_api_requests_beyond_running_scans(token_file, pool_size, scans, accepted):
    # Each running scan holds a connection for its whole run; polls and readiness need at least two more.
    settings, problems = collect_settings_or_problems(
        environment(token_file, MASTER_DB_POOL_SIZE=pool_size, MASTER_MAX_CONCURRENT_SCANS=scans)
    )

    assert (settings is not None) is accepted
    assert accepted or variables(problems) == {"MASTER_DB_POOL_SIZE"}


# --- calendar settings (SNX-72) ---


def test_locally_the_internal_domain_defaults_to_the_accounts_and_the_calendar_to_primary(token_file):
    settings, problems = collect_settings_or_problems(environment(token_file, GOOGLE_INTERNAL_DOMAINS=""))

    assert problems == []
    assert settings.google_internal_domains == frozenset({"soltech.example.test"})
    assert (settings.google_calendar_id, settings.calendar_backfill_days) == ("primary", 90)


def test_internal_domains_are_read_lowercase_and_may_be_several(token_file):
    settings, _ = collect_settings_or_problems(
        environment(token_file, GOOGLE_INTERNAL_DOMAINS="SolTech.example.test, @branch.soltech.example.test")
    )

    assert settings.google_internal_domains == frozenset({"soltech.example.test", "branch.soltech.example.test"})


def test_production_requires_internal_domains_instead_of_guessing(token_file):
    _, problems = collect_settings_or_problems(
        environment(token_file, MASTER_ENVIRONMENT="production", GOOGLE_INTERNAL_DOMAINS="")
    )

    assert "GOOGLE_INTERNAL_DOMAINS" in variables(problems)


@pytest.mark.parametrize("value", ["soltech", "sales@soltech.example.test", "soltech.example.test,,", "a b.test"])
def test_entries_that_are_not_domains_are_refused(token_file, value):
    _, problems = collect_settings_or_problems(environment(token_file, GOOGLE_INTERNAL_DOMAINS=value))

    assert variables(problems) == {"GOOGLE_INTERNAL_DOMAINS"}


@pytest.mark.parametrize("value", ["0", "4000", "ninety"])
def test_the_calendar_backfill_must_be_a_sensible_number_of_days(token_file, value):
    _, problems = collect_settings_or_problems(environment(token_file, GOOGLE_CALENDAR_BACKFILL_DAYS=value))

    assert variables(problems) == {"GOOGLE_CALENDAR_BACKFILL_DAYS"}


def test_a_shared_calendar_can_be_chosen(token_file):
    settings, _ = collect_settings_or_problems(
        environment(token_file, GOOGLE_CALENDAR_ID="bookings@group.calendar.google.com")
    )

    assert settings.google_calendar_id == "bookings@group.calendar.google.com"


# --- Gmail selection settings (SNX-77) ---


def test_selection_settings_default_to_none(token_file):
    settings, _ = collect_settings_or_problems(environment(token_file))

    assert settings.gmail_excluded_senders == frozenset() and settings.gmail_include_label_id is None


def test_excluded_senders_are_addresses_or_domains_lowercased(token_file):
    settings, _ = collect_settings_or_problems(
        environment(
            token_file, GMAIL_EXCLUDED_SENDERS="Billing@CloudHost-Vendor.example.test, medtech-expo.example.test"
        )
    )

    assert settings.gmail_excluded_senders == frozenset(
        {"billing@cloudhost-vendor.example.test", "medtech-expo.example.test"}
    )


@pytest.mark.parametrize(
    "value", ["vendor", "@vendor.example.test", "a b.example.test", "x@@y.example.test", "a,,b.test"]
)
def test_excluded_senders_that_match_nothing_are_refused(token_file, value):
    _, problems = collect_settings_or_problems(environment(token_file, GMAIL_EXCLUDED_SENDERS=value))

    assert variables(problems) == {"GMAIL_EXCLUDED_SENDERS"}


def test_the_include_label_is_a_label_id(token_file):
    settings, _ = collect_settings_or_problems(environment(token_file, GMAIL_INCLUDE_LABEL_ID=" Label_12 "))

    assert settings.gmail_include_label_id == "Label_12"
