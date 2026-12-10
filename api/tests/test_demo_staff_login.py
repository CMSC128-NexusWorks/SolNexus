"""The demo stack's fixed staff password (SNX-67): app.auth.staff.ensure_staff_password and app.demo_staff_login.

Runs against the migrated test database. The demo-database guard is pointed at that database's name, the same way
test_demo_history.py does, because tests never connect to solnexus_demo.
"""

import pytest
from sqlalchemy import text

from app.auth.staff import ensure_staff_password
from app.db import engine
from app.demo_staff_login import apply_demo_staff_login

DEMO_EMAIL = "staff@example.test"
DEMO_PASSWORD = "example-only"
DEMO_ENV = {"DEMO_TOOLS_ENABLED": "true", "DEMO_STAFF_EMAIL": DEMO_EMAIL, "DEMO_STAFF_PASSWORD": DEMO_PASSWORD}


@pytest.fixture
def test_database():
    with engine.connect() as conn:
        return conn.execute(text("SELECT current_database()")).scalar_one()


def login(client, email, password):
    return client.post("/api/v1/auth/login", json={"email": email, "password": password})


def test_ensure_creates_a_missing_account(client, run_sql):
    with engine.begin() as conn:
        assert ensure_staff_password(conn, DEMO_EMAIL, DEMO_PASSWORD) is True

    assert len(run_sql("SELECT 1 FROM app.staff_users")) == 1
    assert login(client, DEMO_EMAIL, DEMO_PASSWORD).status_code == 200


def test_ensure_leaves_a_matching_account_and_its_sessions_alone(signed_in, staff):
    # The point of ensure over set: running it on every `compose up` must not sign the presenter out.
    with engine.begin() as conn:
        assert ensure_staff_password(conn, staff["email"], staff["password"]) is False

    assert signed_in.get("/api/v1/auth/session").status_code == 200


def test_ensure_restores_a_changed_password(client, staff):
    with engine.begin() as conn:
        assert ensure_staff_password(conn, staff["email"], "the fixed demo password") is True

    assert login(client, staff["email"], staff["password"]).status_code == 401
    assert login(client, staff["email"], "the fixed demo password").status_code == 200


def test_ensure_reactivates_a_deactivated_account(client, staff, run_sql):
    run_sql("UPDATE app.staff_users SET is_active = false")

    with engine.begin() as conn:
        assert ensure_staff_password(conn, staff["email"], staff["password"]) is True

    assert login(client, staff["email"], staff["password"]).status_code == 200


def test_service_sets_the_password_then_is_a_no_op_on_the_next_up(client, test_database):
    first_code, first_message = apply_demo_staff_login(engine.begin, DEMO_ENV, allowed_database=test_database)
    second_code, second_message = apply_demo_staff_login(engine.begin, DEMO_ENV, allowed_database=test_database)

    assert (first_code, second_code) == (0, 0)
    assert "now uses" in first_message and "nothing changed" in second_message
    assert DEMO_PASSWORD not in first_message + second_message
    assert login(client, DEMO_EMAIL, DEMO_PASSWORD).status_code == 200


def test_service_defaults_to_staff_at_example_test(client, test_database):
    environ = {key: value for key, value in DEMO_ENV.items() if key != "DEMO_STAFF_EMAIL"}

    exit_code, _ = apply_demo_staff_login(engine.begin, environ, allowed_database=test_database)

    assert exit_code == 0
    assert login(client, "staff@example.test", DEMO_PASSWORD).status_code == 200


def test_service_without_a_password_changes_nothing_and_succeeds(run_sql, test_database):
    environ = {"DEMO_TOOLS_ENABLED": "true"}

    exit_code, message = apply_demo_staff_login(engine.begin, environ, allowed_database=test_database)

    assert exit_code == 0
    assert "not set" in message
    assert run_sql("SELECT 1 FROM app.staff_users") == []


def test_service_reports_every_config_problem_at_once(run_sql, test_database):
    environ = {"DEMO_STAFF_EMAIL": "owner@soltech.example.com", "DEMO_STAFF_PASSWORD": "tiny-pass"}

    exit_code, message = apply_demo_staff_login(engine.begin, environ, allowed_database=test_database)

    assert exit_code == 1
    assert "DEMO_TOOLS_ENABLED" in message
    assert ".test domain" in message
    assert "at least 12 characters" in message
    assert "tiny-pass" not in message  # the password itself is never printed
    assert run_sql("SELECT 1 FROM app.staff_users") == []


def test_service_refuses_any_database_but_the_demo_one(run_sql):
    exit_code, message = apply_demo_staff_login(engine.begin, DEMO_ENV)  # default: only solnexus_demo

    assert exit_code == 1
    assert "solnexus_demo" in message
    assert run_sql("SELECT 1 FROM app.staff_users") == []
