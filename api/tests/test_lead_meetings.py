"""Lead meetings in the API (SNX-74, google-calendar-v1.md "API and dashboard").

next_meeting_at is read live: a booking counts for a clinic only while the event's resolution is linked to it AND the
active mapping for its identity key names it, so revoking the mapping hides the meeting before silver is rebuilt.
The follow-up signals and an inquiry's booking-form proposal come from silver.leads as of the last publication.
All data is synthetic (example.test addresses, placeholder numbers).
"""

import json
import re
from datetime import datetime
from uuid import uuid4

from sqlalchemy import text

from app.leads.repository import SUGGESTED_ACTION_RANK

from test_leads import clinic, db, inquiry, publish  # noqa: F401 - db is a fixture

ACCOUNT = "synthetic-mailbox"


def booking(conn, participant, days, *, status="confirmed", clinic_name=None, event_id=None):
    """One stored version of a Calendly booking starting in `days` days; returns (version id, event id)."""
    event_id = event_id or f"evt-{uuid4().hex[:10]}"
    calendly = {"invitee_email": participant}
    if clinic_name:
        calendly.update(clinic_name=clinic_name, invitee_name="Dana Example", contact_number="0900-000-0002")
    version = conn.execute(
        text(
            """INSERT INTO bronze.raw_calendar_events
               (source_account_id, source_calendar_id, source_event_id, source_etag, source_updated_at, event_status,
                external_participant_id, starts_at, ends_at, event_timezone, raw_payload, parsed_payload)
               VALUES (:account, 'primary', :event, :etag, now(), :status, :participant,
                       now() + make_interval(days => :days), now() + make_interval(days => :days, mins => 30),
                       'Asia/Manila', '{}'::jsonb, jsonb_build_object('calendly', CAST(:calendly AS jsonb)))
               RETURNING raw_calendar_event_id"""
        ),
        dict(
            account=ACCOUNT,
            event=event_id,
            etag=uuid4().hex,
            status=status,
            participant=participant,
            days=days,
            calendly=json.dumps(calendly),
        ),
    ).scalar_one()
    return str(version), event_id


def resolve(conn, version, event_id, clinic_id=None):
    """The event's resolution as the master writes it: linked to a clinic, or awaiting review (no match)."""
    conn.execute(
        text(
            """INSERT INTO app.calendar_event_resolutions
               (source_account_id, source_calendar_id, source_event_id, basis_raw_calendar_event_id,
                clinic_id, resolution_status, review_reason)
               VALUES (:account, 'primary', :event, :version, :clinic,
                       CASE WHEN :linked THEN 'linked' ELSE 'needs_review' END,
                       CASE WHEN :linked THEN NULL ELSE 'no_match' END)"""
        ),
        dict(account=ACCOUNT, event=event_id, version=version, clinic=clinic_id, linked=clinic_id is not None),
    )


def mapping(conn, participant, clinic_id, actor):
    return conn.execute(
        text(
            """INSERT INTO app.clinic_source_identities
               (source_channel, source_account_id, external_participant_id, clinic_id, confirmed_by, reason)
               VALUES ('gmail', :account, :participant, :clinic, :actor, 'Staff-confirmed for a synthetic test')
               RETURNING mapping_id"""
        ),
        dict(account=ACCOUNT, participant=participant, clinic=clinic_id, actor=actor),
    ).scalar_one()


def booked_clinic(conn, actor, participant="booker@example.test"):
    """A clinic whose contact booked three demos: one ahead, one ahead but cancelled, one held yesterday."""
    clinic_id = clinic(conn, name="Booked Test Clinic")
    mapping(conn, participant, clinic_id, actor)
    events = {}
    for label, days, status in (("next", 5, "confirmed"), ("sooner_cancelled", 2, "cancelled"), ("held", -1, "confirmed")):
        version, event_id = booking(conn, participant, days, status=status)
        resolve(conn, version, event_id, clinic_id)
        events[label] = event_id
    return clinic_id, events


def starts_at(conn, event_id):
    return conn.execute(
        text("SELECT starts_at FROM bronze.raw_calendar_events WHERE source_event_id = :event"), {"event": event_id}
    ).scalar_one()


def test_a_clinic_row_shows_its_next_live_meeting_and_its_follow_up_signals(db, signed_in, staff):
    clinic_id, events = booked_clinic(db, staff["user_id"])
    publish(db)

    row = signed_in.get(f"/api/v1/leads/{clinic_id}").json()

    # The cancelled booking is sooner, and the held one is past: neither is next.
    assert datetime.fromisoformat(row["next_meeting_at"]) == starts_at(db, events["next"])
    assert (row["intent"], row["suggested_action"]) == ("demo_booked", "demo_upcoming")
    assert row["proposed_clinic_name"] is None and row["proposal_source"] is None


