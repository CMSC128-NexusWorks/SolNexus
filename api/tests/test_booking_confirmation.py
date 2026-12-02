"""Confirming a booking inquiry with its booking as evidence (SNX-74, google-calendar-v1.md "API and dashboard").

Demo bookers often never email, so the question-and-reply evidence could never close their inquiries. The booking
form's clinic name is the prospect's own answer and plays the reply's role. All data is synthetic.
"""

import json
from pathlib import Path

from sqlalchemy import text

from test_lead_meetings import ACCOUNT, booking, meetings_of, resolve
from test_leads import db, inquiry, publish  # noqa: F401 - db is a fixture

PERSON = "dana@brightside.example.test"
FIXTURES = Path(__file__).resolve().parents[2] / "docs/contracts/fixtures/phase1-api-examples-v1.json"


def booking_inquiry(conn, clinic_name="Brightside Family Clinic"):
    """An inquiry opened by a Calendly booking; returns (inquiry id, booking version id, event id)."""
    version, event_id = booking(conn, PERSON, 3, clinic_name=clinic_name)
    resolve(conn, version, event_id)  # the master found no clinic: needs_review, no_match
    identity = conn.execute(
        text(
            """INSERT INTO app.lead_inquiries
               (source_channel, source_account_id, external_participant_id, origin_raw_calendar_event_id, email)
               VALUES ('gmail', :account, :participant, :version, :participant) RETURNING inquiry_id"""
        ),
        dict(account=ACCOUNT, participant=PERSON, version=version),
    ).scalar_one()
    return str(identity), version, event_id


def confirm_by_booking(client, identity, version, **changes):
    body = dict(
        version=1,
        clinic_name="Brightside Clinic",  # staff corrected the form's "Brightside Family Clinic"
        booking_event_id=version,
        confirm_source_mapping=True,
        reason="Staff reviewed the booking form's clinic name",
    )
    return client.post(f"/api/v1/inquiries/{identity}/confirm-clinic", json={**body, **changes})


def test_a_booking_confirms_the_inquiry_and_is_cited_as_the_evidence(db, signed_in):
    identity, version, event_id = booking_inquiry(db)

    response = confirm_by_booking(signed_in, identity, version)

    assert response.status_code == 200, response.text
    clinic = response.json()
    assert clinic["clinic_name"] == "Brightside Clinic" and clinic["record_type"] == "clinic"
    state = db.execute(text("SELECT state FROM app.lead_inquiries WHERE inquiry_id = :id"), {"id": identity}).scalar()
    assert state == "closed"
    # The audit cites the booking version, and only it.
    evidence = db.execute(
        text(
            """SELECT DISTINCT evidence_message_ids, evidence_calendar_event_ids FROM app.clinic_field_events
               WHERE field_name = 'clinic_name' AND (clinic_id = :clinic OR inquiry_id = :inquiry)"""
        ),
        dict(clinic=clinic["clinic_id"], inquiry=identity),
    ).all()
    assert [(row[0], [str(i) for i in row[1]]) for row in evidence] == [(None, [version])]
    # The booking itself is linked at once, and shows under the clinic after the next publication.
    linked = db.execute(
        text("SELECT resolution_status, clinic_id FROM app.calendar_event_resolutions WHERE source_event_id = :e"),
        {"e": event_id},
    ).one()
    assert (linked[0], str(linked[1])) == ("linked", clinic["clinic_id"])
    publish(db)
    assert [item["booking_event_id"] for item in meetings_of(signed_in, clinic["clinic_id"])["items"]] == [version]


def test_exactly_one_kind_of_evidence_is_accepted(db, signed_in):
    identity, version, _ = booking_inquiry(db)
    _, _, question, reply = inquiry(db)
    expected = json.loads(FIXTURES.read_text())["booking_inquiry"]["two_kinds_of_evidence_error"]["error"]

    both = confirm_by_booking(signed_in, identity, version, question_message_id=question, reply_message_id=reply)
    neither = confirm_by_booking(signed_in, identity, version, booking_event_id=None)

    for response in (both, neither):
        assert response.status_code == 422
        assert {k: response.json()["error"][k] for k in ("code", "message")} == {
            "code": expected["code"],
            "message": expected["message"],
        }


def test_someone_elses_booking_or_a_booking_without_a_clinic_name_is_not_evidence(db, signed_in):
    identity, _, _ = booking_inquiry(db)
    stranger, _ = booking(db, "someone.else@example.test", 2, clinic_name="Other Clinic")
    unnamed, _ = booking(db, PERSON, 4)  # this person's, but the form gave no clinic name

    for version in (stranger, unnamed):
        response = confirm_by_booking(signed_in, identity, version)
        assert response.status_code == 422 and response.json()["error"]["code"] == "invalid_evidence"


def test_a_disputed_booking_blocks_the_confirmation_and_changes_nothing(db, signed_in):
    identity, version, event_id = booking_inquiry(db)
    db.execute(
        text(
            "UPDATE app.calendar_event_resolutions SET review_reason = 'conflicting_evidence' "
            "WHERE source_event_id = :event"
        ),
        {"event": event_id},
    )

    response = confirm_by_booking(signed_in, identity, version)

    assert response.status_code == 409 and response.json()["error"]["code"] == "identity_conflict"
    state = db.execute(text("SELECT state FROM app.lead_inquiries WHERE inquiry_id = :id"), {"id": identity}).scalar()
    assert state == "open"
