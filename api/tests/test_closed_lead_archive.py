"""Closed leads stay findable and can be reopened (SNX-83, docs/superpowers/specs/2026-12-09-closed-lead-archive-design.md).

An inquiry closed as lost stays in All leads like a closed clinic, but never in the open-work lists (Due today, Needs
clinic name, Suggested follow-ups). It is read-only until POST /inquiries/{id}/reopen, which is audited and refused
while the same sender already has another open inquiry. Real routes against a migrated database, synthetic rows only.
"""

from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import text

from test_close_outcome import events
from test_leads import confirmation, db, inquiry, message, publish  # noqa: F401 - db is a fixture used by name


def ids(response):
    assert response.status_code == 200, response.text
    return {row["lead_id"] for row in response.json()["items"]}


def closed_inquiry(db, signed_in, reason="no_response"):
    """An inquiry with a follow-up date due today, then closed as lost (version 3)."""
    inquiry_id, *_ = inquiry(db)
    today = datetime.now(ZoneInfo("Asia/Manila")).date().isoformat()
    edit = signed_in.patch("/api/v1/inquiries/" + inquiry_id, json={"version": 1, "next_action_date": today})
    assert edit.status_code == 200, edit.text
    close = signed_in.post(f"/api/v1/inquiries/{inquiry_id}/close", json={"version": 2, "lost_reason": reason})
    assert close.status_code == 200, close.text
    return inquiry_id


def reopen(signed_in, inquiry_id, **body):
    return signed_in.post(f"/api/v1/inquiries/{inquiry_id}/reopen", json={"version": 3, "reason": "Asked again", **body})


def test_a_lost_inquiry_stays_in_all_leads_but_leaves_the_open_work_lists(db, signed_in):
    inquiry_id = closed_inquiry(db, signed_in)
    publish(db)

    assert inquiry_id in ids(signed_in.get("/api/v1/leads"))
    assert inquiry_id in ids(signed_in.get("/api/v1/leads", params={"status": "closed"}))
    assert inquiry_id in ids(signed_in.get("/api/v1/leads", params={"q": "lead@example.test"}))
    for path in ("/api/v1/leads/due", "/api/v1/leads/needs-name", "/api/v1/leads/suggested"):
        assert inquiry_id not in ids(signed_in.get(path)), path

    row = signed_in.get("/api/v1/leads/" + inquiry_id).json()
    assert (row["status_code"], row["close_outcome"], row["lost_reason"]) == ("closed", "lost", "no_response")
    # A closed inquiry asks for nothing and has no projection to wait for: silver holds open inquiries only.
    assert (row["next_action"], row["pending_projection"]) == (None, False)


def test_a_confirmed_inquiry_is_listed_only_as_its_clinic(db, signed_in):
    inquiry_id, _, question, reply = inquiry(db)
    confirmed = signed_in.post(f"/api/v1/inquiries/{inquiry_id}/confirm-clinic", json=confirmation(question, reply))
    assert confirmed.status_code == 200, confirmed.text

    listed = ids(signed_in.get("/api/v1/leads"))
    assert confirmed.json()["clinic_id"] in listed and inquiry_id not in listed
    assert signed_in.get("/api/v1/leads/" + inquiry_id).status_code == 404
    assert reopen(signed_in, inquiry_id, version=2).status_code == 404


def test_a_closed_inquiry_is_read_only_until_reopened(db, signed_in):
    inquiry_id = closed_inquiry(db, signed_in)

    response = signed_in.patch("/api/v1/inquiries/" + inquiry_id, json={"version": 3, "next_step": "Call them"})

    assert (response.status_code, response.json()["error"]["code"]) == (409, "inquiry_closed")