def test_revoking_the_mapping_hides_the_meeting_before_silver_is_rebuilt(db, signed_in, staff):
    clinic_id, _ = booked_clinic(db, staff["user_id"])
    publish(db)
    db.execute(
        text("UPDATE app.clinic_source_identities SET revoked_at = now(), revoked_by = :actor, revoke_reason = 'test' "
             "WHERE clinic_id = :clinic"),
        dict(actor=staff["user_id"], clinic=clinic_id),
    )

    row = signed_in.get(f"/api/v1/leads/{clinic_id}").json()

    assert row["next_meeting_at"] is None  # live link check; silver still holds the old link until the next run


def test_a_booking_inquiry_shows_the_forms_proposal_with_a_confirm_action(db, signed_in):
    participant = "dana@brightside.example.test"
    version, event_id = booking(db, participant, 3, clinic_name="Brightside Family Clinic")
    resolve(db, version, event_id)
    identity = db.execute(
        text(
            """INSERT INTO app.lead_inquiries
               (source_channel, source_account_id, external_participant_id, origin_raw_calendar_event_id, email)
               VALUES ('gmail', :account, :participant, :version, :participant) RETURNING inquiry_id"""
        ),
        dict(account=ACCOUNT, participant=participant, version=version),
    ).scalar_one()
    publish(db)

    found = signed_in.get("/api/v1/leads", params={"q": "brightside family"}).json()["items"]

    assert [row["lead_id"] for row in found] == [str(identity)]  # searchable by the proposed name
    row = found[0]
    assert row["clinic_name"] is None and row["clinic_name_state"] == "unknown"  # a proposal, never the name
    assert row["next_action"] == "confirm_proposed_name"
    assert (row["proposed_clinic_name"], row["proposed_contact_person"], row["proposed_contact_number"]) == (
        "Brightside Family Clinic",
        "Dana Example",
        "0900-000-0002",
    )
    assert row["proposal_source"] == "booking_form"
    assert row["next_meeting_at"] is not None and row["intent"] == "demo_booked"


def test_an_email_inquiry_keeps_the_email_to_ask_action(db, signed_in):
    identity, *_ = inquiry(db)
    publish(db)

    row = signed_in.get(f"/api/v1/leads/{identity}").json()

    assert row["next_action"] == "request_clinic_name"
    assert row["proposed_clinic_name"] is None and row["next_meeting_at"] is None
    assert row["intent"] == "email_inquiry"  # its own inbound messages count now (SNX-73)


# --- GET /api/v1/leads/{lead_id}/meetings ---


def meetings_of(client, lead_id, **params):
    response = client.get(f"/api/v1/leads/{lead_id}/meetings", params=params)
    assert response.status_code == 200, response.text
    return response.json()


def test_a_clinics_meetings_come_upcoming_first_then_the_rest_latest_first(db, signed_in, staff):
    clinic_id, events = booked_clinic(db, staff["user_id"])
    publish(db)

    page = meetings_of(signed_in, clinic_id)

    by_id = {item["meeting_id"]: item for item in page["items"]}
    order = [(item["status"], datetime.fromisoformat(item["starts_at"])) for item in page["items"]]
    assert order == [
        ("scheduled", starts_at(db, events["next"])),  # upcoming
        ("cancelled", starts_at(db, events["sooner_cancelled"])),  # the rest, latest first: cancelled included
        ("scheduled", starts_at(db, events["held"])),
    ]
    assert page["clinic_id"] == str(clinic_id) and page["next_cursor"] is None and "published_at" in page
    item = next(iter(by_id.values()))
    # Only the contract's fields: no titles, descriptions, guests, links or attendee addresses.
    assert set(item) == {
        "meeting_id", "status", "starts_at", "ends_at", "event_timezone", "booked_at", "last_changed_at",
        "reschedule_count", "is_calendly", "booking_event_id", "proposed_clinic_name",
    }
    assert all(item["proposed_clinic_name"] is None for item in page["items"])  # a clinic is already named


def test_a_revoked_mapping_hides_the_clinics_meetings_at_once(db, signed_in, staff):
    clinic_id, _ = booked_clinic(db, staff["user_id"])
    publish(db)
    db.execute(
        text("UPDATE app.clinic_source_identities SET revoked_at = now(), revoked_by = :actor, revoke_reason = 'test' "
             "WHERE clinic_id = :clinic"),
        dict(actor=staff["user_id"], clinic=clinic_id),
    )

    assert meetings_of(signed_in, clinic_id)["items"] == []


