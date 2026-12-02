"""Existing clinics an inquiry may be (SNX-74, google-calendar-v1.md "API and dashboard").

Before confirming a booking inquiry as a new clinic, staff see the clinics it may already be, so a clinic from the
workbook import is linked rather than duplicated. All data is synthetic.
"""

from sqlalchemy import text

from test_booking_confirmation import PERSON, booking_inquiry
from test_leads import db, inquiry, publish  # noqa: F401 - db is a fixture


def add_clinic(conn, name, email=None, number=None):
    return str(
        conn.execute(
            text(
                """INSERT INTO app.clinics (clinic_name, origin, email, contact_number)
                   VALUES (:name, 'import', :email, :number) RETURNING clinic_id"""
            ),
            dict(name=name, email=email, number=number),
        ).scalar_one()
    )


def matches(client, identity):
    response = client.get(f"/api/v1/inquiries/{identity}/clinic-matches")
    assert response.status_code == 200, response.text
    return {item["clinic_name"]: item["basis"] for item in response.json()["items"]}


def test_a_booking_inquiry_matches_by_name_email_and_number_with_the_basis_explained(db, signed_in):
    identity, _, _ = booking_inquiry(db)  # form: "Brightside Family Clinic", 0900-000-0002
    add_clinic(db, "Brightside Family Clinic")
    add_clinic(db, "Brightside Family Medical Center")  # equal once generic words are dropped
    add_clinic(db, "Brightside Dental")  # shares a word only: candidates-v1 never pairs on that
    add_clinic(db, "Northpoint Clinic", email=PERSON.upper())  # email compared case-insensitively
    add_clinic(db, "Harbor Clinic", number="+63 900 000 0002")  # same last 10 digits
    add_clinic(db, "Unrelated Clinic", email="other@example.test", number="0911 111 1111")
    publish(db)

    assert matches(signed_in, identity) == {
        "Brightside Family Clinic": ["exact_name"],
        "Brightside Family Medical Center": ["similar_name"],
        "Northpoint Clinic": ["shared_email"],
        "Harbor Clinic": ["shared_phone"],
    }


def test_the_strongest_match_comes_first(db, signed_in):
    identity, _, _ = booking_inquiry(db)
    add_clinic(db, "Brightside Family Medical Center")
    add_clinic(db, "Brightside Family Clinic", email=PERSON)
    publish(db)

    names = list(matches(signed_in, identity))

    assert names == ["Brightside Family Clinic", "Brightside Family Medical Center"]  # two bases before one


def test_an_email_inquiry_without_a_proposal_can_still_match_by_email(db, signed_in):
    identity, *_ = inquiry(db)  # lead@example.test, no booking
    add_clinic(db, "Lead Clinic", email="lead@example.test")
    publish(db)

    assert matches(signed_in, identity) == {"Lead Clinic": ["shared_email"]}


def test_a_closed_or_unknown_inquiry_has_no_matches_to_show(db, signed_in):
    identity, *_ = inquiry(db)
    db.execute(text("UPDATE app.lead_inquiries SET state = 'closed', closed_at = now(), version = version + 1 WHERE inquiry_id = :id"),
               {"id": identity})

    response = signed_in.get(f"/api/v1/inquiries/{identity}/clinic-matches")

    assert response.status_code == 404
