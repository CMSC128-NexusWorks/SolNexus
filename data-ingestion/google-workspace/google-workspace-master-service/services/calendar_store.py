"""Write calendar event versions to bronze and their per-event resolution to app, one page per transaction (SNX-72).

The calendar counterpart of message_store, following docs/contracts/google-calendar-v1.md:

- **Selection.** A version is stored when it qualifies (an external attendee) **or** when bronze already holds its
  event: once stored, every later version is stored, so a cancellation in Google's minimal form (no attendees) is
  still recorded. A version that never qualified is skipped and counted, not stored.
- **Replay.** bronze.raw_calendar_events is unique on (account, calendar, event ID, etag) and the insert uses
  ON CONFLICT DO NOTHING: a retried page stores nothing twice.
- **Resolution, per event.** The first stored version resolves the event through the Gmail identity key of the same
  account, and a booking from an unknown invitee opens a "Clinic name unknown" inquiry (or joins the one already
  open for that person). A later version re-resolves only when it is **live and names a different invitee**: a
  reschedule or a cancellation does not change who booked. A staff decision (resolved_by set) is never overwritten.
  Every change writes calendar_event_resolution_events in the same transaction.
- **Atomicity.** The page, its decisions and (on the last page) the sync token commit together. A version that
  PostgreSQL rejects is rolled back to a per-version savepoint and quarantined, so one bad event cannot block the
  sync token. Connection-level errors are not caught: they abort the page, and the scan retries it.
"""

from __future__ import annotations

import logging
from collections import Counter
from collections.abc import Iterable
from typing import Any

import psycopg2
from psycopg2.extensions import connection as Connection
from psycopg2.extensions import cursor as Cursor
from psycopg2.extras import Json

from services.calendar_parsing import CalendarEventVersion, QuarantinedCalendarEvent
from services.checkpoints import Checkpoint, save_checkpoint
from services.identity_lookup import active_mappings, candidate_clinics, jsonb_safe
from services.message_resolution import Resolution, decide

log = logging.getLogger(__name__)

# Calendar bookings resolve through the Gmail identity key of the same Google account (identity contract).
IDENTITY_CHANNEL = "gmail"


def store_calendar_page(
    conn: Connection,
    items: Iterable[CalendarEventVersion | QuarantinedCalendarEvent],
    job_run_id: str,
    checkpoint: Checkpoint | None = None,
) -> Counter[str]:
    """Store one page atomically; returns counts per outcome plus 'inquiries_opened' and 're_resolved'.

    job_run_id identifies the scan in app.calendar_event_resolution_events (the system actor).
    """
    counts: Counter[str] = Counter()
    try:
        with conn.cursor() as cur:
            for item in items:
                if isinstance(item, QuarantinedCalendarEvent):
                    _quarantine(cur, item, job_run_id)
                    counts["quarantined"] += 1
                else:
                    counts.update(_store_or_quarantine(cur, item, job_run_id))
            if checkpoint is not None:
                save_checkpoint(cur, checkpoint)
        conn.commit()
    except BaseException:
        conn.rollback()
        raise
    return counts


def _store_or_quarantine(cur: Cursor, version: CalendarEventVersion, job_run_id: str) -> Counter[str]:
    """store_version inside a savepoint; a data-level rejection quarantines just this version."""
    cur.execute("SAVEPOINT store_calendar_event")
    try:
        outcome = store_version(cur, version, job_run_id)
    except (psycopg2.DataError, psycopg2.IntegrityError) as exc:
        # About this version, not the database: a value or constraint PostgreSQL refused.
        cur.execute("ROLLBACK TO SAVEPOINT store_calendar_event")
        _quarantine(cur, _quarantine_record(version, f"db_rejected:{type(exc).__name__}"), job_run_id)
        return Counter(quarantined=1)
    cur.execute("RELEASE SAVEPOINT store_calendar_event")
    return outcome


def store_version(cur: Cursor, version: CalendarEventVersion, job_run_id: str) -> Counter[str]:
    """Insert one version (if selected) and keep its event's resolution current. Returns its counts."""
    if not version.qualifies and not _event_is_stored(cur, version):
        return Counter(skipped_not_selected=1)
    cur.execute(
        """
        INSERT INTO bronze.raw_calendar_events (
            source_account_id, source_calendar_id, source_event_id, source_etag, source_updated_at, event_status,
            external_participant_id, starts_at, ends_at, event_timezone, raw_payload, parsed_payload
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT ON CONSTRAINT raw_calendar_events_version_key DO NOTHING
        RETURNING raw_calendar_event_id
        """,
        (
            version.source_account_id,
            version.source_calendar_id,
            version.source_event_id,
            version.source_etag,
            version.source_updated_at,
            version.event_status,
            version.external_participant_id,
            version.starts_at,
            version.ends_at,
            version.event_timezone,
            Json(jsonb_safe(version.raw_payload)),
            Json(jsonb_safe(version.parsed_payload)),
        ),
    )
    row = cur.fetchone()
    if row is None:
        return Counter(already_stored=1)  # an ordinary replay: the etag says it is the same version
    counts = Counter(inserted=1)
    counts.update(_resolve(cur, version, row[0], job_run_id))
    return counts


def _event_is_stored(cur: Cursor, version: CalendarEventVersion) -> bool:
    """Whether bronze already holds any version of this event (served by raw_calendar_events_event_idx)."""
    cur.execute(
        """
        SELECT EXISTS (
            SELECT 1 FROM bronze.raw_calendar_events
            WHERE source_account_id = %s AND source_calendar_id = %s AND source_event_id = %s
        )
        """,
        (version.source_account_id, version.source_calendar_id, version.source_event_id),
    )
    return cur.fetchone()[0]


