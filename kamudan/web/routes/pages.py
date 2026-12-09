"""Jinja2 SSR page routes and HTMX partial routes for KAMUDAN Web Application."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from kamudan.repositories.user_extras_repository import UserExtrasRepository
from kamudan.repositories.user_repository import UserRepository
from kamudan.services.city_service import CityService
from kamudan.services.notification_service import NotificationRepository
from kamudan.web.deps import (
    get_current_user_id,
    get_db_path,
    serialize_profile,
)
from kamudan.web.services import get_job_detail, list_active_jobs_evaluated

TEMPLATES_DIR = Path(__file__).resolve().parent.parent / "templates"
templates = Jinja2Templates(directory=str(TEMPLATES_DIR))

router = APIRouter(tags=["pages"])


def _base_context(request: Request, active_nav: str) -> dict[str, Any]:
    db_path = get_db_path(request)
    user_id = get_current_user_id(request)
    current_user = None
    profile_obj = None
    profile_dict = None
    if user_id is not None:
        u_repo = UserRepository(db_path)
        current_user = u_repo.get_user(user_id)
        profile_obj = u_repo.get_profile(user_id)
        try:
            kw = UserExtrasRepository(db_path).get_keyword_filters(user_id)
        except Exception:
            kw = {"exclude": [], "prefer": []}
        profile_dict = serialize_profile(profile_obj, kw)
    return {
        "request": request,
        "active_nav": active_nav,
        "current_user": current_user,
        "user_id": user_id,
        "profile_obj": profile_obj,
        "profile": profile_dict,
    }


@router.get("/", response_class=HTMLResponse)
def page_ilanlar(
    request: Request,
    tab: str | None = Query(default=None),
    q: str = Query(default=""),
    city: str = Query(default=""),
    source: str = Query(default=""),
    page: int = Query(default=1, ge=1),
) -> HTMLResponse:
    ctx = _base_context(request, "ilanlar")
    db_path = get_db_path(request)
    data = list_active_jobs_evaluated(
        db_path,
        profile=ctx["profile_obj"],
        user_id=ctx["user_id"],
        tab=tab,
        q=q,
        city=city,
        source=source,
        page=page,
        page_size=20,
    )
    ctx.update(
        {
            "data": data,
            "q": q,
            "city": city,
            "source": source,
            "provinces": CityService().all_provinces,
        }
    )
    return templates.TemplateResponse(request, "ilanlar.html", ctx)


@router.get("/partials/jobs", response_class=HTMLResponse)
def partial_jobs_list(
    request: Request,
    tab: str | None = Query(default=None),
    q: str = Query(default=""),
    city: str = Query(default=""),
    source: str = Query(default=""),
    page: int = Query(default=1, ge=1),
) -> HTMLResponse:
    ctx = _base_context(request, "ilanlar")
    db_path = get_db_path(request)
    data = list_active_jobs_evaluated(
        db_path,
        profile=ctx["profile_obj"],
        user_id=ctx["user_id"],
        tab=tab,
        q=q,
        city=city,
        source=source,
        page=page,
        page_size=20,
    )
    return templates.TemplateResponse(request, "partials/job_list.html", {"request": request, "data": data})


@router.get("/ilan/{job_id}", response_class=HTMLResponse)
def page_ilan_detay(request: Request, job_id: int) -> HTMLResponse:
    ctx = _base_context(request, "ilanlar")
    db_path = get_db_path(request)
    job = get_job_detail(db_path, job_id, profile=ctx["profile_obj"], user_id=ctx["user_id"])
    if job is None:
        raise HTTPException(status_code=404, detail="İlan bulunamadı.")
    ctx["job"] = job
    return templates.TemplateResponse(request, "ilan_detay.html", ctx)


@router.get("/profil", response_class=HTMLResponse)
def page_profil(request: Request) -> HTMLResponse:
    ctx = _base_context(request, "profil")
    db_path = get_db_path(request)
    notif_settings = None
    if ctx["user_id"] is not None:
        try:
            notif_settings = NotificationRepository(str(db_path)).get_settings(ctx["user_id"])
        except Exception:
            notif_settings = None
    ctx.update(
        {
            "provinces": CityService().all_provinces,
            "notif_settings": notif_settings,
        }
    )
    return templates.TemplateResponse(request, "profil.html", ctx)
