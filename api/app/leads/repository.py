"""PostgreSQL reads overlay authoritative staff state and re-check live identity links."""

from datetime import datetime, timezone
from zoneinfo import ZoneInfo
from app.core.config import settings
from sqlalchemy import text
from app.errors import ApiError
from app.imports.candidates import CandidateKeys, find_candidates
from .pagination import decode_cursor, encode_cursor

# Never trust a published association after a mapping was revoked or corrected.
LIVE_LINK = """JOIN app.message_resolutions r ON r.raw_message_id = m.raw_message_id
 AND r.resolution_status = 'linked'
 JOIN app.clinic_source_identities a ON a.clinic_id = r.clinic_id
 AND a.source_channel = m.source_channel AND a.source_account_id = m.source_account_id
 AND a.external_participant_id = m.external_participant_id AND a.revoked_at IS NULL"""

# The same live check for a calendar event (SNX-74, google-calendar-v1.md "API and dashboard"): its resolution is
# linked to the clinic AND the active mapping for its identity key names that clinic. A calendar event resolves through
# the Gmail identity key of the same account, hence source_channel 'gmail'. Applied to silver.meetings rows (m).
CALENDAR_LIVE_LINK = """JOIN app.calendar_event_resolutions r ON r.source_account_id = m.source_account_id
 AND r.source_calendar_id = m.source_calendar_id AND r.source_event_id = m.source_event_id
 AND r.resolution_status = 'linked'
 JOIN app.clinic_source_identities a ON a.clinic_id = r.clinic_id
 AND a.source_channel = 'gmail' AND a.source_account_id = m.source_account_id
 AND a.external_participant_id = m.external_participant_id AND a.revoked_at IS NULL"""

# An open inquiry's meetings: same identity key, and no live clinic link (which would make it the clinic's).
INQUIRY_MEETING = """JOIN app.lead_inquiries i ON i.state = 'open' AND i.source_channel = 'gmail'
 AND i.source_account_id = m.source_account_id AND i.external_participant_id = m.external_participant_id"""
NO_LIVE_CLINIC_LINK = """NOT EXISTS (SELECT 1 FROM app.calendar_event_resolutions r
 JOIN app.clinic_source_identities a ON a.clinic_id = r.clinic_id AND a.source_channel = 'gmail'
 AND a.source_account_id = r.source_account_id AND a.revoked_at IS NULL
 WHERE r.source_account_id = m.source_account_id AND r.source_calendar_id = m.source_calendar_id
 AND r.source_event_id = m.source_event_id AND r.resolution_status = 'linked'
 AND a.external_participant_id = m.external_participant_id)"""

FIELDS = [
    "contact_person",
    "contact_number",
    "email",
    "status_code",
    "next_action_date",
    "next_step",
    "calling_notes",
    "person_spoken_to",
    "region",
    "province",
    "municipality",
    "address",
]
INQUIRY_FIELDS = FIELDS[:7]


# Follow-up signals (lead-follow-up-v1.md) as of the last silver publication; null before a lead's first one.
SNAPSHOT_SIGNALS = "s.intent, s.waiting_on, s.suggested_action"
# The AI insight of the lead's most recently active thread (FR-13, conversation-enrichment-v1.md), as of the last silver
# publication. Folded into one `insight` object (or null) by attach_insight before the row leaves the API.
SNAPSHOT_INSIGHT = "s.ai_summary, s.ai_urgency, s.ai_intent, s.ai_insight, s.ai_parser_version, s.ai_generated_at"
INSIGHT_COLUMNS = ("ai_summary", "ai_urgency", "ai_intent", "ai_insight", "ai_parser_version", "ai_generated_at")
# The suggested actions in their rule order (lead-follow-up-v1.md), as one-character keys for keyset paging.
SUGGESTED_ACTION_RANK = """(CASE suggested_action WHEN 'demo_upcoming' THEN '1' WHEN 'demo_cancelled' THEN '2'
 WHEN 'demo_follow_up' THEN '3' WHEN 'reply_owed' THEN '4' WHEN 'suggest_close' THEN '5' WHEN 'prospect_quiet' THEN '6'
 END)"""


