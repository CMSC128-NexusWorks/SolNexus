"""Google Calendar event -> the version record bronze.raw_calendar_events stores (SNX-72).

Pure functions: no database, no network. The rules come from docs/contracts/google-calendar-v1.md:

- **External attendees** are attendees whose email domain is not one of SolTech's (GOOGLE_INTERNAL_DOMAINS, or a
  subdomain). Organizer and room/resource attendees never count as external. An event with no external attendee
  does not qualify for ingestion (the store also keeps later versions of events it already holds).
- **Identity** (external_participant_id): for a Calendly booking, the **invitee** who filled in SolTech's form, even
  when guests were added; otherwise the single external attendee; None when neither identifies exactly one person
  (resolution then reports incomplete_source_identity). Guests never become the identity.
- **Calendly form answers** (Name, Email, Clinic/Hospital Name, Cellphone/Contact Number, guests) are parsed from the
  event description into parsed_payload["calendly"]: a query aid, while the description inside raw_payload stays the
  evidence. The description layout is ASSUMED until the SNX-72 live check on SolTech's account; it is read only
  here, so a different real layout changes this module alone.
- **Times**: an all-day event starts at midnight of its date in the event's (else the calendar's) time zone, with
  all_day recorded in parsed_payload. A cancellation arrives in Google's minimal form (ID and status guaranteed,
  times and attendees often absent), so its times may be None.

A version that cannot be turned into a record (no ID or etag, an unknown time zone, an end before its start) raises
CalendarEventUnusable; the store quarantines it so one bad event cannot block the sync token.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from services.gmail_parsing import canonical_address

SOURCE_CHANNEL = "google_calendar"
EVENT_STATUSES = frozenset({"confirmed", "tentative", "cancelled"})
# Calendly ends every event description it writes with this line; it marks the event as a booking.
CALENDLY_MARKER = "Powered by Calendly.com"
# Form answers by the line label in the description (assumed layout, see the module docstring).
CALENDLY_FIELDS = {
    "Invitee": "invitee_name",
    "Invitee Email": "invitee_email",
    "Clinic/Hospital Name": "clinic_name",
    "Cellphone/Contact Number": "contact_number",
}


class CalendarEventUnusable(Exception):
    """This event version cannot be stored as a record; the caller quarantines it. Messages carry no content."""


@dataclass(frozen=True)
class CalendarEventVersion:
    """One version of one event, ready for bronze.raw_calendar_events (fields mirror its columns)."""

    source_account_id: str
    source_calendar_id: str
    source_event_id: str
    source_etag: str
    source_updated_at: datetime | None
    event_status: str
    external_participant_id: str | None
    starts_at: datetime | None
    ends_at: datetime | None
    event_timezone: str | None
    # The event JSON as received: the evidence of record.
    raw_payload: dict[str, Any]
    # Query aid (title, all_day, organizer, attendees, Calendly answers); not evidence.
    parsed_payload: dict[str, Any] = field(default_factory=dict)
    # Every external attendee, canonical. Decides selection; not stored as a column.
    external_attendees: tuple[str, ...] = ()

    @property
    def qualifies(self) -> bool:
        """At least one external attendee: the selection rule for an event bronze does not hold yet."""
        return bool(self.external_attendees)


@dataclass(frozen=True)
class QuarantinedCalendarEvent:
    """A version that could not be stored, for bronze.quarantined_calendar_events."""

    source_account_id: str
    source_calendar_id: str
    source_event_id: str
    source_etag: str | None
    # "<stage>:<exception class>", e.g. "parse_error:CalendarEventUnusable". Never event content.
    reason: str
    payload: dict[str, Any] | None


def parse_calendar_event(
    event: dict[str, Any],
    account_email: str,
    calendar_id: str,
    calendar_time_zone: str | None,
    internal_domains: frozenset[str],
) -> CalendarEventVersion:
    """Turn one events.list item into a version record, or raise CalendarEventUnusable."""
    event_id = event.get("id")
    etag = event.get("etag")
    if not event_id:
        raise CalendarEventUnusable("event without an id")
    if not etag:
        # The etag is half of bronze's version key. Google's minimal cancelled form may lack it.
        raise CalendarEventUnusable("event without an etag")
    status = event.get("status") or "confirmed"  # Google omits status on some confirmed events
    if status not in EVENT_STATUSES:
        raise CalendarEventUnusable("unknown event status")

    attendees = [_attendee(a) for a in event.get("attendees") or [] if a.get("email")]
    # The connected account is always internal, whatever GOOGLE_INTERNAL_DOMAINS says, as in Gmail selection
    # (SyncSettings.selection_for): it appears as an ordinary attendee on events it was invited to, and must never
    # be taken for a prospect. Google also marks the calendar owner's own entry with self: true.
    account = canonical_address(account_email)
    external = tuple(
        dict.fromkeys(
            a["email"]
            for a in attendees
            if not a["organizer"]
            and not a["resource"]
            and not a["self"]
            and a["email"] != account
            and not _is_internal(a["email"], internal_domains)
        )
    )
    calendly = _calendly_answers(event.get("description"))
    starts_at, all_day, event_tz = _event_time(event.get("start"), calendar_time_zone)
    ends_at, _, _ = _event_time(event.get("end"), calendar_time_zone)
    if status != "cancelled" and starts_at is None:
        raise CalendarEventUnusable("live event without a start")
    if starts_at and ends_at and ends_at < starts_at:
        raise CalendarEventUnusable("event ends before it starts")

    parsed: dict[str, Any] = {
        "title": event.get("summary"),
        "all_day": all_day,
        "organizer": canonical_address(event["organizer"]["email"])
        if event.get("organizer", {}).get("email")
        else None,
        "attendees": [{"email": a["email"], "response_status": a["response_status"]} for a in attendees],
    }
    if calendly is not None:
        parsed["calendly"] = calendly

    return CalendarEventVersion(
        source_account_id=canonical_address(account_email),
        source_calendar_id=calendar_id,
        source_event_id=event_id,
        source_etag=etag,
        source_updated_at=_timestamp(event.get("updated")),
        event_status=status,
        external_participant_id=_identity(calendly, external),
        starts_at=starts_at,
        ends_at=ends_at,
        event_timezone=event_tz,
        raw_payload=event,
        parsed_payload=parsed,
        external_attendees=external,
    )


def quarantine_record(
    event: dict[str, Any], account_email: str, calendar_id: str, error: Exception
) -> QuarantinedCalendarEvent | None:
    """The quarantine row for an unusable version, or None when it has no ID to key it by (nothing to record)."""
    event_id = event.get("id") if isinstance(event, dict) else None
    if not event_id:
        return None
    return QuarantinedCalendarEvent(
        source_account_id=canonical_address(account_email),
        source_calendar_id=calendar_id,
        source_event_id=event_id,
        source_etag=event.get("etag") or None,
        reason=f"parse_error:{type(error).__name__}",
        payload=event,
    )


def _attendee(attendee: dict[str, Any]) -> dict[str, Any]:
    return {
        "email": canonical_address(attendee["email"]),
        "response_status": attendee.get("responseStatus"),
        "organizer": bool(attendee.get("organizer")),
        "resource": bool(attendee.get("resource")),
        # Google's flag for the entry of the calendar's own account.
        "self": bool(attendee.get("self")),
    }


def _is_internal(email: str, internal_domains: frozenset[str]) -> bool:
    """SolTech's own address: its domain is an internal domain or a subdomain of one."""
    domain = email.rpartition("@")[2]
    return any(domain == d or domain.endswith("." + d) for d in internal_domains)


