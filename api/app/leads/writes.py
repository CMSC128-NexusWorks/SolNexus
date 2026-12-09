"""FR-21 transactions: row locks, expected versions, and append-only audit evidence.

Every write function takes a keyword-only `at` (default: the database's now()). The API never passes it: request
models are `extra="forbid"` and the routers call these functions without it. It exists for the synthetic demo history
(app.demo_history), which must replay six months of staff actions at their historical times. The audit and status
tables are append-only (triggers reject UPDATE), so a time can only be right if it is written at insert, and the demo
must go through these functions rather than duplicate their invariants.
"""

import json
from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, text
from sqlalchemy.exc import IntegrityError
from .models import ManualClinicCreate
from app.errors import ApiError
from .repository import FIELDS, INQUIRY_FIELDS, detail

# The close outcome (gold-analytics-v1.md): editable on a clinic's row; an inquiry is closed through close_inquiry.
CLOSE_FIELDS = ["close_outcome", "lost_reason"]
# The event time a write records: an explicit historical time (demo history only) or the transaction's now().
AT = "COALESCE(CAST(:at AS timestamptz), now())"
from .replay import COMPETING_REASONS, link_event, process_batch


def lock_row(conn, kind, identity, version, *, closed_inquiry=False):
    """Lock one lead row for a versioned write; answer as the API contract does when it cannot be written.

    An inquiry confirmed as a clinic is gone (404): it lives on as that clinic. One closed as lost is still listed
    (SNX-83) but read-only until reopened (409 inquiry_closed); only reopen_inquiry passes closed_inquiry=True to lock
    exactly those.
    """
    # Table and key are internal constants, never interpolated user input.
    table, key = (
        ("clinics", "clinic_id")
        if kind == "clinic"
        else ("lead_inquiries", "inquiry_id")
    )
    row = (
        conn.execute(
            text(f"SELECT * FROM app.{table} WHERE {key}=:id FOR UPDATE"),
            {"id": identity},
        )
        .mappings()
        .first()
    )
    if not row or (kind == "inquiry" and row["confirmed_clinic_id"] is not None):
        raise ApiError(404, "not_found", "Lead not found")
    if kind == "inquiry" and (row["state"] == "closed") != closed_inquiry:
        if closed_inquiry:
            raise ApiError(409, "inquiry_open", "This inquiry is already open.")
        raise ApiError(409, "inquiry_closed", "This inquiry is closed. Reopen it before changing it.")
    if row["version"] != version:
        raise ApiError(
            409, "version_conflict", "This row changed. Refresh it before retrying."
        )
    return dict(row), table, key


def audit(conn, kind, identity, field, old, new, actor, reason=None, evidence=None, bookings=None, *, at=None):
    """JSON null preserves explicit clears; audit and row update share the request transaction.

    evidence: supporting bronze message IDs; bookings: supporting bronze calendar versions (SNX-74). A confirmation
    cites one kind only (migration 0032 enforces it).
    """
    target = "clinic_id" if kind == "clinic" else "inquiry_id"
    conn.execute(
        text(
            f"""INSERT INTO app.clinic_field_events
      ({target}, field_name, old_value, new_value, changed_by, reason, evidence_message_ids,
       evidence_calendar_event_ids, changed_at)
      VALUES (:id,:field,CAST(:old AS jsonb),CAST(:new AS jsonb),:actor,:reason,:evidence,:bookings,{AT})"""
        ),
        dict(
            id=identity,
            field=field,
            old=json.dumps(old, default=str),
            new=json.dumps(new, default=str),
            actor=actor,
            reason=reason,
            evidence=evidence,
            bookings=bookings,
            at=at,
        ),
    )


