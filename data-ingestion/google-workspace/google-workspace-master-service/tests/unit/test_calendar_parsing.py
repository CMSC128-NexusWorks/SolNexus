"""Calendar event -> bronze version record (services.calendar_parsing): pure functions, no database, no network.

Events are in Google's events.list wire shape, with synthetic people (example.test) and placeholder numbers. The
Calendly description follows the layout the mock uses, which is assumed until the SNX-72 live check.
"""

from __future__ import annotations

from datetime import UTC, datetime

import pytest

from services.calendar_parsing import (
    CalendarEventUnusable,
    parse_calendar_event,
    quarantine_record,
)

ACCOUNT = "Sales@SolTech.example.test"
INTERNAL = frozenset({"soltech.example.test"})
INVITEE = "carlo.villanueva@villanuevamedical.example.test"
GUEST = "lisa.manager@villanuevamedical.example.test"

CALENDLY_DESCRIPTION = "\n".join(
    [
        "Event Name: 30 Minute Meeting",
        "",
        "Location: This is a Google Meet web conference.",
        "https://meet.example.test/sol-villanueva-demo",
        "",
        "Invitee: Carlo Villanueva",
        f"Invitee Email: {INVITEE.upper()}",
        "",
        "Guests:",
        GUEST,
        "",
        "Clinic/Hospital Name: Villanueva Medical Clinic (Iloilo City)",
        "Cellphone/Contact Number: 0917 000 0102",
        "",
        "Need to make changes to this event?",
        "Cancel: https://calendly.example.test/cancellations/villanueva-demo",
        "",
        "Powered by Calendly.com",
    ]
)


def booking(**changes) -> dict:
    """A Calendly booking with a guest, as Google lists it."""
    event = {
        "kind": "calendar#event",
        "id": "evt-calendly-villanueva-demo",
        "etag": '"3423000000000102"',
        "status": "confirmed",
        "updated": "2026-11-20T02:00:00.000Z",
        "summary": "30 Minute Meeting between SolTech Sales and Carlo Villanueva",
        "description": CALENDLY_DESCRIPTION,
        "organizer": {"email": "sales@soltech.example.test", "self": True},
        "attendees": [
            {"email": "sales@soltech.example.test", "organizer": True, "self": True, "responseStatus": "accepted"},
            {"email": "Carlo.Villanueva@VillanuevaMedical.example.test", "responseStatus": "accepted"},
            {"email": GUEST, "responseStatus": "needsAction"},
        ],
        "start": {"dateTime": "2026-12-03T17:00:00-08:00", "timeZone": "America/Los_Angeles"},
        "end": {"dateTime": "2026-12-03T17:30:00-08:00", "timeZone": "America/Los_Angeles"},
    }
    return {**event, **changes}


def parse(event: dict, calendar_time_zone: str | None = "Asia/Manila"):
    return parse_calendar_event(event, ACCOUNT, "primary", calendar_time_zone, INTERNAL)


# --- identity and selection ---


def test_a_booking_with_a_guest_is_keyed_by_the_invitee_never_the_guest():
    version = parse(booking())

    assert version.external_participant_id == INVITEE
    assert version.external_attendees == (INVITEE, GUEST) and version.qualifies


def test_a_non_calendly_event_with_one_external_attendee_uses_that_attendee():
    version = parse(booking(description="Onboarding call", attendees=booking()["attendees"][:2]))

    assert version.external_participant_id == INVITEE and "calendly" not in version.parsed_payload


def test_two_external_attendees_without_a_form_leave_the_identity_incomplete():
    version = parse(booking(description="A meeting someone set up by hand"))

    assert version.external_participant_id is None and version.qualifies  # still stored; resolution flags it


def test_an_invitee_missing_from_the_attendees_falls_back_to_the_single_external_rule():
    attendees = [booking()["attendees"][0], {"email": "someone.else@clinic.example.test"}]

    version = parse(booking(attendees=attendees))

    assert version.external_participant_id == "someone.else@clinic.example.test"


@pytest.mark.parametrize(
    "attendees",
    [
        [{"email": "sales@soltech.example.test", "organizer": True}, {"email": "dev@soltech.example.test"}],
        [{"email": "sales@soltech.example.test"}, {"email": "room-2f@resource.example.test", "resource": True}],
        [{"email": "sales@soltech.example.test"}, {"email": "ops@branch.soltech.example.test"}],  # subdomain
        [],
    ],
    ids=["internal-only", "room-resource", "internal-subdomain", "no-attendees"],
)
def test_events_without_an_external_attendee_do_not_qualify(attendees):
    version = parse(booking(description="Internal", attendees=attendees))

    assert version.qualifies is False and version.external_participant_id is None


