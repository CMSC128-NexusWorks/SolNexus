"""FR-19 lead spreadsheet download (SNX-53, docs/contracts/phase1-data-api-v1.md "Dashboard and export semantics").

The export is a current snapshot of the All leads list, not a backup or an import source. It reads the same effective
rows as GET /leads (effective_sql), so every value agrees with what staff see on the dashboard, and adds the two
contract columns the list does not carry (point_person, origin). It never includes message bodies, interaction
history, AI insight or import evidence: only the contract's columns are written.
"""

from datetime import date, datetime, timezone
from io import BytesIO
from zoneinfo import ZoneInfo

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from sqlalchemy import text

from .repository import effective_sql

# Bump when columns or their meaning change. Written on the info sheet, so a reader can tell versions apart, and the
# workbook's sheet names are not the legacy import's, so uploading an export is refused rather than read as leads.
EXPORT_FORMAT = "solnexus-lead-export-v1"
MANILA = ZoneInfo("Asia/Manila")
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

COLUMNS = [
    "lead_id",
    "record_type",
    "clinic_name",
    "clinic_name_state",
    "contact_person",
    "contact_number",
    "email",
    "region",
    "province",
    "municipality",
    "address",
    "status_code",
    "next_action_date",
    "next_step",
    "calling_notes",
    "person_spoken_to",
    "point_person",
    "discovery_source",
    "last_contact_at",
    "origin",
]

# Text that a spreadsheet may run as a formula when it starts with one of these (CSV/formula injection). Such cells
# are stored as text with Excel's quote prefix, so the value is shown exactly and stays text if staff edit it.
FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def export_rows(conn) -> list[dict]:
    """Every All leads row (closed clinics and inquiries closed as lost included, SNX-83), in All leads order.

    point_person and origin come from the clinic row. An inquiry has neither: its origin is the channel that opened it,
    and its clinic_name stays blank with clinic_name_state=unknown, never a guessed or proposed name.
    """
    query = effective_sql() + """
    SELECT e.lead_id, e.record_type, e.clinic_name, e.clinic_name_state, e.contact_person, e.contact_number,
      e.email, e.region, e.province, e.municipality, e.address, e.status_code, e.next_action_date, e.next_step,
      e.calling_notes, e.person_spoken_to, c.point_person, e.discovery_source, e.last_contact_at,
      CASE WHEN e.record_type = 'clinic' THEN c.origin ELSE e.channels[1] END AS origin
    FROM effective e LEFT JOIN app.clinics c ON c.clinic_id = e.clinic_id
    ORDER BY lower(coalesce(e.clinic_name, 'Clinic name unknown')), e.record_type, e.lead_id::text
    """
    return [dict(row) for row in conn.execute(text(query)).mappings()]


def _cell_value(value):
    """A value as the workbook should hold it: Manila-local times, real dates, and strings openpyxl can store."""
    if isinstance(value, datetime):
        # Excel has no time zones, so write Manila wall time; the info sheet says so.
        return value.astimezone(MANILA).replace(tzinfo=None)
    if isinstance(value, str):
        # Control characters (from a pasted workbook cell, say) are invalid in xlsx and would fail the whole download.
        return ILLEGAL_CHARACTERS_RE.sub("", value)
    if value is None or isinstance(value, date):
        return value
    return str(value)


def build_workbook(rows: list[dict], exported_at: datetime) -> bytes:
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Leads"
    sheet.append(COLUMNS)
    for row in rows:
        sheet.append([_cell_value(row[column]) for column in COLUMNS])
    for cells in sheet.iter_rows(min_row=2):
        for cell in cells:
            if isinstance(cell.value, datetime):
                cell.number_format = "yyyy-mm-dd hh:mm"
            elif isinstance(cell.value, date):
                cell.number_format = "yyyy-mm-dd"
            elif isinstance(cell.value, str) and cell.value.startswith(FORMULA_START):
                # openpyxl would otherwise store "=..." as a live formula.
                cell.data_type = "s"
                cell.quotePrefix = True
    sheet.freeze_panes = "A2"

    info = workbook.create_sheet("Export info")
    for label, value in (
        ("format", EXPORT_FORMAT),
        ("exported_at_utc", exported_at.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")),
        ("exported_at_manila", exported_at.astimezone(MANILA).strftime("%Y-%m-%d %H:%M")),
        ("rows", len(rows)),
        ("times", "Dates and times are Asia/Manila."),
        ("note", "A snapshot of SolNexus All leads. Edit leads in SolNexus; this file is not imported back."),
    ):
        info.append([label, value])

    buffer = BytesIO()
    workbook.save(buffer)
    return buffer.getvalue()


def export_filename(exported_at: datetime) -> str:
    """Dated by the Manila business calendar, like the dashboard's own download name."""
    return f"solnexus-leads-{exported_at.astimezone(MANILA).date().isoformat()}.xlsx"