def test_reopening_an_inquiry_clears_its_outcome_and_audits_the_reopen(db, signed_in):
    inquiry_id = closed_inquiry(db, signed_in, reason="price")
    today = datetime.now(ZoneInfo("Asia/Manila")).date().isoformat()

    response = reopen(signed_in, inquiry_id)

    assert response.status_code == 200, response.text
    row = response.json()
    assert (row["status_code"], row["close_outcome"], row["lost_reason"]) == ("follow_up_needed", None, None)
    assert (row["next_action_date"], row["version"], row["next_action"]) == (today, 4, "request_clinic_name")
    stored = db.execute(
        text("SELECT state, closed_at FROM app.lead_inquiries WHERE inquiry_id=:id"), {"id": inquiry_id}
    ).one()
    assert (stored.state, stored.closed_at) == ("open", None)
    # A test runs in one transaction, so every row shares its timestamp: match the reopen's rows by origin and reason.
    [reopened] = [event for event in events(db, inquiry_id) if event["origin"] == "inquiry_reopen"]
    assert (reopened["old_status_code"], reopened["new_status_code"], reopened["outcome"]) == (
        "closed", "follow_up_needed", None
    )
    audited = dict(
        db.execute(
            text("""SELECT field_name, new_value FROM app.clinic_field_events
              WHERE inquiry_id=:id AND reason='Asked again'"""),
            {"id": inquiry_id},
        ).all()
    )
    # next_action_date was already today, so it is unchanged and not audited.
    assert audited == {"status_code": "follow_up_needed", "close_outcome": None, "lost_reason": None}
    # Open again: it is due today (its follow-up date) and can be edited.
    assert inquiry_id in ids(signed_in.get("/api/v1/leads/due"))
    edit = signed_in.patch("/api/v1/inquiries/" + inquiry_id, json={"version": 4, "next_step": "Call them"})
    assert edit.status_code == 200, edit.text


def test_staff_choose_the_reopened_status_and_follow_up_date(db, signed_in):
    inquiry_id = closed_inquiry(db, signed_in)

    response = reopen(signed_in, inquiry_id, status_code="awaiting_demo", next_action_date="2026-12-15")

    assert response.status_code == 200, response.text
    assert (response.json()["status_code"], response.json()["next_action_date"]) == ("awaiting_demo", "2026-12-15")


def test_reopen_validates_its_request(db, signed_in):
    inquiry_id = closed_inquiry(db, signed_in)
    path = f"/api/v1/inquiries/{inquiry_id}/reopen"

    assert signed_in.post(path, json={"version": 3}).status_code == 422, "a reopen needs a reason"
    assert signed_in.post(path, json={"version": 3, "reason": "   "}).status_code == 422
    assert reopen(signed_in, inquiry_id, status_code="closed").status_code == 422
    assert reopen(signed_in, inquiry_id, closed_at=None).status_code == 422, "no other fields"
    stale = reopen(signed_in, inquiry_id, version=2)
    assert (stale.status_code, stale.json()["error"]["code"]) == (409, "version_conflict")
    assert reopen(signed_in, inquiry_id).status_code == 200
    again = reopen(signed_in, inquiry_id, version=4)
    assert (again.status_code, again.json()["error"]["code"]) == (409, "inquiry_open")


def test_reopen_is_refused_while_the_sender_has_another_open_inquiry(db, signed_in):
    inquiry_id = closed_inquiry(db, signed_in)
    # The prospect wrote again after the close, and the sync opened a new inquiry for the same sender.
    newer = str(
        db.execute(
            text("""INSERT INTO app.lead_inquiries
              (source_channel,source_account_id,external_participant_id,origin_raw_message_id,email)
              VALUES('gmail','synthetic-mailbox','lead@example.test',:msg,'lead@example.test') RETURNING inquiry_id"""),
            {"msg": message(db)},
        ).scalar_one()
    )

    response = reopen(signed_in, inquiry_id)

    assert response.status_code == 409, response.text
    error = response.json()["error"]
    assert (error["code"], error["details"]) == ("open_inquiry_exists", [{"field": "inquiry_id", "reason": newer}])
    assert signed_in.get("/api/v1/leads/" + inquiry_id).json()["status_code"] == "closed", "nothing was changed"
