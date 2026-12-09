"""JSON API endpoints for SBB 2020-2026 historical analytics and institution history."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Query, Request

from kamudan.services.sbb_analytics import (
    INSTITUTION_ALIASES,
    analyze_sbb_database,
    get_institution_history,
)
from kamudan.web.deps import get_db_path

router = APIRouter(prefix="/api", tags=["analytics"])


@router.get("/analytics")
def api_analytics(
    request: Request,
    year: int | None = Query(default=None, ge=2015, le=2035),
    institution: str | None = Query(default=None),
) -> dict[str, Any]:
    """Return read-only SBB historical, seasonal, and KPSS analytics directly from SbbAnalyticsService."""
    db_path = get_db_path(request)
    return analyze_sbb_database(
        db_path=str(db_path),
        year=year,
        institution_query=institution,
    )


@router.get("/institutions/{query}")
def api_institution_history(
    request: Request,
    query: str,
) -> dict[str, Any]:
    """Return active jobs and historical hiring calendar for an institution (supports 26 Turkish abbreviations)."""
    db_path = get_db_path(request)
    history = get_institution_history(kurum_adi=query, db_path=str(db_path))
    history["known_abbreviations"] = sorted(k.upper() for k in INSTITUTION_ALIASES.keys())
    return history