def status_event(
    conn, identity, old, new, actor, origin="row_edit", reason=None, *,
    kind="clinic", outcome=None, lost_reason=None, at=None,
):
    """Append one staff status transition, the evidence gold times the funnel with (gold-analytics-v1.md).

    Since migration 0033 inquiries write them too (kind="inquiry"), so a lead's history before its clinic name was
    known, and an inquiry lost without one, both reach the funnel. A close carries its outcome and lost reason.
    """
    if old != new:
        target = "clinic_id" if kind == "clinic" else "inquiry_id"
        conn.execute(
            text(f"""INSERT INTO app.clinic_status_events
          ({target},old_status_code,new_status_code,origin,changed_by,reason,outcome,lost_reason,recorded_at)
          VALUES (:id,:old,:new,:origin,:actor,:reason,:outcome,:lost_reason,{AT})"""),
            dict(
                id=identity, old=old, new=new, origin=origin, actor=actor, reason=reason,
                outcome=outcome, lost_reason=lost_reason, at=at,
            ),
        )


def create_manual_clinic(conn, body: ManualClinicCreate, actor, *, at=None):
    """Persist the clinic and its initial staff evidence together; source identities remain unlinked for review."""
    values = body.model_dump(exclude={"clinic_name"}, exclude_none=True)
    name = body.clinic_name.strip()
    if not name:
        raise _field_error("clinic_name", "Clinic name is required")
    if "email" in values:
        values["email"] = values["email"].strip()
    if "contact_person" in values:
        values["contact_person"] = values["contact_person"].strip() or None
    if "contact_number" in values:
        values["contact_number"] = values["contact_number"].strip() or None
    if "discovery_source" in values:
        values["discovery_source"] = values["discovery_source"].strip() or None
    columns = ["clinic_name", *values, "origin", "created_by"]
    params = {**values, "clinic_name": name, "actor": actor, "at": at}
    insert_values = [":clinic_name", *[":" + field for field in values], "'manual'", ":actor"]
    row = conn.execute(
        text(
            f"INSERT INTO app.clinics ({','.join(columns)}) "
            f"VALUES ({','.join(insert_values)}) "
            "RETURNING clinic_id"
        ),
        params,
    ).scalar_one()
    initial = {"clinic_name": name, **values}
    for field, value in initial.items():
        if value is not None:
            audit(conn, "clinic", row, field, None, value, actor, "manual_create", at=at)
    if values.get("status_code") is not None:
        status_event(
            conn, row, None, values["status_code"], actor, "manual_create", "manual_create", at=at
        )
    return detail(conn, row)


def _field_error(field, message):
    return ApiError(422, "validation_error", message, [{"field": field, "reason": message}])


def apply_close_rules(kind, old, values, reason):
    """Validate and complete the close outcome of one row draft (Product Owner, December 8, 2026).

    - An inquiry is never closed by PATCH: closing it means lost, through POST /inquiries/{id}/close, whose response
      does not need the open-inquiry detail that PATCH returns.
    - A clinic becoming closed needs an outcome; lost needs a reason; "other" needs written words in `reason`.
    - Leaving "closed" clears the outcome, so a reopened lead has none until it closes again.
    - A legacy closed clinic (closed before outcomes existed) can still be edited without choosing one; the rules apply
      only when the draft closes it or touches the outcome.
    Returns the values with the outcome fields filled in, so the audit records every implied change.
    """
    if kind == "inquiry":
        if values.get("status_code") == "closed":
            raise ApiError(
                422, "use_close_endpoint", "Close an inquiry with the Close as lost action",
                [{"field": "status_code", "reason": "Use POST /api/v1/inquiries/{id}/close"}],
            )
        return values
    status = values.get("status_code", old["status_code"])
    touching = any(field in values for field in CLOSE_FIELDS)
    if status != "closed":
        if values.get("close_outcome") or values.get("lost_reason"):
            raise _field_error("close_outcome", "An outcome is only recorded when the lead is closed")
        return dict(values, close_outcome=None, lost_reason=None)
    closing = old["status_code"] != "closed"
    if not (closing or touching):
        return values
    outcome = values.get("close_outcome", old["close_outcome"])
    if outcome is None:
        raise _field_error("close_outcome", "Choose won or lost")
    lost_reason = values.get("lost_reason", old["lost_reason"]) if outcome == "lost" else None
    if outcome == "lost" and not lost_reason:
        raise _field_error("lost_reason", "Choose why the lead was lost")
    if lost_reason == "other" and not (reason or "").strip():
        raise _field_error("reason", "Describe the reason when it is Other")
    return dict(values, close_outcome=outcome, lost_reason=lost_reason)