def test_an_inquirys_meetings_carry_the_booking_evidence_and_the_forms_proposal(db, signed_in):
    participant = "dana@brightside.example.test"
    version, event_id = booking(db, participant, 3, clinic_name="Brightside Family Clinic")
    resolve(db, version, event_id)
    identity = db.execute(
        text(
            """INSERT INTO app.lead_inquiries
               (source_channel, source_account_id, external_participant_id, origin_raw_calendar_event_id, email)
               VALUES ('gmail', :account, :participant, :version, :participant) RETURNING inquiry_id"""
        ),
        dict(account=ACCOUNT, participant=participant, version=version),
    ).scalar_one()
    publish(db)

    page = meetings_of(signed_in, identity)

    assert page["clinic_id"] is None
    [item] = page["items"]
    assert (item["booking_event_id"], item["proposed_clinic_name"]) == (version, "Brightside Family Clinic")
    assert item["is_calendly"] is True and item["status"] == "scheduled"


def test_meetings_page_with_a_cursor_in_a_stable_order(db, signed_in, staff):
    clinic_id, _ = booked_clinic(db, staff["user_id"])
    publish(db)
    everything = [item["meeting_id"] for item in meetings_of(signed_in, clinic_id)["items"]]

    seen, cursor = [], None
    while True:
        page = meetings_of(signed_in, clinic_id, limit=1, **({"cursor": cursor} if cursor else {}))
        seen += [item["meeting_id"] for item in page["items"]]
        cursor = page["next_cursor"]
        if not cursor:
            break

    assert seen == everything and len(seen) == 3


def test_a_cursor_from_another_lead_or_a_missing_lead_is_refused(db, signed_in, staff):
    clinic_id, _ = booked_clinic(db, staff["user_id"])
    other, _ = booked_clinic(db, staff["user_id"], participant="other@example.test")
    publish(db)
    cursor = meetings_of(signed_in, clinic_id, limit=1)["next_cursor"]

    stolen = signed_in.get(f"/api/v1/leads/{other}/meetings", params={"cursor": cursor})
    missing = signed_in.get(f"/api/v1/leads/{uuid4()}/meetings")

    assert stolen.status_code == 422 and stolen.json()["error"]["code"] == "invalid_cursor"
    assert missing.status_code == 404


# --- GET /api/v1/leads/suggested (SNX-75) ---


def test_the_suggested_rank_follows_the_contracts_rule_order():
    # Every action silver can produce needs a rank: an unranked one would sort as NULL and break keyset paging.
    pairs = re.findall(r"WHEN '(\w+)' THEN '(\d)'", SUGGESTED_ACTION_RANK)

    assert [code for code, _ in sorted(pairs, key=lambda pair: pair[1])] == [
        "demo_upcoming",
        "demo_cancelled",
        "demo_follow_up",
        "reply_owed",
        "suggest_close",
        "prospect_quiet",
    ]
    assert [rank for _, rank in pairs] == ["1", "2", "3", "4", "5", "6"]


def test_suggested_follow_ups_list_leads_with_a_suggestion_in_the_rules_order(db, signed_in, staff):
    clinic_id, _ = booked_clinic(db, staff["user_id"])  # an upcoming demo: demo_upcoming
    identity, *_ = inquiry(db)  # the lead wrote last: reply_owed
    quiet = clinic(db, name="No Evidence Clinic")  # nothing to suggest
    publish(db)

    first = signed_in.get("/api/v1/leads/suggested", params={"limit": 1}).json()
    second = signed_in.get(
        "/api/v1/leads/suggested", params={"limit": 1, "cursor": first["next_cursor"]}
    ).json()

    rows = first["items"] + second["items"]
    assert [(row["lead_id"], row["suggested_action"]) for row in rows] == [
        (str(clinic_id), "demo_upcoming"),
        (str(identity), "reply_owed"),
    ]
    assert second["next_cursor"] is None and "published_at" in first
    assert quiet not in {row["lead_id"] for row in rows}


def test_a_lead_closed_since_the_last_publication_leaves_suggested_follow_ups_at_once(db, signed_in, staff):
    clinic_id, _ = booked_clinic(db, staff["user_id"])
    publish(db)
    closed = signed_in.patch(
        f"/api/v1/clinics/{clinic_id}",
        # Accepting "suggest close" closes as lost, no response (gold-analytics-v1.md).
        json={
            "version": 1, "status_code": "closed", "close_outcome": "lost", "lost_reason": "no_response",
            "reason": "Accepted suggested follow-up: Consider closing",
        },
    )
    assert closed.status_code == 200, closed.text

    listed = signed_in.get("/api/v1/leads/suggested").json()["items"]

    assert str(clinic_id) not in {row["lead_id"] for row in listed}  # silver still says demo_upcoming
