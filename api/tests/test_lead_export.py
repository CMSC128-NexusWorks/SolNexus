"""FR-19 lead spreadsheet download (SNX-53, docs/contracts/phase1-data-api-v1.md "Dashboard and export semantics").

GET /leads/export is the All leads list as .xlsx: the contract's columns only, the same effective values staff see,
unknown clinic names left blank, formula-looking text kept as text, and a format marker that keeps an export from being
uploaded back as the legacy workbook. Real routes against a migrated database, synthetic rows only.
"""

from io import BytesIO

from openpyxl import load_workbook
from sqlalchemy import text

from app.leads.export import COLUMNS, EXPORT_FORMAT, XLSX
from test_closed_lead_archive import closed_inquiry
from test_leads import clinic, db, inquiry  # noqa: F401 - db is a fixture used by name


def download(signed_in):
    response = signed_in.get("/api/v1/leads/export")
    assert response.status_code == 200, response.text
    return response, load_workbook(BytesIO(response.content))


def rows_by_id(workbook):
    sheet = workbook["Leads"]
    header, *rows = [list(row) for row in sheet.iter_rows(values_only=True)]
    assert header == COLUMNS
    return {row[0]: dict(zip(header, row)) for row in rows}


def test_the_export_requires_a_signed_in_staff_member(client):
    response = client.get("/api/v1/leads/export")

    assert response.status_code == 401


def test_the_export_is_the_all_leads_list_with_the_contract_columns(db, signed_in):
    imported = clinic(db, name="Harbor Test Clinic", origin="import")
    db.execute(
        text("UPDATE app.clinics SET point_person='Sam Example', province='Synthetic Province', version=version+1 WHERE clinic_id=:id"),
        {"id": imported},
    )
    manual = signed_in.post(
        "/api/v1/clinics",
        json={"clinic_name": "Northwind Synthetic Clinic", "discovery_source": "referral"},
    )
    assert manual.status_code == 201, manual.text
    manual_id = manual.json()["clinic_id"]
    inquiry_id, *_ = inquiry(db)
    # An edit staff just made shows in the export as it does in the list, before any silver refresh.
    edit = signed_in.patch("/api/v1/clinics/" + imported, json={"version": 2, "next_step": "Send the brochure"})
    assert edit.status_code == 200, edit.text

    response, workbook = download(signed_in)

    assert response.headers["content-type"] == XLSX
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-disposition"].startswith('attachment; filename="solnexus-leads-')
    listed = signed_in.get("/api/v1/leads", params={"limit": 100}).json()["items"]
    exported = rows_by_id(workbook)
    assert set(exported) == {row["lead_id"] for row in listed}
    for row in listed:
        for column in ("clinic_name", "contact_person", "contact_number", "email", "status_code", "next_step"):
            assert exported[row["lead_id"]][column] == row[column], (row["lead_id"], column)

    assert exported[imported]["next_step"] == "Send the brochure"
    assert (exported[imported]["point_person"], exported[imported]["province"]) == ("Sam Example", "Synthetic Province")
    assert (exported[imported]["origin"], exported[manual_id]["origin"]) == ("import", "manual")
    assert exported[manual_id]["discovery_source"] == "referral"
    # An inquiry's clinic name is unknown: blank, with the state saying so, never a guess.
    unknown = exported[inquiry_id]
    assert (unknown["record_type"], unknown["clinic_name"], unknown["clinic_name_state"]) == ("inquiry", None, "unknown")
    assert (unknown["email"], unknown["origin"]) == ("lead@example.test", "gmail")

    info = dict(workbook["Export info"].iter_rows(values_only=True))
    assert info["format"] == EXPORT_FORMAT
    assert info["rows"] == len(listed)


def test_an_inquiry_closed_as_lost_is_exported_like_a_closed_clinic(db, signed_in):
    inquiry_id = closed_inquiry(db, signed_in)

    _, workbook = download(signed_in)

    assert rows_by_id(workbook)[inquiry_id]["status_code"] == "closed"


def test_formula_looking_text_is_kept_as_text(db, signed_in):
    clinic_id = clinic(db, name="=HYPERLINK(\"http://example.test\",\"Click\")")
    db.execute(
        text("UPDATE app.clinics SET contact_number='+63 917 000 0101', calling_notes='-- call after lunch', version=version+1 WHERE clinic_id=:id"),
        {"id": clinic_id},
    )

    _, workbook = download(signed_in)

    sheet = workbook["Leads"]
    row = next(cells for cells in sheet.iter_rows(min_row=2) if cells[0].value == clinic_id)
    cells = {COLUMNS[i]: cell for i, cell in enumerate(row)}
    for column, value in (
        ("clinic_name", "=HYPERLINK(\"http://example.test\",\"Click\")"),
        ("contact_number", "+63 917 000 0101"),
        ("calling_notes", "-- call after lunch"),
    ):
        # The value is unchanged, stored as text (not a formula), with the quote prefix so an edit keeps it text.
        assert (cells[column].value, cells[column].data_type, cells[column].quotePrefix) == (value, "s", True), column


def test_an_export_cannot_be_uploaded_back_as_the_legacy_workbook(db, signed_in):
    clinic(db)
    response, _ = download(signed_in)

    upload = signed_in.post(
        "/api/v1/imports",
        files={"file": ("solnexus-leads.xlsx", response.content, XLSX)},
    )

    assert upload.status_code == 422, upload.text
    assert upload.json()["error"]["code"] == "unsupported_workbook_format"