def _resolve(cur: Cursor, version: CalendarEventVersion, version_id: Any, job_run_id: str) -> Counter[str]:
    """Create the event's resolution, or re-resolve it when a live version names a different invitee."""
    key = (version.source_account_id, version.source_calendar_id, version.source_event_id)
    cur.execute(
        """
        SELECT r.basis_raw_calendar_event_id, r.clinic_id, r.resolution_status, r.resolved_by,
               basis.external_participant_id
        FROM app.calendar_event_resolutions r
        JOIN bronze.raw_calendar_events basis ON basis.raw_calendar_event_id = r.basis_raw_calendar_event_id
        WHERE r.source_account_id = %s AND r.source_calendar_id = %s AND r.source_event_id = %s
        FOR UPDATE OF r
        """,
        key,
    )
    current = cur.fetchone()
    if current is not None:
        old_basis, old_clinic, old_status, resolved_by, basis_participant = current
        if (
            version.event_status == "cancelled"  # a cancellation does not change who booked
            # A live version without an invitee (the organizer removed every external attendee) names nobody
            # else, so it changes nothing either: the decision stays with the version that named the person,
            # and a later version naming them again matches that basis instead of re-resolving.
            or version.external_participant_id is None
            or version.external_participant_id == basis_participant
            or resolved_by is not None  # a staff decision is never overwritten by ingestion
        ):
            return Counter()

    resolution = _decide(cur, version)
    if current is None:
        cur.execute(
            """
            INSERT INTO app.calendar_event_resolutions (
                source_account_id, source_calendar_id, source_event_id, basis_raw_calendar_event_id,
                clinic_id, resolution_status, review_reason
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (*key, version_id, resolution.clinic_id, resolution.status, resolution.review_reason),
        )
        old_basis = old_clinic = old_status = None
        reason = resolution.review_reason or "confirmed_source_identity"
    else:
        cur.execute(
            """
            UPDATE app.calendar_event_resolutions
            SET basis_raw_calendar_event_id = %s, clinic_id = %s, resolution_status = %s, review_reason = %s
            WHERE source_account_id = %s AND source_calendar_id = %s AND source_event_id = %s
            """,
            (version_id, resolution.clinic_id, resolution.status, resolution.review_reason, *key),
        )
        reason = "external_attendee_changed"
    cur.execute(
        """
        INSERT INTO app.calendar_event_resolution_events (
            source_account_id, source_calendar_id, source_event_id, old_basis_raw_calendar_event_id,
            new_basis_raw_calendar_event_id, mapping_id, old_clinic_id, new_clinic_id, old_status, new_status,
            reason, job_run_id
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        """,
        (
            *key,
            old_basis,
            version_id,
            resolution.mapping_id,
            old_clinic,
            resolution.clinic_id,
            old_status,
            resolution.status,
            reason,
            job_run_id,
        ),
    )
    counts = Counter(re_resolved=1) if current is not None else Counter()
    if resolution.review_reason == "no_match" and _open_inquiry(cur, version, version_id):
        counts["inquiries_opened"] += 1
    return counts


def _decide(cur: Cursor, version: CalendarEventVersion) -> Resolution:
    """The message rules, applied to the booking's invitee under the Gmail identity key."""
    participant = version.external_participant_id
    mappings = active_mappings(cur, IDENTITY_CHANNEL, version.source_account_id, participant)
    return decide(version, mappings, candidate_clinics(cur, participant))


def _open_inquiry(cur: Cursor, version: CalendarEventVersion, version_id: Any) -> bool:
    """Open a "Clinic name unknown" inquiry for an unknown invitee, unless one is open for that person already.

    Keyed by the Gmail identity, so an email and a booking from the same person share one inquiry (the partial
    unique index of migration 0007). The booking's form answers are not copied here: silver proposes them, and
    only a staff confirmation writes a clinic (calendar contract, SolTech's booking form).
    """
    cur.execute(
        """
        INSERT INTO app.lead_inquiries (
            source_channel, source_account_id, external_participant_id, origin_raw_calendar_event_id, email
        )
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (source_channel, source_account_id, external_participant_id)
            WHERE state = 'open' AND external_participant_id IS NOT NULL
            DO NOTHING
        RETURNING inquiry_id
        """,
        (
            IDENTITY_CHANNEL,
            version.source_account_id,
            version.external_participant_id,
            version_id,
            version.external_participant_id,
        ),
    )
    return cur.fetchone() is not None


def _quarantine_record(version: CalendarEventVersion, reason: str) -> QuarantinedCalendarEvent:
    return QuarantinedCalendarEvent(
        source_account_id=version.source_account_id,
        source_calendar_id=version.source_calendar_id,
        source_event_id=version.source_event_id,
        source_etag=version.source_etag,
        reason=reason,
        payload=version.raw_payload,
    )


def _quarantine(cur: Cursor, item: QuarantinedCalendarEvent, job_run_id: str) -> None:
    """Record a version the scan is skipping. A repeat of the same version keeps the first record."""
    cur.execute(
        """
        INSERT INTO bronze.quarantined_calendar_events (
            source_account_id, source_calendar_id, source_event_id, source_etag, reason, payload, job_run_id
        )
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT ON CONSTRAINT quarantined_calendar_events_source_key DO NOTHING
        """,
        (
            item.source_account_id,
            item.source_calendar_id,
            item.source_event_id,
            item.source_etag,
            item.reason,
            Json(jsonb_safe(item.payload)) if isinstance(item.payload, dict) else None,
            job_run_id,
        ),
    )
    log.warning("Quarantined a calendar event version (%s)", item.reason)
