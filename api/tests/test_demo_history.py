"""The demo history replay (app.demo_history): guards, whole-week shift, historical times through the real writes,
and idempotent reruns. Synthetic rows only; everything is rolled back by test_leads' `db` fixture."""

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

import pytest
from sqlalchemy import text

from app.demo_history import DemoHistoryError, replay
from conftest import STAFF_EMAIL
from test_leads import db  # noqa: F401 - db is a fixture used by name

MANILA = timezone(timedelta(hours=8))
ENABLED = {"DEMO_TOOLS_ENABLED": "true"}
# The dataset's time of the reference message; bronze has it two weeks later, as if the mock shifted it.
DATASET_T0 = datetime(2026, 6, 9, 9, 0, tzinfo=MANILA)
SHIFT = timedelta(weeks=2)


def bronze_message(conn, source_id, direction, at, participant):
    return conn.execute(
        text("""INSERT INTO bronze.raw_messages
          (source_channel,source_account_id,source_message_id,external_participant_id,direction,source_event_at,
           raw_payload_bytes,parsed_payload)
          VALUES('gmail','synthetic-mailbox',:id,:participant,:direction,:at,'{}'::bytea,'{}'::jsonb)
          RETURNING raw_message_id"""),
        dict(id=source_id, participant=participant, direction=direction, at=at),
    ).scalar_one()


def open_inquiry(conn, origin, participant):
    return conn.execute(
        text("""INSERT INTO app.lead_inquiries
          (source_channel,source_account_id,external_participant_id,origin_raw_message_id,email)
          VALUES('gmail','synthetic-mailbox',:participant,:origin,:participant) RETURNING inquiry_id"""),
        dict(origin=origin, participant=participant),
    ).scalar_one()


@pytest.fixture
def demo(db):  # noqa: F811 - the imported fixture, used by name
    """Two synthetic leads ingested as the demo mock would (shifted two weeks), and a history for them."""
    first, second = "owner@bayanihan-demo.example.test", "admin@sinag-demo.example.test"
    origin = bronze_message(db, "dm-901-01", "inbound", DATASET_T0 + SHIFT, first)
    bronze_message(db, "dm-901-02", "outbound", DATASET_T0 + SHIFT + timedelta(hours=2), first)
    bronze_message(db, "dm-901-03", "inbound", DATASET_T0 + SHIFT + timedelta(hours=5), first)
    first_inquiry = open_inquiry(db, origin, first)
    second_origin = bronze_message(db, "dm-902-01", "inbound", DATASET_T0 + SHIFT + timedelta(days=1), second)
    second_inquiry = open_inquiry(db, second_origin, second)
    history = {
        "clock_reference": {"message_id": "dm-901-01", "sent_at": DATASET_T0.isoformat()},
        "leads": {
            "L901": {"email": first, "clinic_name": "Bayanihan Demo Clinic", "channel": "email"},
            "L902": {"email": second, "clinic_name": "Sinag Demo Clinic", "channel": "email"},
        },
        "actions": [
            {"id": "a0001", "lead": "L901", "at": (DATASET_T0 + timedelta(hours=6)).isoformat(), "kind": "confirm",
             "note": "Clinic name from the lead's reply", "clinic_name": "Bayanihan Demo Clinic",
             "evidence": {"question": "dm-901-02", "reply": "dm-901-03"}},
            {"id": "a0002", "lead": "L901", "at": (DATASET_T0 + timedelta(days=1)).isoformat(), "kind": "status",
             "note": "Demo booked", "status_code": "awaiting_demo", "next_action_date": "2026-06-12"},
            {"id": "a0003", "lead": "L901", "at": (DATASET_T0 + timedelta(days=9)).isoformat(), "kind": "status",
             "note": "Signed", "status_code": "closed", "close_outcome": "won"},
            {"id": "a0004", "lead": "L902", "at": (DATASET_T0 + timedelta(days=20)).isoformat(),
             "kind": "close_inquiry", "note": "No answer after two follow-ups", "lost_reason": "no_response"},
        ],
    }
    database = db.execute(text("SELECT current_database()")).scalar_one()

    @contextmanager
    def savepoint():
        with db.begin_nested():
            yield db

    def run(history=history, environ=ENABLED, allowed=database):
        return replay(savepoint, history, STAFF_EMAIL, environ=environ, allowed_database=allowed)

    return dict(run=run, history=history, first=first_inquiry, second=second_inquiry, db=db)


