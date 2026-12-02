"""The replay job's calendar phase (SNX-74): confirming a person re-resolves their calendar events too.

All data is synthetic. The person is test_leads.inquiry()'s lead (lead@example.test on synthetic-mailbox); their
bookings are stored and resolved as the master stores them (test_lead_meetings helpers).
"""

from sqlalchemy import text

from app.leads.replay import process_batch
from test_lead_meetings import booking, resolve
from test_leads import confirmation, db, inquiry  # noqa: F401 - db is a fixture

PERSON = "lead@example.test"


def resolution(conn, event_id):
    return (
        conn.execute(
            text("SELECT * FROM app.calendar_event_resolutions WHERE source_event_id = :event"), {"event": event_id}
        )
        .mappings()
        .one()
    )


def audit_events(conn, event_id):
    return (
        conn.execute(
            text("SELECT * FROM app.calendar_event_resolution_events WHERE source_event_id = :event"),
            {"event": event_id},
        )
        .mappings()
        .all()
    )


def confirm(client, identity, question, reply):
    response = client.post(f"/api/v1/inquiries/{identity}/confirm-clinic", json=confirmation(question, reply))
    assert response.status_code == 200, response.text
    return response.json()


def test_confirming_a_person_links_their_bookings_with_an_audit_event(db, signed_in, staff):
    identity, _, question, reply = inquiry(db)
    version, event_id = booking(db, PERSON, 4)
    resolve(db, version, event_id)  # the master found no clinic for them: needs_review, no_match

    confirmed = confirm(signed_in, identity, question, reply)

    linked = resolution(db, event_id)
    assert (linked["resolution_status"], str(linked["clinic_id"])) == ("linked", confirmed["clinic_id"])
    assert str(linked["resolved_by"]) == staff["user_id"]
    [event] = audit_events(db, event_id)
    assert (event["old_status"], event["new_status"], str(event["new_clinic_id"])) == (
        "needs_review",
        "linked",
        confirmed["clinic_id"],
    )
    assert event["mapping_id"] is not None and event["reason"] == "Staff-confirmed exact source replay"
    job = db.execute(
        text("SELECT state, phase FROM app.identity_replay_jobs WHERE job_id = :id"),
        {"id": confirmed["reevaluation_job_id"]},
    ).one()
    assert tuple(job) == ("complete", "calendar")  # a small history finishes inside the confirming request


def test_competing_evidence_and_another_persons_booking_are_left_alone(db, signed_in):
    identity, _, question, reply = inquiry(db)
    disputed, disputed_event = booking(db, PERSON, 4)
    db.execute(
        text(
            """INSERT INTO app.calendar_event_resolutions
               (source_account_id, source_calendar_id, source_event_id, basis_raw_calendar_event_id,
                resolution_status, review_reason)
               VALUES ('synthetic-mailbox', 'primary', :event, :version, 'needs_review', 'conflicting_evidence')"""
        ),
        dict(event=disputed_event, version=disputed),
    )
    # A booking that first named this person, then (a later version) someone else: it is not theirs any more.
    first, moved_event = booking(db, PERSON, 6)
    resolve(db, first, moved_event)
    db.execute(
        text(
            """INSERT INTO bronze.raw_calendar_events
               (source_account_id, source_calendar_id, source_event_id, source_etag, source_updated_at, event_status,
                external_participant_id, starts_at, ends_at, event_timezone, raw_payload, parsed_payload)
               SELECT source_account_id, source_calendar_id, source_event_id, 'later-etag',
                      source_updated_at + interval '1 hour', 'confirmed', 'someone.else@example.test',
                      starts_at, ends_at, event_timezone, raw_payload, parsed_payload
               FROM bronze.raw_calendar_events WHERE raw_calendar_event_id = :first"""
        ),
        {"first": first},
    )

    confirm(signed_in, identity, question, reply)

    assert resolution(db, disputed_event)["review_reason"] == "conflicting_evidence"
    assert resolution(db, moved_event)["resolution_status"] == "needs_review"
    assert audit_events(db, disputed_event) == [] and audit_events(db, moved_event) == []


def test_the_calendar_phase_resumes_from_its_cursor_in_bounded_batches(db, signed_in):
    identity, _, question, reply = inquiry(db)
    events = []
    for days in range(1, 6):
        version, event_id = booking(db, PERSON, days)
        resolve(db, version, event_id)
        events.append(event_id)
    confirmed = confirm(signed_in, identity, question, reply)
    # Undo what the confirming request already did, to replay the calendar phase in small batches.
    db.execute(
        text(
            """UPDATE app.identity_replay_jobs SET state = 'pending', completed_at = NULL, phase = 'calendar',
               after_calendar_id = NULL, after_event_id = NULL WHERE job_id = :id"""
        ),
        {"id": confirmed["reevaluation_job_id"]},
    )
    db.execute(
        text(
            """UPDATE app.calendar_event_resolutions SET clinic_id = NULL, resolution_status = 'needs_review',
               review_reason = 'no_match', resolved_by = NULL, resolved_at = NULL
               WHERE source_event_id = ANY(:events)"""
        ),
        {"events": events},
    )

    batches = 0
    while process_batch(db, confirmed["reevaluation_job_id"], limit=2):
        batches += 1

    assert batches == 3  # 2 + 2 + 1 events, then the job is complete
    assert all(resolution(db, event_id)["resolution_status"] == "linked" for event_id in events)