def effective_sql():
    """Read-through keeps explicit clears and new records visible before the dbt refresh.

    Live: operational fields, last_contact_at and next_meeting_at (both re-check identity links at read time).
    Snapshot (silver.leads, as of published_at): the follow-up signals and an inquiry's booking-form proposal.
    """
    shared = ", ".join("c." + f for f in FIELDS)
    inquiry = ", ".join(
        "i." + f if f in INQUIRY_FIELDS else "NULL AS " + f for f in FIELDS
    )
    return f"""
    WITH upcoming AS (
      -- Meetings that can be "next": not cancelled and still to start. Read live, like last_contact_at, so a
      -- revoked mapping hides a booking at once; the rows themselves come from the last silver publication.
      SELECT * FROM silver.meetings WHERE status <> 'cancelled' AND starts_at > now()
    ), clinic_meetings AS (
      SELECT r.clinic_id, min(m.starts_at) AS next_meeting_at
      FROM upcoming m {CALENDAR_LIVE_LINK}
      GROUP BY r.clinic_id
    ), inquiry_meetings AS (
      SELECT i.inquiry_id, min(m.starts_at) AS next_meeting_at
      FROM upcoming m {INQUIRY_MEETING}
      WHERE {NO_LIVE_CLINIC_LINK}
      GROUP BY i.inquiry_id
    ), activity AS (
      SELECT r.clinic_id, max(m.source_event_at) AS last_contact_at,
             array_agg(DISTINCT m.source_channel) AS channels,
             (array_agg(si.topic ORDER BY m.source_event_at DESC NULLS LAST,
               m.source_channel,m.source_account_id,m.source_message_id,m.raw_message_id)
               FILTER (WHERE si.topic IS NOT NULL))[1] AS latest_topic
      FROM bronze.raw_messages m {LIVE_LINK}
      LEFT JOIN silver.interactions si ON si.raw_message_id=m.raw_message_id
      GROUP BY r.clinic_id
    ), effective AS (
      -- Discovery source is app-owned context; dbt refreshes must not replace the staff-entered value.
      SELECT c.clinic_id AS lead_id, 'clinic'::text AS record_type, c.clinic_id,
        c.clinic_name, 'confirmed'::text AS clinic_name_state, {shared}, c.discovery_source, c.version,
        -- The close outcome (gold-analytics-v1.md): null while open, and on clinics closed before outcomes existed.
        c.close_outcome, c.lost_reason,
        act.last_contact_at, coalesce(act.channels, ARRAY[]::text[]) AS channels,
        (s.lead_id IS NULL OR s.version <> c.version) AS pending_projection,
        NULL::text AS next_action, ''::text AS search_identity, act.latest_topic,
        cm.next_meeting_at, {SNAPSHOT_SIGNALS}, {SNAPSHOT_INSIGHT},
        -- A clinic is confirmed: nothing is proposed for it.
        NULL::text AS proposed_clinic_name, NULL::text AS proposed_contact_person,
        NULL::text AS proposed_contact_number, NULL::text AS proposal_source
      FROM app.clinics c LEFT JOIN activity act USING(clinic_id)
      LEFT JOIN clinic_meetings cm USING(clinic_id)
      LEFT JOIN silver.leads s ON s.lead_id=c.clinic_id AND s.record_type='clinic'
      UNION ALL
      SELECT i.inquiry_id, 'inquiry', NULL::uuid, NULL, 'unknown', {inquiry}, NULL::text AS discovery_source, i.version,
        -- An open inquiry has no outcome yet; one closed as lost keeps its reason in the list (SNX-83).
        i.close_outcome, i.lost_reason,
        NULL::timestamptz, ARRAY[i.source_channel],
        -- silver.leads holds open inquiries only, so a closed one is never waiting on a projection.
        i.state = 'open' AND (s.lead_id IS NULL OR s.version <> i.version),
        -- A booking inquiry's form named a clinic: staff confirm that proposal instead of emailing to ask. A closed
        -- inquiry asks for nothing until it is reopened.
        CASE WHEN i.state <> 'open' THEN NULL
             WHEN s.proposed_clinic_name IS NOT NULL THEN 'confirm_proposed_name' ELSE 'request_clinic_name' END,
        concat_ws(' ',i.source_channel,i.source_account_id,i.external_participant_id,s.proposed_clinic_name),
        NULL::text AS latest_topic,
        im.next_meeting_at, {SNAPSHOT_SIGNALS}, {SNAPSHOT_INSIGHT},
        s.proposed_clinic_name, s.proposed_contact_person, s.proposed_contact_number, s.proposal_source
      FROM app.lead_inquiries i
      LEFT JOIN inquiry_meetings im USING(inquiry_id)
      LEFT JOIN silver.leads s ON s.lead_id=i.inquiry_id AND s.record_type='inquiry'
      -- Open inquiries, and those closed as lost: like a closed clinic, they stay findable in All leads (SNX-83). One
      -- closed by confirmation is not listed: it lives on as its clinic.
      WHERE i.state='open' OR i.confirmed_clinic_id IS NULL
    )"""


