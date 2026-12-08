"""Analytics endpoints (FR-15; docs/contracts/gold-analytics-v1.md, "API").

Mounted on the `protected` router in app/main.py, so every route needs a signed-in staff member. They read only the
published gold layer; query limits keep each response small.
"""

from fastapi import APIRouter, Query

from app.analytics import repository as repo
from app.db import Db

router = APIRouter(prefix="/analytics", tags=["analytics"])


@router.get("/overview")
def overview(conn: Db, months: int = Query(default=6, ge=1, le=12)):
    """KPIs, funnel, channel comparison, speed-to-lead, lost reasons, objections, heatmap and coverage."""
    return repo.overview(conn, months)


@router.get("/response-times")
def response_times(conn: Db, weeks: int = Query(default=26, ge=4, le=52)):
    """Weekly reply times (median, p90, share within target) per channel, oldest week first."""
    return repo.response_times(conn, weeks)


@router.get("/at-risk")
def at_risk(conn: Db, limit: int = Query(default=20, ge=1, le=100)):
    """Open leads waiting on SolTech past the reply target, longest wait first."""
    return repo.at_risk(conn, limit)