def edit(conn, kind, identity, body, actor, *, at=None):
    """Lock and validate one versioned draft, committing operational state and audit atomically."""
    old, table, key = lock_row(conn, kind, identity, body.version)
    values = body.model_dump(exclude_unset=True, exclude={"version", "reason"})
    allowed = FIELDS + ["clinic_name"] + CLOSE_FIELDS if kind == "clinic" else INQUIRY_FIELDS
    if kind == "inquiry" and "clinic_name" in values:
        raise ApiError(
            422,
            "confirmation_evidence_required",
            "Clinic name requires staff-reviewed reply evidence",
        )
    if any(f not in allowed for f in values):
        raise ApiError(
            422,
            "validation_error",
            "This field is not editable for an inquiry",
            [
                {"field": field, "reason": "Not editable for an inquiry"}
                for field in values
                if field not in allowed
            ],
        )
    if "clinic_name" in values:
        if not values["clinic_name"] or not values["clinic_name"].strip():
            raise ApiError(
                422,
                "validation_error",
                "Clinic name cannot be blank",
                [{"field": "clinic_name", "reason": "Required"}],
            )
        if (
            values["clinic_name"] != old["clinic_name"]
            and not (body.reason or "").strip()
        ):
            raise ApiError(
                422,
                "validation_error",
                "A name correction needs a reason",
                [{"field": "reason", "reason": "Required for name correction"}],
            )
    values = apply_close_rules(kind, old, values, body.reason)
    changes = {f: v for f, v in values.items() if old[f] != v}
    if changes:
        for field, value in changes.items():
            audit(conn, kind, identity, field, old[field], value, actor, body.reason, at=at)
        if "status_code" in changes:
            # Clinics and (since 0033) inquiries: every staff transition is funnel evidence. An outcome correction on
            # a lead that stays closed is not a transition and writes no close event: its field audit records it, and
            # gold takes the outcome from the row rewound to the snapshot through these audits (int_journey_clinics).
            status_event(
                conn,
                identity,
                old["status_code"],
                changes["status_code"],
                actor,
                reason=body.reason,
                kind=kind,
                outcome=values.get("close_outcome"),
                lost_reason=values.get("lost_reason"),
                at=at,
            )
        conn.execute(
            text(
                f"UPDATE app.{table} SET version=version+1, "
                + ",".join(f"{f}=:{f}" for f in changes)
                + f" WHERE {key}=:id"
            ),
            dict(changes, id=identity),
        )
    return detail(conn, identity)


def close_inquiry(conn, identity, body, actor, *, at=None):
    """Close an open inquiry as lost without naming its clinic (gold-analytics-v1.md, Product Owner Dec 8, 2026).

    Before this, an inquiry could only leave the open lists by being confirmed as a clinic, so email inquiries that went
    quiet stayed open forever and the funnel could not count them as lost. Closing records the status, the outcome and
    the reason as audited fields plus one status event, in the request's transaction. The response is a small closed
    summary: the open-inquiry detail PATCH returns no longer exists once the inquiry is closed.
    """
    old, _, _ = lock_row(conn, "inquiry", identity, body.version)
    if body.lost_reason == "other" and not (body.reason or "").strip():
        raise _field_error("reason", "Describe the reason when it is Other")
    new = dict(status_code="closed", close_outcome="lost", lost_reason=body.lost_reason)
    for field, value in new.items():
        if old[field] != value:
            audit(conn, "inquiry", identity, field, old[field], value, actor, body.reason, at=at)
    status_event(
        conn, identity, old["status_code"], "closed", actor, "inquiry_close", body.reason,
        kind="inquiry", outcome="lost", lost_reason=body.lost_reason, at=at,
    )
    row = conn.execute(
        text(f"""UPDATE app.lead_inquiries SET version=version+1, state='closed', closed_at={AT},
      status_code='closed', close_outcome='lost', lost_reason=:lost_reason WHERE inquiry_id=:id
      RETURNING inquiry_id AS lead_id, version, state, status_code, close_outcome, lost_reason, closed_at"""),
        dict(id=identity, lost_reason=body.lost_reason, at=at),
    ).mappings().one()
    return dict(row, record_type="inquiry")


