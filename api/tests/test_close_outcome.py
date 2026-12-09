"""Close outcomes, closing an inquiry as lost, and inquiry status events (migration 0033, gold-analytics-v1.md).

These run the real routes against a migrated database, reusing test_leads' silver publication and synthetic rows.
"""

from datetime import datetime, timezone

from sqlalchemy import text

from app.leads import writes
from app.leads.models import InquiryClose, RowEdit
from test_leads import clinic, db, inquiry  # noqa: F401 - db is a fixture used by name

STATUS_EVENTS = """SELECT old_status_code, new_status_code, origin, outcome, lost_reason, clinic_id, inquiry_id,
  recorded_at FROM app.clinic_status_events WHERE clinic_id=:id OR inquiry_id=:id ORDER BY recorded_at"""


def events(conn, identity):
    return [dict(row) for row in conn.execute(text(STATUS_EVENTS), {"id": identity}).mappings()]


def test_closing_a_clinic_requires_an_outcome(db, signed_in):
    identity = clinic(db)
    path = "/api/v1/clinics/" + identity
    missing = signed_in.patch(path, json={"version": 1, "status_code": "closed"})
    assert missing.status_code == 422
    assert missing.json()["error"]["details"][0]["field"] == "close_outcome"
    no_reason = signed_in.patch(path, json={"version": 1, "status_code": "closed", "close_outcome": "lost"})
    assert no_reason.status_code == 422
    assert no_reason.json()["error"]["details"][0]["field"] == "lost_reason"
    other = signed_in.patch(
        path, json={"version": 1, "status_code": "closed", "close_outcome": "lost", "lost_reason": "other"}
    )
    assert other.status_code == 422, "other needs written words in reason"
    # Nothing was half-applied by the rejected drafts.
    assert signed_in.get("/api/v1/leads/" + identity).json()["version"] == 1


def test_a_won_close_records_the_outcome_and_one_event(db, signed_in):
    identity = clinic(db, status="proposal_sent")
    response = signed_in.patch(
        "/api/v1/clinics/" + identity, json={"version": 1, "status_code": "closed", "close_outcome": "won"}
    )
    assert response.status_code == 200, response.text
    row = response.json()
    assert (row["status_code"], row["close_outcome"], row["lost_reason"]) == ("closed", "won", None)
    [event] = events(db, identity)
    assert (event["old_status_code"], event["new_status_code"], event["outcome"]) == ("proposal_sent", "closed", "won")


def test_reopening_clears_the_outcome(db, signed_in):
    identity = clinic(db)
    path = "/api/v1/clinics/" + identity
    lost = {"version": 1, "status_code": "closed", "close_outcome": "lost", "lost_reason": "price"}
    assert signed_in.patch(path, json=lost).status_code == 200
    reopened = signed_in.patch(path, json={"version": 2, "status_code": "follow_up_needed"})
    assert reopened.status_code == 200, reopened.text
    assert (reopened.json()["close_outcome"], reopened.json()["lost_reason"]) == (None, None)
    assert [e["new_status_code"] for e in events(db, identity)] == ["closed", "follow_up_needed"]
    # An outcome on an open lead is refused rather than silently stored.
    refused = signed_in.patch(path, json={"version": 3, "close_outcome": "won"})
    assert refused.status_code == 422


def test_a_legacy_closed_clinic_stays_editable_without_an_outcome(db, signed_in):
    # Closed before outcomes existed (migration 0033): unrelated edits must not force staff to pick one.
    identity = clinic(db, status="closed")
    response = signed_in.patch("/api/v1/clinics/" + identity, json={"version": 1, "next_step": "Archive"})
    assert response.status_code == 200, response.text
    assert response.json()["close_outcome"] is None


def test_inquiry_status_changes_write_status_events(db, signed_in):
    inquiry_id, *_ = inquiry(db)
    response = signed_in.patch(
        "/api/v1/inquiries/" + inquiry_id, json={"version": 1, "status_code": "awaiting_demo"}
    )
    assert response.status_code == 200, response.text
    [event] = events(db, inquiry_id)
    assert (event["inquiry_id"] is not None, event["clinic_id"], event["new_status_code"]) == (
        True, None, "awaiting_demo"
    )