def test_replays_staff_actions_at_their_historical_times_moved_by_the_dataset_shift(demo):
    summary = demo["run"]()

    assert (summary.applied, summary.skipped, summary.shift_weeks) == (4, 0, 2)
    db = demo["db"]
    clinic = db.execute(
        text("""SELECT c.clinic_id, c.created_at, c.status_code, c.close_outcome, c.next_action_date
          FROM app.lead_inquiries i JOIN app.clinics c ON c.clinic_id = i.confirmed_clinic_id
          WHERE i.inquiry_id = :id"""),
        {"id": demo["first"]},
    ).mappings().one()
    assert clinic["created_at"] == DATASET_T0 + timedelta(hours=6) + SHIFT
    assert (clinic["status_code"], clinic["close_outcome"]) == ("closed", "won")
    # Dates move by the same whole weeks, so "due Friday" is still a Friday.
    assert clinic["next_action_date"] == date(2026, 6, 26)
    events = db.execute(
        text("""SELECT new_status_code, outcome, recorded_at FROM app.clinic_status_events
          WHERE clinic_id = :id ORDER BY recorded_at"""),
        {"id": clinic["clinic_id"]},
    ).all()
    assert [(e.new_status_code, e.outcome) for e in events] == [("awaiting_demo", None), ("closed", "won")]
    assert [e.recorded_at for e in events] == [DATASET_T0 + timedelta(days=d) + SHIFT for d in (1, 9)]
    lost = db.execute(
        text("SELECT state, close_outcome, lost_reason, closed_at FROM app.lead_inquiries WHERE inquiry_id = :id"),
        {"id": demo["second"]},
    ).one()
    assert tuple(lost) == ("closed", "lost", "no_response", DATASET_T0 + timedelta(days=20) + SHIFT)


def test_a_rerun_skips_what_is_already_applied(demo):
    demo["run"]()

    again = demo["run"]()

    assert (again.applied, again.skipped) == (0, 4)


@pytest.mark.parametrize(
    ("environ", "allowed", "expected"),
    [
        ({}, None, "DEMO_TOOLS_ENABLED"),
        (ENABLED, "solnexus_demo", "only written to 'solnexus_demo'"),
    ],
)
def test_refuses_outside_the_demo_stack_or_database(demo, environ, allowed, expected):
    kwargs = {"environ": environ} | ({"allowed": allowed} if allowed else {})

    with pytest.raises(DemoHistoryError, match=expected):
        demo["run"](**kwargs)


def test_refuses_a_history_that_is_not_shifted_by_whole_weeks(demo):
    history = dict(demo["history"])
    history["clock_reference"] = {"message_id": "dm-901-01", "sent_at": (DATASET_T0 - timedelta(days=3)).isoformat()}

    with pytest.raises(DemoHistoryError, match="not a whole number of weeks"):
        demo["run"](history=history)


def test_reports_the_apis_refusal_by_action_and_code(demo):
    history = dict(demo["history"])
    # The reply is not later than the question: the confirmation's own evidence rule refuses it.
    bad = dict(history["actions"][0], evidence={"question": "dm-901-03", "reply": "dm-901-02"})
    history["actions"] = [bad]

    with pytest.raises(DemoHistoryError, match=r"a0001 \(confirm\) refused: invalid_evidence"):
        demo["run"](history=history)
