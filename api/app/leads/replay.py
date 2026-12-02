"""Retryable exact-source replay. Run `python -m app.leads.replay` until pending jobs drain.

After staff confirm a source identity, the job links that identity's evidence to the clinic in bounded batches, one
transaction each, so a crash loses at most one batch and the next run resumes from the job's cursor:

1. phase 'messages': the identity's bronze messages (cursor after_id);
2. phase 'calendar' (SNX-74, migration 0032): its calendar events. A calendar event resolves through the Gmail
   identity key of the same account (google-calendar-v1.md, "Identity and resolution"), so only a 'gmail' mapping
   has calendar events. An event belongs to the identity when the latest version that names an invitee names this
   person, the same rule silver.meetings uses (cursor after_calendar_id, after_event_id).

Both phases keep competing evidence for staff review: a resolution with a conflicting review reason, or one linked
to another clinic, is left as it is. Every changed resolution gets an audit event in the same transaction.
"""

from sqlalchemy import text

# Review reasons that mean "a person must look": replay never overrides them.
COMPETING_REASONS = ("conflicting_evidence", "multiple_candidates", "multiple_confirmed_mappings")
REPLAY_REASON = "Staff-confirmed exact source replay"


def process_batch(conn, job_id=None, limit=100):
    """Advance one job by at most `limit` messages and, once those are done, `limit` calendar events.

    A job whose messages finish within this call goes straight on to its calendar events, so a small history (the
    usual confirmation) completes inside the confirming request. Returns False when no job was pending.
    """
    if not 1 <= limit <= 100:
        raise ValueError("batch size must be 1..100")
    job = (
        conn.execute(
            text("""SELECT * FROM app.identity_replay_jobs WHERE state='pending'
      AND (CAST(:id AS uuid) IS NULL OR job_id=CAST(:id AS uuid)) ORDER BY created_at,job_id
      LIMIT 1 FOR UPDATE SKIP LOCKED"""),
            {"id": str(job_id) if job_id else None},
        )
        .mappings()
        .first()
    )
    if not job:
        return False
    mapping = (
        conn.execute(
            text(
                "SELECT * FROM app.clinic_source_identities WHERE mapping_id=:id FOR SHARE"
            ),
            {"id": job["mapping_id"]},
        )
        .mappings()
        .one()
    )
    if mapping["revoked_at"] is not None:
        conn.execute(
            text(
                "UPDATE app.identity_replay_jobs SET state='superseded',completed_at=now() WHERE job_id=:id"
            ),
            {"id": job["job_id"]},
        )
        return True
    if job["phase"] == "messages" and not _messages_batch(conn, job, mapping, limit):
        return True  # more messages wait for the next batch
    _calendar_batch(conn, job, mapping, limit)
    return True


def _messages_batch(conn, job, mapping, limit):
    """Re-evaluate up to `limit` messages; returns True when the identity has no messages left to replay."""
    rows = (
        conn.execute(
            text("""SELECT m.raw_message_id FROM bronze.raw_messages m WHERE
      source_channel=:source_channel AND source_account_id=:source_account_id
      AND external_participant_id=:external_participant_id
      AND (CAST(:after AS uuid) IS NULL OR raw_message_id>CAST(:after AS uuid))
      ORDER BY raw_message_id LIMIT :limit"""),
            dict(mapping, after=job["after_id"], limit=limit),
        )
        .mappings()
        .all()
    )
    for row in rows:
        params = dict(
            id=row["raw_message_id"],
            clinic=mapping["clinic_id"],
            actor=job["changed_by"],
            mapping=job["mapping_id"],
        )
        # Insertion first is race-safe against ingestion creating a review row concurrently.
        conn.execute(
            text(
                """INSERT INTO app.message_resolutions(raw_message_id,resolution_status,review_reason)
          VALUES (:id,'needs_review','unconfirmed_source_identity') ON CONFLICT DO NOTHING"""
            ),
            params,
        )
        previous = (
            conn.execute(
                text(
                    "SELECT * FROM app.message_resolutions WHERE raw_message_id=:id FOR UPDATE"
                ),
                params,
            )
            .mappings()
            .one()
        )
        if not _should_link(previous, mapping):
            continue
        conn.execute(
            text(
                """UPDATE app.message_resolutions SET clinic_id=:clinic,resolution_status='linked',
          review_reason=NULL,resolved_by=:actor,resolved_at=now() WHERE raw_message_id=:id"""
            ),
            params,
        )
        conn.execute(
            text(
                """INSERT INTO app.message_resolution_events
          (raw_message_id,mapping_id,old_clinic_id,new_clinic_id,old_status,new_status,reason,changed_by)
          VALUES (:id,:mapping,:old,:clinic,:old_status,'linked',:reason,:actor)"""
            ),
            dict(
                params,
                old=previous["clinic_id"],
                old_status=previous["resolution_status"],
                reason=REPLAY_REASON,
            ),
        )
    done = len(rows) < limit
    conn.execute(
        text(
            """UPDATE app.identity_replay_jobs SET after_id=:after,
      phase=CASE WHEN :done THEN 'calendar' ELSE phase END WHERE job_id=:id"""
        ),
        dict(
            after=rows[-1]["raw_message_id"] if rows else job["after_id"],
            done=done,
            id=job["job_id"],
        ),
    )
    return done