def test_an_inquiry_is_not_closed_by_patch(db, signed_in):
    inquiry_id, *_ = inquiry(db)
    response = signed_in.patch("/api/v1/inquiries/" + inquiry_id, json={"version": 1, "status_code": "closed"})
    assert response.status_code == 422
    assert response.json()["error"]["code"] == "use_close_endpoint"
    outcome = signed_in.patch("/api/v1/inquiries/" + inquiry_id, json={"version": 1, "close_outcome": "lost"})
    assert outcome.status_code == 422


def test_closing_an_inquiry_as_lost(db, signed_in):
    inquiry_id, *_ = inquiry(db)
    path = f"/api/v1/inquiries/{inquiry_id}/close"
    assert signed_in.post(path, json={"version": 1, "lost_reason": "other"}).status_code == 422
    assert signed_in.post(path, json={"version": 1, "lost_reason": "won"}).status_code == 422
    assert signed_in.post(path, json={"version": 1, "lost_reason": "no_response", "outcome": "won"}).status_code == 422
    response = signed_in.post(path, json={"version": 1, "lost_reason": "no_response"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert (body["state"], body["status_code"], body["close_outcome"], body["lost_reason"], body["version"]) == (
        "closed", "closed", "lost", "no_response", 2
    )
    [event] = events(db, inquiry_id)
    assert (event["origin"], event["outcome"], event["lost_reason"]) == ("inquiry_close", "lost", "no_response")
    # It stays readable as a closed lead (SNX-83), and a second close is refused until it is reopened.
    lead = signed_in.get("/api/v1/leads/" + inquiry_id).json()
    assert (lead["status_code"], lead["close_outcome"], lead["lost_reason"]) == ("closed", "lost", "no_response")
    again = signed_in.post(path, json={"version": 2, "lost_reason": "no_response"})
    assert (again.status_code, again.json()["error"]["code"]) == (409, "inquiry_closed")


def test_the_close_endpoint_checks_the_version(db, signed_in):
    inquiry_id, *_ = inquiry(db)
    response = signed_in.post(f"/api/v1/inquiries/{inquiry_id}/close", json={"version": 7, "lost_reason": "price"})
    assert response.status_code == 409


def test_the_database_refuses_a_won_inquiry(db):
    inquiry_id, *_ = inquiry(db)
    with db.begin_nested() as savepoint:
        try:
            db.execute(
                text(
                    """UPDATE app.lead_inquiries SET version=version+1, status_code='closed', close_outcome='won'
                    WHERE inquiry_id=:id"""
                ),
                {"id": inquiry_id},
            )
        except Exception as error:  # noqa: BLE001 - asserting the constraint name below
            assert "lead_inquiries_not_won_check" in str(error)
            savepoint.rollback()
        else:
            raise AssertionError("an inquiry was stored as won")


def test_an_explicit_event_time_is_recorded_but_unreachable_over_http(db, signed_in, staff):
    """The demo history writes historical times through the real write path; the API cannot."""
    inquiry_id, *_ = inquiry(db)
    when = datetime(2026, 6, 15, 2, 30, tzinfo=timezone.utc)
    writes.close_inquiry(db, inquiry_id, InquiryClose(version=1, lost_reason="price"), staff["user_id"], at=when)
    [event] = events(db, inquiry_id)
    assert event["recorded_at"] == when
    closed_at = db.execute(
        text("SELECT closed_at FROM app.lead_inquiries WHERE inquiry_id=:id"), {"id": inquiry_id}
    ).scalar()
    assert closed_at == when
    # "at" is not part of any request model, and extra fields are rejected.
    identity = clinic(db)
    assert "at" not in RowEdit.model_fields and "at" not in InquiryClose.model_fields
    response = signed_in.patch(
        "/api/v1/clinics/" + identity, json={"version": 1, "next_step": "Call", "at": when.isoformat()}
    )
    assert response.status_code == 422