def parse_parser_version(value: str | None) -> tuple[str | None, str | None, str | None]:
    """'llm:<provider>:<model>/<prompt_version>' -> (provider, model, prompt_version); Nones when absent or unexpected."""
    if not value or not value.startswith("llm:") or "/" not in value:
        return None, None, None
    rest, prompt_version = value[len("llm:"):].rsplit("/", 1)
    provider, _, model = rest.partition(":")
    return provider or None, model or None, prompt_version or None


def attach_insight(row: dict) -> dict:
    """Replace the ai_* snapshot columns with one `insight` object, or null when the lead has no current insight.

    An AI suggestion, never staff-verified (the dashboard says so). Only schema-validated fields are passed on;
    the evidence message ids stay internal.
    """
    columns = {name: row.pop(name, None) for name in INSIGHT_COLUMNS}
    if not columns["ai_summary"]:
        row["insight"] = None
        return row
    fields = columns["ai_insight"] or {}
    provider, model, prompt_version = parse_parser_version(columns["ai_parser_version"])
    row["insight"] = dict(
        summary=columns["ai_summary"],
        urgency=columns["ai_urgency"],
        intent=columns["ai_intent"],
        topic=fields.get("topic"),
        objections=fields.get("objections") or [],
        pain_points=fields.get("pain_points") or [],
        sentiment=fields.get("sentiment"),
        suggested_next_step=fields.get("suggested_next_step"),
        provider=provider,
        model=model,
        prompt_version=prompt_version,
        generated_at=columns["ai_generated_at"],
    )
    return row


def metadata(conn):
    """Read the scheduler's publication ledger; a dbt staging build is never a publication.

    Return allowlisted status/timestamp fields only. Task errors, counts, DAG identifiers and
    connection details remain private pipeline internals rather than browser response fields.
    """
    rows = [
        dict(row)
        for row in conn.execute(
            text("""SELECT pipeline, last_run_status,
        last_run_started_at, last_run_finished_at, last_succeeded_at,
        last_succeeded_data_as_of FROM app.pipeline_status ORDER BY pipeline""")
        ).mappings()
    ]
    silver = next((row for row in rows if row["pipeline"] == "silver_publish"), {})
    published = silver.get("last_succeeded_data_as_of")
    now = datetime.now(timezone.utc)
    return dict(
        as_of=now,
        published_at=published,
        last_run_status=silver.get("last_run_status"),
        is_stale=bool(
            published
            and (now - published).total_seconds()
            > settings.pipeline_stale_after_minutes * 60
        ),
        stale_after_minutes=settings.pipeline_stale_after_minutes,
        pipelines=rows,
    )