def reopen_inquiry(conn, identity, body, actor, *, at=None):
    """Reopen an inquiry closed as lost (SNX-83): it is open again, and its next close decides the outcome.

    Gold reads an inquiry with no closed_at as open and takes a close's time only from the latest status event
    (gold-analytics-v1.md, "Closing"), so clearing closed_at and writing an `inquiry_reopen` event is all the funnel
    needs. Every changed field is audited with the staff reason, in the request's transaction.

    One open inquiry per sender (partial unique index lead_inquiries_open_source_identity_key): if the prospect wrote
    again after the close, the sync already opened a new inquiry for them, and reopening this one is refused with that
    inquiry's id so staff can go to it.
    """
    old, _, _ = lock_row(conn, "inquiry", identity, body.version, closed_inquiry=True)
    if old["external_participant_id"] is not None:
        other = conn.execute(
            text("""SELECT inquiry_id FROM app.lead_inquiries WHERE state='open' AND source_channel=:channel
          AND source_account_id=:account AND external_participant_id=:participant"""),
            dict(
                channel=old["source_channel"],
                account=old["source_account_id"],
                participant=old["external_participant_id"],
            ),
        ).scalar()
        if other is not None:
            raise _open_inquiry_exists(other)
    follow_up = body.next_action_date or datetime.now(ZoneInfo("Asia/Manila")).date()
    new = dict(
        status_code=body.status_code, close_outcome=None, lost_reason=None, next_action_date=follow_up
    )
    for field, value in new.items():
        if old[field] != value:
            audit(conn, "inquiry", identity, field, old[field], value, actor, body.reason, at=at)
    status_event(
        conn, identity, old["status_code"], body.status_code, actor, "inquiry_reopen", body.reason,
        kind="inquiry", at=at,
    )
    try:
        # A savepoint, so a sender's inquiry opened by a concurrent sync turns into the same 409, not a failed request.
        with conn.begin_nested():
            conn.execute(
                text("""UPDATE app.lead_inquiries SET version=version+1, state='open', closed_at=NULL,
              status_code=:status_code, close_outcome=NULL, lost_reason=NULL, next_action_date=:next_action_date
              WHERE inquiry_id=:id"""),
                dict(id=identity, status_code=body.status_code, next_action_date=follow_up),
            )
    except IntegrityError as error:
        if "lead_inquiries_open_source_identity_key" not in str(error):
            raise
        raise _open_inquiry_exists(None) from None
    return detail(conn, identity)


def _open_inquiry_exists(other):
    return ApiError(
        409,
        "open_inquiry_exists",
        "This sender already has an open inquiry. Work on that one instead.",
        [{"field": "inquiry_id", "reason": str(other)}] if other else None,
    )