@pytest.mark.parametrize(
    "account_entry",
    [
        {"email": "sales@soltech.example.test"},  # matched by address, whatever its case in the event
        {"email": "Sales@SolTech.example.test", "self": True},  # Google's own flag
    ],
    ids=["by-address", "self-flag"],
)
def test_the_connected_account_is_never_external_even_outside_the_internal_domains(account_entry):
    # SolTech's mailbox on a domain GOOGLE_INTERNAL_DOMAINS does not list, invited (not organizing) by a staff member.
    attendees = [{"email": "staff@soltech-hq.example.test", "organizer": True}, account_entry]
    event = booking(description="Internal", attendees=attendees)

    version = parse_calendar_event(event, ACCOUNT, "primary", "Asia/Manila", frozenset({"soltech-hq.example.test"}))

    assert version.qualifies is False and version.external_participant_id is None


def test_an_external_organizer_does_not_count_as_external():
    attendees = [{"email": "owner@clinic.example.test", "organizer": True}, {"email": "sales@soltech.example.test"}]

    assert parse(booking(description="Their invite", attendees=attendees)).qualifies is False


# --- Calendly form answers ---


def test_the_booking_forms_answers_are_parsed_into_the_query_aid():
    version = parse(booking())

    assert version.parsed_payload["calendly"] == {
        "invitee_name": "Carlo Villanueva",
        "invitee_email": INVITEE,
        "clinic_name": "Villanueva Medical Clinic (Iloilo City)",
        "contact_number": "0917 000 0102",
        "guests": [GUEST],
    }


def test_an_html_description_is_read_like_plain_text():
    html_description = CALENDLY_DESCRIPTION.replace("\n", "<br>").replace("&", "&amp;")

    version = parse(booking(description=html_description))

    assert version.parsed_payload["calendly"]["clinic_name"] == "Villanueva Medical Clinic (Iloilo City)"


def test_a_booking_with_a_missing_answer_is_still_a_booking():
    description = CALENDLY_DESCRIPTION.replace("Cellphone/Contact Number: 0917 000 0102", "")

    answers = parse(booking(description=description)).parsed_payload["calendly"]

    assert answers["contact_number"] is None and answers["clinic_name"]


# --- times ---


def test_times_keep_their_offset_and_the_event_time_zone():
    version = parse(booking())

    assert version.starts_at == datetime(2026, 12, 4, 1, 0, tzinfo=UTC)
    assert version.ends_at == datetime(2026, 12, 4, 1, 30, tzinfo=UTC)
    assert version.event_timezone == "America/Los_Angeles"
    assert version.source_updated_at == datetime(2026, 11, 20, 2, 0, tzinfo=UTC)


def test_an_all_day_event_starts_at_midnight_in_the_calendars_time_zone():
    version = parse(booking(start={"date": "2026-12-07"}, end={"date": "2026-12-08"}))

    assert version.starts_at == datetime(2026, 12, 6, 16, 0, tzinfo=UTC)  # 00:00 in Manila
    assert version.parsed_payload["all_day"] is True and version.event_timezone == "Asia/Manila"


def test_a_cancellation_in_googles_minimal_form_is_a_version_without_times():
    minimal = {"kind": "calendar#event", "id": "evt-calendly-villanueva-demo", "etag": '"9"', "status": "cancelled"}

    version = parse(minimal)

    assert (version.event_status, version.starts_at, version.ends_at) == ("cancelled", None, None)
    assert version.qualifies is False  # the store keeps it anyway when it already holds the event


# --- the record ---


def test_the_record_keeps_the_event_as_received_and_canonical_keys():
    event = booking()

    version = parse(event)

    assert version.raw_payload is event
    assert version.source_account_id == "sales@soltech.example.test"
    assert (version.source_calendar_id, version.source_event_id) == ("primary", "evt-calendly-villanueva-demo")
    assert version.parsed_payload["organizer"] == "sales@soltech.example.test"


# --- unusable versions ---


@pytest.mark.parametrize(
    ("changes", "message"),
    [
        ({"id": None}, "without an id"),
        ({"etag": None}, "without an etag"),
        ({"status": "deleted"}, "unknown event status"),
        ({"start": None}, "without a start"),
        ({"end": {"dateTime": "2026-12-03T16:00:00-08:00"}}, "ends before it starts"),
        ({"start": {"date": "2026-12-07", "timeZone": "Mars/Olympus"}}, "time zone"),
        ({"start": {"dateTime": "not a time"}}, "unreadable event time"),
    ],
)
def test_unusable_versions_are_refused_without_their_content(changes, message):
    with pytest.raises(CalendarEventUnusable, match=message) as exc_info:
        parse(booking(**changes))

    assert "villanueva" not in str(exc_info.value).lower()  # messages never carry event content


def test_an_unusable_version_becomes_a_quarantine_record_keyed_like_bronze():
    event = booking(etag=None)

    record = quarantine_record(event, ACCOUNT, "primary", CalendarEventUnusable("event without an etag"))

    assert record.source_account_id == "sales@soltech.example.test" and record.source_etag is None
    assert record.reason == "parse_error:CalendarEventUnusable" and record.payload is event


def test_a_version_without_an_id_cannot_be_quarantined():
    assert quarantine_record({"status": "confirmed"}, ACCOUNT, "primary", CalendarEventUnusable("x")) is None