def list_leads(
    conn,
    *,
    mode="all",
    status=None,
    q="",
    next_action=None,
    limit=50,
    cursor=None,
    business_date=None,
):
    """Stable keysets use normalized display name and UUID; due adds date and contact time."""
    effective_date = (
        (business_date or datetime.now(ZoneInfo("Asia/Manila")).date().isoformat())
        if mode == "due"
        else None
    )
    scope = dict(
        mode=mode,
        status=status,
        q=q,
        next_action=next_action,
        business_date=effective_date,
    )
    sort = [
        "lower(coalesce(clinic_name, 'Clinic name unknown'))",
        "record_type",
        "lead_id::text",
    ]
    if mode == "due":
        sort = [
            "next_action_date::text",
            "coalesce(to_char(last_contact_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS.US'), '9999')",
        ] + sort
    elif mode == "suggested":
        # Suggested follow-ups in the lead follow-up contract's rule order, then by name (SNX-75).
        sort = [SUGGESTED_ACTION_RANK] + sort
    keys = decode_cursor(cursor, scope, len(sort))
    params = dict(
        status=status,
        q=q.lower(),
        next_action=next_action,
        limit=limit + 1,
        business_date=effective_date,
    )
    where = ["true"]
    if status:
        where.append("status_code=:status")
    if q:
        # strpos treats wildcard characters literally and all values remain bound parameters.
        where.append(
            "strpos(lower(concat_ws(' ', clinic_name, contact_person, contact_number, email, search_identity, lead_id::text)), :q)>0"
        )
    if next_action:
        where.append("next_action_date=CAST(:next_action AS date)")
    if mode == "due":
        where.append(
            "next_action_date <= CAST(:business_date AS date) AND status_code IS DISTINCT FROM 'closed'"
        )
    elif mode == "needs-name":
        # Asking for a clinic name is open work: an inquiry closed as lost is no longer waiting for one.
        where.append("record_type='inquiry' AND next_action_date IS NULL AND status_code IS DISTINCT FROM 'closed'")
    elif mode == "suggested":
        # suggested_action is a snapshot, status_code is live: a lead staff closed since the last publication
        # leaves the list at once (the contract gives a closed lead no suggestion), as it leaves Due today.
        where.append("suggested_action IS NOT NULL AND status_code IS DISTINCT FROM 'closed'")
    if keys:
        params.update({f"k{i}": k for i, k in enumerate(keys)})
        where.append(
            "("
            + ",".join(sort)
            + ") > ("
            + ",".join(f":k{i}" for i in range(len(keys)))
            + ")"
        )
    query = (
        effective_sql()
        + " SELECT *, "
        + ", ".join(f"{s} AS _k{i}" for i, s in enumerate(sort))
    )
    query += (
        " FROM effective WHERE "
        + " AND ".join(where)
        + " ORDER BY "
        + ",".join(sort)
        + " LIMIT :limit"
    )
    rows = [dict(r) for r in conn.execute(text(query), params).mappings()]
    more = len(rows) > limit
    rows = rows[:limit]
    token = (
        encode_cursor(scope, [rows[-1][f"_k{i}"] for i in range(len(sort))])
        if more
        else None
    )
    for row in rows:
        row.pop("search_identity", None)
        for i in range(len(sort)):
            row.pop(f"_k{i}")
        attach_insight(row)
    return dict(items=rows, next_cursor=token, **metadata(conn))


def detail(conn, lead_id):
    """Return authoritative operational fields and live-link activity, or a safe missing-row error."""
    rows = (
        conn.execute(
            text(effective_sql() + " SELECT * FROM effective WHERE lead_id=:id"),
            {"id": lead_id},
        )
        .mappings()
        .all()
    )
    if not rows:
        raise ApiError(404, "not_found", "Lead not found")
    result = dict(rows[0])
    result.pop("search_identity", None)
    return attach_insight(result)