def confirm(conn, identity, body, actor, *, at=None):
    """Require reviewed exact-source evidence before creating a durable identity link.

    The evidence is either SolTech's question and the lead's later reply, or (SNX-74) the stored demo booking whose
    form names the clinic: the prospect's own answer plays the reply's role (google-calendar-v1.md). Staff may
    correct the proposed name; the reason is required either way. The request transaction owns the inquiry lock, mapping decision, field/status evidence and
    resumable replay job. Any stale version or competing evidence rolls all of them back.
    """
    inquiry, _, _ = lock_row(conn, "inquiry", identity, body.version)
    name = body.clinic_name.strip()
    if not name or not body.reason.strip() or not inquiry["external_participant_id"]:
        raise ApiError(
            422,
            "invalid_evidence",
            "A complete source identity, name and reason are required",
        )
    # Serialize all confirmations of one exact source key, including two different inquiries.
    source = {
        k: inquiry[k]
        for k in ["source_channel", "source_account_id", "external_participant_id"]
    }
    conn.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key,0))"),
        {"key": json.dumps(source, sort_keys=True)},
    )
    messages, booking = [], None
    if body.booking_event_id and not (body.question_message_id or body.reply_message_id):
        booking = _booking_evidence(conn, body.booking_event_id, source, body.clinic_id)
    elif body.question_message_id and body.reply_message_id and not body.booking_event_id:
        messages = _message_evidence(conn, body, inquiry, source)
    else:
        raise ApiError(
            422,
            "invalid_evidence",
            "Give either a question and reply, or a booking, as evidence",
        )
    # What the audit events cite: the reviewed messages, or the booking version (never both).
    evidence = [body.question_message_id, body.reply_message_id] if messages else None
    bookings = [body.booking_event_id] if booking else None
    active = conn.execute(
        text("""SELECT clinic_id FROM app.clinic_source_identities WHERE
      source_channel=:source_channel AND source_account_id=:source_account_id
      AND external_participant_id=:external_participant_id AND revoked_at IS NULL"""),
        source,
    ).scalar()
    if active and active != body.clinic_id:
        raise ApiError(
            409,
            "identity_conflict",
            "This source identity already belongs to another clinic",
        )
    # Conflicting or competing evidence remains in review instead of silently changing associations.
    conflicts = conn.execute(
        text(
            """SELECT 1 FROM app.message_resolutions r JOIN bronze.raw_messages m USING(raw_message_id)
      WHERE m.source_channel=:source_channel AND m.source_account_id=:source_account_id
      AND m.external_participant_id=:external_participant_id
      AND (r.review_reason IN ('conflicting_evidence','multiple_candidates','multiple_confirmed_mappings')
           OR (r.clinic_id IS NOT NULL AND r.clinic_id IS DISTINCT FROM :clinic)) LIMIT 1"""
        ),
        dict(source, clinic=body.clinic_id),
    ).first()
    if conflicts:
        raise ApiError(
            409,
            "identity_conflict",
            "Resolve competing message evidence before confirming",
        )
    clinic = body.clinic_id
    if clinic:
        existing = conn.execute(
            text("SELECT clinic_name FROM app.clinics WHERE clinic_id=:id FOR UPDATE"),
            {"id": clinic},
        ).scalar()
        if existing is None:
            raise ApiError(404, "not_found", "Clinic not found")
        if existing != name:
            raise ApiError(
                409,
                "identity_conflict",
                "The selected clinic name differs from the reviewed name",
            )
    else:
        values = {f: inquiry[f] for f in INQUIRY_FIELDS}
        clinic = conn.execute(
            text(
                "INSERT INTO app.clinics (clinic_name,origin,created_by,created_at,"
                + ",".join(values)
                + f") VALUES (:name,'inquiry',:actor,{AT},"
                + ",".join(":" + f for f in values)
                + ") RETURNING clinic_id"
            ),
            dict(values, name=name, actor=actor, at=at),
        ).scalar_one()
        for field, value in dict(values, clinic_name=name).items():
            if value is not None:
                audit(
                    conn,
                    "clinic",
                    clinic,
                    field,
                    None,
                    value,
                    actor,
                    body.reason,
                    evidence,
                    bookings,
                    at=at,
                )
        # A legacy open inquiry whose status is "closed" (possible only before 0033) has no outcome to carry, and a new
        # close event must have one, so such a status is copied without an event, like any pre-outcome close.
        if inquiry["status_code"] != "closed":
            status_event(
                conn,
                clinic,
                None,
                inquiry["status_code"],
                actor,
                "inquiry_confirmation",
                body.reason,
                at=at,
            )
    if not active:
        conn.execute(
            text(
                f"""INSERT INTO app.clinic_source_identities
          (source_channel,source_account_id,external_participant_id,clinic_id,confirmed_by,reason,confirmed_at)
          VALUES (:source_channel,:source_account_id,:external_participant_id,:clinic,:actor,:reason,{AT})"""
            ),
            dict(source, clinic=clinic, actor=actor, reason=body.reason, at=at),
        )
    audit(
        conn,
        "inquiry",
        identity,
        "clinic_name",
        None,
        name,
        actor,
        body.reason,
        evidence,
        bookings,
        at=at,
    )
    conn.execute(
        text(
            f"""UPDATE app.lead_inquiries SET version=version+1,state='closed',closed_at={AT},
      confirmed_clinic_id=:clinic,clinic_name_state='confirmed' WHERE inquiry_id=:id"""
        ),
        dict(clinic=clinic, id=identity, at=at),
    )
    # Only the reviewed question/reply are linked synchronously. Earlier unreviewed evidence is kept
    # for the ingestion/re-evaluation workflow; no broad name-based or mailbox-based linking occurs.
    for message in messages:
        previous = (
            conn.execute(
                text(
                    "SELECT * FROM app.message_resolutions WHERE raw_message_id=:id FOR UPDATE"
                ),
                {"id": message["raw_message_id"]},
            )
            .mappings()
            .first()
        )
        if (
            previous
            and previous["clinic_id"] == clinic
            and previous["resolution_status"] == "linked"
        ):
            continue
        conn.execute(
            text(
                """INSERT INTO app.message_resolutions(raw_message_id,clinic_id,resolution_status,resolved_by,resolved_at)
          VALUES (:id,:clinic,'linked',:actor,now()) ON CONFLICT(raw_message_id) DO UPDATE
          SET clinic_id=:clinic,resolution_status='linked',review_reason=NULL,resolved_by=:actor,resolved_at=now()"""
            ),
            dict(id=message["raw_message_id"], clinic=clinic, actor=actor),
        )
        conn.execute(
            text("""INSERT INTO app.message_resolution_events
          (raw_message_id,old_clinic_id,new_clinic_id,old_status,new_status,reason,changed_by)
          VALUES (:id,:old,:clinic,:status,'linked',:reason,:actor)"""),
            dict(
                id=message["raw_message_id"],
                old=previous["clinic_id"] if previous else None,
                clinic=clinic,
                status=previous["resolution_status"] if previous else None,
                reason=body.reason,
                actor=actor,
            ),
        )
    mapping = (
        conn.execute(
            text("""SELECT * FROM app.clinic_source_identities
      WHERE source_channel=:source_channel AND source_account_id=:source_account_id
      AND external_participant_id=:external_participant_id AND revoked_at IS NULL"""),
            source,
        )
        .mappings()
        .one()
    )
    mapping_id = mapping["mapping_id"]
    if booking:
        # The reviewed booking is linked synchronously, as the reviewed messages are; the person's other bookings
        # and messages follow through the replay job below.
        key = dict(
            account=booking["source_account_id"],
            calendar=booking["source_calendar_id"],
            event=booking["source_event_id"],
        )
        # The link rests on the event's current named version, as replay and ingestion bases do; the audit
        # events above cite the reviewed form version as the evidence.
        link_event(conn, key, booking["current_basis"], mapping, actor, body.reason)
    job = conn.execute(
        text("""INSERT INTO app.identity_replay_jobs(mapping_id,changed_by)
      VALUES (:mapping,:actor) RETURNING job_id"""),
        dict(mapping=mapping_id, actor=actor),
    ).scalar_one()
    # Small histories finish immediately; large histories remain durable, bounded worker jobs.
    process_batch(conn, job)
    return dict(detail(conn, clinic), reevaluation_job_id=job)


