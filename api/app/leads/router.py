"""SNX-30 routes are mounted under the authenticated application router."""

from datetime import date, datetime, timezone
from uuid import UUID
from fastapi import APIRouter, Query, Response
from app.auth.router import CurrentStaff
from app.db import Db
from .models import RowEdit, Confirmation, InquiryClose, InquiryReopen, ManualClinicCreate, Status
from . import export, repository as repo, writes

router = APIRouter(tags=["leads"])


@router.get("/leads")
def leads(
    conn: Db,
    status: Status | None = None,
    q: str = Query(default="", max_length=300),
    next_action_date: date | None = None,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = None,
):
    return repo.list_leads(
        conn,
        status=status,
        q=q.strip(),
        next_action=next_action_date.isoformat() if next_action_date else None,
        limit=limit,
        cursor=cursor,
    )


@router.get("/leads/due")
def due(
    conn: Db,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = None,
    business_date: date | None = Query(default=None, alias="date"),
):
    """An explicit staff/operator test date never changes the default Manila calendar rule."""
    return repo.list_leads(
        conn,
        mode="due",
        limit=limit,
        cursor=cursor,
        business_date=business_date.isoformat() if business_date else None,
    )


@router.get("/leads/needs-name")
def needs_name(
    conn: Db, limit: int = Query(default=50, ge=1, le=100), cursor: str | None = None
):
    return repo.list_leads(conn, mode="needs-name", limit=limit, cursor=cursor)


@router.get("/leads/suggested")
def suggested(
    conn: Db, limit: int = Query(default=50, ge=1, le=100), cursor: str | None = None
):
    """SNX-75: leads with a suggested follow-up (lead-follow-up-v1.md), in the rules' order."""
    return repo.list_leads(conn, mode="suggested", limit=limit, cursor=cursor)


@router.get("/pipeline/status")
def pipeline_status(conn: Db):
    return repo.metadata(conn)


# Declared before /leads/{lead_id}, which would otherwise take "export" as a lead ID.
@router.get("/leads/export")
def export_leads(conn: Db) -> Response:
    """FR-19 spreadsheet download (SNX-53): the All leads snapshot as .xlsx. Signed-in staff only, like every lead
    route on the protected router. no-store keeps lead data out of shared and browser caches."""
    exported_at = datetime.now(timezone.utc)
    body = export.build_workbook(export.export_rows(conn), exported_at)
    return Response(
        content=body,
        media_type=export.XLSX,
        headers={
            "Content-Disposition": f'attachment; filename="{export.export_filename(exported_at)}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/leads/{lead_id}")
def lead(lead_id: UUID, conn: Db):
    return repo.detail(conn, lead_id)


@router.get("/leads/{lead_id}/history")
def history(
    lead_id: UUID,
    conn: Db,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = None,
):
    return repo.history(conn, lead_id, limit, cursor)


@router.get("/leads/{lead_id}/meetings")
def lead_meetings(
    lead_id: UUID,
    conn: Db,
    limit: int = Query(default=50, ge=1, le=100),
    cursor: str | None = None,
):
    """SNX-74: the lead's calendar meetings that pass the live link check (google-calendar-v1.md)."""
    return repo.meetings(conn, lead_id, limit, cursor)


@router.patch("/clinics/{lead_id}")
def clinic_edit(lead_id: UUID, body: RowEdit, conn: Db, user: CurrentStaff):
    return writes.edit(conn, "clinic", lead_id, body, user.user_id)


@router.post("/clinics", status_code=201)
def clinic_create(body: ManualClinicCreate, conn: Db, user: CurrentStaff):
    """Create an outbound clinic with staff attribution and an atomic field/status audit (SNX-48)."""
    return writes.create_manual_clinic(conn, body, user.user_id)


@router.patch("/inquiries/{lead_id}")
def inquiry_edit(lead_id: UUID, body: RowEdit, conn: Db, user: CurrentStaff):
    return writes.edit(conn, "inquiry", lead_id, body, user.user_id)


@router.post("/inquiries/{lead_id}/close")
def inquiry_close(lead_id: UUID, body: InquiryClose, conn: Db, user: CurrentStaff):
    """Close an open inquiry as lost, without naming its clinic (gold-analytics-v1.md)."""
    return writes.close_inquiry(conn, lead_id, body, user.user_id)


@router.post("/inquiries/{lead_id}/reopen")
def inquiry_reopen(lead_id: UUID, body: InquiryReopen, conn: Db, user: CurrentStaff):
    """Reopen an inquiry closed as lost: back in the open lists, outcome cleared, audited (SNX-83)."""
    return writes.reopen_inquiry(conn, lead_id, body, user.user_id)


@router.get("/inquiries/{lead_id}/clinic-matches")
def clinic_matches(lead_id: UUID, conn: Db):
    """SNX-74: existing clinics this open inquiry may be, by email, proposed name or proposed number."""
    return repo.clinic_matches(conn, lead_id)


@router.post("/inquiries/{lead_id}/confirm-clinic")
def confirm(lead_id: UUID, body: Confirmation, conn: Db, user: CurrentStaff):
    return writes.confirm(conn, lead_id, body, user.user_id)