def history(conn, lead_id, limit=50, cursor=None):
    """Page only currently authorized links, retaining raw lineage and reviewer attribution."""
    lead = detail(conn, lead_id)
    scope = {"history": str(lead_id)}
    keys = decode_cursor(cursor, scope, 5)
    params = {"id": lead_id, "limit": limit + 1}
    # Inquiry evidence belongs to its exact complete source key; incomplete identities expose only origin.
    if lead["record_type"] == "clinic":
        joins, condition = LIVE_LINK, "r.clinic_id=:id"
    else:
        joins = """JOIN app.lead_inquiries i ON i.inquiry_id=:id AND i.state='open'
          AND (m.raw_message_id=i.origin_raw_message_id OR
          (i.external_participant_id IS NOT NULL AND m.source_channel=i.source_channel
          AND m.source_account_id=i.source_account_id AND m.external_participant_id=i.external_participant_id))"""
        condition = "true"
    sort = [
        "coalesce(to_char(m.source_event_at AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS.US'), '9999')",
        "m.source_channel",
        "m.source_account_id",
        "m.source_message_id",
        "m.raw_message_id::text",
    ]
    if keys:
        params.update({f"k{i}": k for i, k in enumerate(keys)})
        condition += (
            " AND ("
            + ",".join(sort)
            + ") > ("
            + ",".join(f":k{i}" for i in range(5))
            + ")"
        )
    sql = """SELECT m.raw_message_id, m.source_channel AS channel, m.direction,
       m.source_event_at AS event_at, m.source_account_id, m.source_message_id,
       m.source_thread_id, left(m.parsed_payload->>'snippet', 1000) AS excerpt,
       s.topic, s.derived_status_code, rstaff.email AS staff_email, """
    sql += ", ".join(f"{s} AS _k{i}" for i, s in enumerate(sort))
    sql += f""" FROM bronze.raw_messages m {joins}
       LEFT JOIN silver.interactions s ON s.raw_message_id=m.raw_message_id
       LEFT JOIN app.message_resolutions attrib ON attrib.raw_message_id=m.raw_message_id
       LEFT JOIN app.staff_users rstaff ON rstaff.user_id=attrib.resolved_by
       WHERE {condition} ORDER BY {','.join(sort)} LIMIT :limit"""
    rows = [dict(r) for r in conn.execute(text(sql), params).mappings()]
    more = len(rows) > limit
    rows = rows[:limit]
    token = (
        encode_cursor(scope, [rows[-1][f"_k{i}"] for i in range(5)]) if more else None
    )
    for row in rows:
        for i in range(5):
            row.pop(f"_k{i}")
    return dict(
        clinic_id=lead["clinic_id"], lead_id=lead_id, items=rows, next_cursor=token
    )


# What a meetings item shows (google-calendar-v1.md "API and dashboard"). Never the event's title, description,
# guests, meeting link or attendee address: silver.meetings does not carry them, and the form answer is the only
# bronze value read, from the version that is the confirmation evidence.
MEETING_COLUMNS = """m.meeting_id, m.status, m.starts_at, m.ends_at, m.event_timezone, m.booked_at,
       m.last_changed_at, m.reschedule_count, m.is_calendly, evidence.raw_calendar_event_id AS booking_event_id"""

# The newest stored version of the event that carries a booking-form clinic name, in silver.meetings' version order.
BOOKING_EVIDENCE = """LEFT JOIN LATERAL (
         SELECT v.raw_calendar_event_id, v.parsed_payload -> 'calendly' ->> 'clinic_name' AS form_clinic_name
         FROM bronze.raw_calendar_events v
         WHERE v.source_account_id = m.source_account_id AND v.source_calendar_id = m.source_calendar_id
           AND v.source_event_id = m.source_event_id
           AND nullif(btrim(v.parsed_payload -> 'calendly' ->> 'clinic_name'), '') IS NOT NULL
         ORDER BY v.source_updated_at DESC NULLS LAST, v.ingested_at DESC, v.source_etag DESC
         LIMIT 1
       ) evidence ON true"""