def _message_evidence(conn, body, inquiry, source):
    """SolTech's outbound question and the lead's later inbound reply, both on this exact source identity."""
    messages = (
        conn.execute(
            text("""SELECT * FROM bronze.raw_messages
      WHERE raw_message_id IN (:question,:reply)"""),
            dict(question=body.question_message_id, reply=body.reply_message_id),
        )
        .mappings()
        .all()
    )
    by_id = {r["raw_message_id"]: r for r in messages}
    question, reply = by_id.get(body.question_message_id), by_id.get(
        body.reply_message_id
    )
    if (
        not question
        or not reply
        or question["direction"] != "outbound"
        or reply["direction"] != "inbound"
        or any(m[k] != source[k] for m in messages for k in source)
        or question["raw_message_id"] == reply["raw_message_id"]
        or reply["raw_message_id"] == inquiry["origin_raw_message_id"]
        or not question["source_event_at"]
        or not reply["source_event_at"]
        or reply["source_event_at"] <= question["source_event_at"]
    ):
        raise ApiError(
            422,
            "invalid_evidence",
            "Select an outbound question and a later inbound reply for this source identity",
        )
    return messages


def _booking_evidence(conn, booking_event_id, source, clinic_id):
    """The stored booking version whose form names the clinic: it must be this inquiry's invitee's, on its account.

    A calendar event resolves through the Gmail identity key of the same account (identity contract, FR-22), so only
    a gmail inquiry can be confirmed by a booking. The event must STILL be this person's: its current invitee, named by
    the latest version that names one (the order silver.meetings and the replay job use), is the inquiry's. An older
    version from before the booking passed to someone else is not evidence, or the confirmation would link another
    person's booking as a staff decision that ingestion never revisits. The booking's own resolution must not hold
    competing evidence. Returns the evidence version, plus `current_basis`: the version the link rests on.
    """
    booking = (
        conn.execute(
            text("""SELECT v.raw_calendar_event_id, v.source_account_id, v.source_calendar_id, v.source_event_id,
      v.external_participant_id, nullif(btrim(v.parsed_payload->'calendly'->>'clinic_name'), '') AS form_clinic_name,
      current.raw_calendar_event_id AS current_basis, current.external_participant_id AS current_invitee
      FROM bronze.raw_calendar_events v
      LEFT JOIN LATERAL (
        SELECT c.raw_calendar_event_id, c.external_participant_id FROM bronze.raw_calendar_events c
        WHERE c.source_account_id = v.source_account_id AND c.source_calendar_id = v.source_calendar_id
          AND c.source_event_id = v.source_event_id AND c.external_participant_id IS NOT NULL
        ORDER BY c.source_updated_at DESC NULLS LAST, c.ingested_at DESC, c.source_etag DESC
        LIMIT 1
      ) current ON true
      WHERE v.raw_calendar_event_id=:id"""),
            {"id": booking_event_id},
        )
        .mappings()
        .first()
    )
    if (
        not booking
        or source["source_channel"] != "gmail"
        or booking["source_account_id"] != source["source_account_id"]
        or booking["external_participant_id"] != source["external_participant_id"]
        or booking["current_invitee"] != source["external_participant_id"]
        or not booking["form_clinic_name"]
    ):
        raise ApiError(
            422,
            "invalid_evidence",
            "Select a booking by this inquiry's invitee whose form names a clinic",
        )
    competing = conn.execute(
        text("""SELECT 1 FROM app.calendar_event_resolutions WHERE source_account_id=:account
      AND source_calendar_id=:calendar AND source_event_id=:event
      AND (review_reason IN :reasons OR (clinic_id IS NOT NULL AND clinic_id IS DISTINCT FROM :clinic))""").bindparams(bindparam("reasons", expanding=True)),
        dict(
            account=booking["source_account_id"],
            calendar=booking["source_calendar_id"],
            event=booking["source_event_id"],
            reasons=list(COMPETING_REASONS),
            clinic=clinic_id,
        ),
    ).first()
    if competing:
        raise ApiError(
            409,
            "identity_conflict",
            "Resolve competing booking evidence before confirming",
        )
    return dict(booking)