def _calendar_batch(conn, job, mapping, limit):
    """Re-evaluate up to `limit` of the identity's calendar events, then finish the job when none are left."""
    rows = []
    if mapping["source_channel"] == "gmail":
        rows = (
            conn.execute(
                text("""SELECT source_calendar_id, source_event_id, raw_calendar_event_id AS basis FROM (
          SELECT DISTINCT ON (source_calendar_id, source_event_id)
                 source_calendar_id, source_event_id, raw_calendar_event_id, external_participant_id
          FROM bronze.raw_calendar_events
          WHERE source_account_id=:source_account_id AND external_participant_id IS NOT NULL
          ORDER BY source_calendar_id, source_event_id,
                   source_updated_at DESC NULLS LAST, ingested_at DESC, source_etag DESC
        ) named
        WHERE external_participant_id=:external_participant_id
          AND (CAST(:after_calendar AS text) IS NULL
               OR (source_calendar_id, source_event_id) > (:after_calendar, :after_event))
        ORDER BY source_calendar_id, source_event_id LIMIT :limit"""),
                dict(
                    mapping,
                    after_calendar=job["after_calendar_id"],
                    after_event=job["after_event_id"],
                    limit=limit,
                ),
            )
            .mappings()
            .all()
        )
    for row in rows:
        key = dict(
            account=mapping["source_account_id"],
            calendar=row["source_calendar_id"],
            event=row["source_event_id"],
        )
        link_event(conn, key, row["basis"], mapping, job["changed_by"], REPLAY_REASON)
    complete = len(rows) < limit
    last = rows[-1] if rows else None
    conn.execute(
        text(
            """UPDATE app.identity_replay_jobs SET
      after_calendar_id=coalesce(:calendar, after_calendar_id), after_event_id=coalesce(:event, after_event_id),
      state=:state,completed_at=CASE WHEN :done THEN now() ELSE NULL END WHERE job_id=:id"""
        ),
        dict(
            calendar=last["source_calendar_id"] if last else None,
            event=last["source_event_id"] if last else None,
            state="complete" if complete else "pending",
            done=complete,
            id=job["job_id"],
        ),
    )


def link_event(conn, key, basis, mapping, actor, reason):
    """Link one calendar event to the mapping's clinic, with an audit event; returns False when left as it was.

    key is the event (account, calendar, event); basis the stored version naming the mapping's person, which the
    decision now rests on. Shared by the replay job and the booking confirmation (app.leads.writes), so a booking is
    linked by the same rules wherever it happens. A missing resolution is created for review first and then decided
    under the row lock, which is race-safe against the master writing one at the same moment.
    """
    conn.execute(
        text(
            """INSERT INTO app.calendar_event_resolutions
      (source_account_id,source_calendar_id,source_event_id,basis_raw_calendar_event_id,
       resolution_status,review_reason)
      VALUES (:account,:calendar,:event,:basis,'needs_review','unconfirmed_source_identity')
      ON CONFLICT DO NOTHING"""
        ),
        dict(key, basis=basis),
    )
    previous = (
        conn.execute(
            text("""SELECT * FROM app.calendar_event_resolutions WHERE source_account_id=:account
      AND source_calendar_id=:calendar AND source_event_id=:event FOR UPDATE"""),
            key,
        )
        .mappings()
        .one()
    )
    if not _should_link(previous, mapping):
        return False
    conn.execute(
        text("""UPDATE app.calendar_event_resolutions SET clinic_id=:clinic,resolution_status='linked',
      review_reason=NULL,basis_raw_calendar_event_id=:basis,resolved_by=:actor,resolved_at=now()
      WHERE source_account_id=:account AND source_calendar_id=:calendar AND source_event_id=:event"""),
        dict(key, clinic=mapping["clinic_id"], basis=basis, actor=actor),
    )
    conn.execute(
        text("""INSERT INTO app.calendar_event_resolution_events
      (source_account_id,source_calendar_id,source_event_id,old_basis_raw_calendar_event_id,
       new_basis_raw_calendar_event_id,mapping_id,old_clinic_id,new_clinic_id,old_status,new_status,
       reason,changed_by)
      VALUES (:account,:calendar,:event,:old_basis,:basis,:mapping,:old,:clinic,:old_status,'linked',
              :reason,:actor)"""),
        dict(
            key,
            old_basis=previous["basis_raw_calendar_event_id"],
            basis=basis,
            mapping=mapping["mapping_id"],
            old=previous["clinic_id"],
            clinic=mapping["clinic_id"],
            old_status=previous["resolution_status"],
            reason=reason,
            actor=actor,
        ),
    )
    return True


def _should_link(previous, mapping):
    """Link unless it is already linked here, or holds competing evidence a person must review."""
    if previous["clinic_id"] == mapping["clinic_id"] and previous["resolution_status"] == "linked":
        return False
    if previous["review_reason"] in COMPETING_REASONS:
        return False  # Retain competing evidence for a separate staff review.
    return previous["clinic_id"] in (None, mapping["clinic_id"])


if __name__ == "__main__":
    from app.db import engine

    # Each batch commits separately. A crash rolls back its cursor and evidence together.
    while True:
        with engine.begin() as connection:
            if not process_batch(connection):
                break