def meetings(conn, lead_id, limit=50, cursor=None):
    """A clinic's or open inquiry's meetings that pass the live link check, upcoming first, then the rest.

    Upcoming (not cancelled, starting after the reference time) come earliest first; everything else, cancelled
    meetings included, latest first. The reference time is the first page's and travels in the cursor, so a meeting
    that starts while staff page through the list cannot move between the two groups and be skipped or repeated.
    """
    lead = detail(conn, lead_id)
    scope = {"meetings": str(lead_id)}
    keys = decode_cursor(cursor, scope, 4)
    reference = keys[0] if keys else datetime.now(timezone.utc).isoformat()
    params = {"id": lead_id, "limit": limit + 1, "reference": reference}
    if lead["record_type"] == "clinic":
        source, condition = f"silver.meetings m {CALENDAR_LIVE_LINK}", "r.clinic_id = :id"
    else:
        source, condition = f"silver.meetings m {INQUIRY_MEETING}", f"i.inquiry_id = :id AND {NO_LIVE_CLINIC_LINK}"
    upcoming = "(m.status <> 'cancelled' AND m.starts_at > CAST(:reference AS timestamptz))"
    # group 0 = upcoming, 1 = the rest. Within a group one ascending number: the start for upcoming, the negated
    # start for the rest (latest first), and meetings without a time last. meeting_id breaks ties.
    group = f"CASE WHEN {upcoming} THEN 0 ELSE 1 END"
    position = (
        f"CASE WHEN {upcoming} THEN extract(epoch FROM m.starts_at) "
        "ELSE coalesce(-extract(epoch FROM m.starts_at), 1e15) END"
    )
    if keys:
        params.update(k1=keys[1], k2=keys[2], k3=keys[3])
        condition += (
            f" AND ({group}, {position}, m.meeting_id::text)"
            " > (CAST(:k1 AS int), CAST(:k2 AS numeric), :k3)"
        )
    # An inquiry's meetings also show what the booking form proposed; a clinic is already named.
    proposed = "evidence.form_clinic_name" if lead["record_type"] == "inquiry" else "NULL::text"
    sql = f"""SELECT {MEETING_COLUMNS}, {proposed} AS proposed_clinic_name,
       {group} AS _group, {position} AS _position, m.meeting_id::text AS _id
       FROM {source} {BOOKING_EVIDENCE}
       WHERE {condition}
       ORDER BY _group, _position, _id LIMIT :limit"""
    rows = [dict(r) for r in conn.execute(text(sql), params).mappings()]
    more = len(rows) > limit
    rows = rows[:limit]
    token = (
        encode_cursor(scope, [reference, str(rows[-1]["_group"]), str(rows[-1]["_position"]), rows[-1]["_id"]])
        if more
        else None
    )
    for row in rows:
        for key in ("_group", "_position", "_id"):
            row.pop(key)
    return dict(
        lead_id=lead_id, clinic_id=lead["clinic_id"], items=rows, next_cursor=token, **metadata(conn)
    )


CLINIC_MATCH_LIMIT = 20


def clinic_matches(conn, inquiry_id):
    """Existing clinics an open inquiry may be, for staff to link rather than duplicate (FR-20, SNX-74).

    Compared by the import's candidates-v1 keys (app.imports.candidates), so a match is explained the same way in
    both places: the clinic's email equals the inquiry's invitee address (shared_email); its name equals the
    booking form's proposed name exactly or without generic words (exact_name, similar_name); its number shares
    the proposed number's last 10 digits (shared_phone). The proposal comes from silver.leads, as on the inquiry's
    row. Suggestions only: nothing is linked or merged here. Clinics are compared in Python with the importer's
    normalisation; SolTech has thousands of clinics at most, which one request reads in milliseconds.
    """
    inquiry = (
        conn.execute(
            text("""SELECT i.inquiry_id, i.external_participant_id, s.proposed_clinic_name, s.proposed_contact_number
      FROM app.lead_inquiries i
      LEFT JOIN silver.leads s ON s.lead_id = i.inquiry_id AND s.record_type = 'inquiry'
      WHERE i.inquiry_id = :id AND i.state = 'open'"""),
            {"id": inquiry_id},
        )
        .mappings()
        .first()
    )
    if not inquiry:
        raise ApiError(404, "not_found", "Lead not found")
    keys = CandidateKeys.from_fields(
        {
            "clinic_name": inquiry["proposed_clinic_name"],
            "email": inquiry["external_participant_id"],
            "contact_number": inquiry["proposed_contact_number"],
        }
    )
    clinics = {
        row["clinic_id"]: row
        for row in conn.execute(
            text("SELECT clinic_id, clinic_name, email, contact_number, version FROM app.clinics")
        ).mappings()
    }
    found = find_candidates(
        [("inquiry", keys)], [(clinic_id, CandidateKeys.from_fields(row)) for clinic_id, row in clinics.items()]
    ).get("inquiry", {})
    items = [
        dict(
            clinic_id=clinic_id,
            clinic_name=clinics[clinic_id]["clinic_name"],
            version=clinics[clinic_id]["version"],
            basis=basis,
        )
        for (kind, clinic_id), basis in found.items()
        if kind == "clinic"
    ]
    # Most evidence first, then by name, so the likeliest clinic heads the list and the order is stable.
    items.sort(key=lambda item: (-len(item["basis"]), item["clinic_name"].casefold(), str(item["clinic_id"])))
    return dict(items=items[:CLINIC_MATCH_LIMIT])