def _identity(calendly: dict[str, Any] | None, external: tuple[str, ...]) -> str | None:
    """The invitee for a Calendly booking (never a guest), else the single external attendee, else None."""
    invitee = (calendly or {}).get("invitee_email")
    if invitee and invitee in external:
        return invitee
    return external[0] if len(external) == 1 else None


def _calendly_answers(description: str | None) -> dict[str, Any] | None:
    """SolTech's booking form answers from a Calendly description, or None when it is not a Calendly booking.

    Google may store the description as HTML (<br>, links), so line breaks are restored and tags removed first.
    Missing answers stay None rather than failing the event: the booking itself is still evidence.
    """
    if not description or CALENDLY_MARKER not in description:
        return None
    text = re.sub(r"<br\s*/?>", "\n", description, flags=re.IGNORECASE)
    text = html.unescape(re.sub(r"<[^>]+>", "", text))
    lines = [line.strip() for line in text.splitlines()]
    answers: dict[str, Any] = dict.fromkeys(CALENDLY_FIELDS.values())
    guests: list[str] = []
    in_guests = False
    for line in lines:
        if in_guests:
            if line and "@" in line and ": " not in line:
                guests.append(canonical_address(line))
                continue
            in_guests = False
        label, sep, value = line.partition(": ")
        if line == "Guests:":
            in_guests = True
        elif sep and label in CALENDLY_FIELDS and value.strip():
            answers[CALENDLY_FIELDS[label]] = value.strip()
    if answers["invitee_email"]:
        answers["invitee_email"] = canonical_address(answers["invitee_email"])
    answers["guests"] = guests
    return answers


def _event_time(
    value: dict[str, Any] | None, calendar_time_zone: str | None
) -> tuple[datetime | None, bool, str | None]:
    """(instant, all_day, time zone) of an event start or end; (None, False, None) when absent."""
    if not value:
        return None, False, None
    zone_name = value.get("timeZone") or calendar_time_zone
    if "dateTime" in value:
        instant = _timestamp(value["dateTime"])
        if instant is None:
            raise CalendarEventUnusable("unreadable event time")
        return instant, False, zone_name
    if "date" in value:
        if not zone_name:
            raise CalendarEventUnusable("all-day event without a time zone")
        try:
            zone = ZoneInfo(zone_name)
            day = date.fromisoformat(value["date"])
        except (ZoneInfoNotFoundError, ValueError) as exc:
            raise CalendarEventUnusable("unreadable all-day date or time zone") from exc
        return datetime.combine(day, time(0), tzinfo=zone), True, zone_name
    return None, False, None


def _timestamp(value: str | None) -> datetime | None:
    """An RFC 3339 timestamp with offset, as an aware datetime; None when absent or unreadable."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else None
