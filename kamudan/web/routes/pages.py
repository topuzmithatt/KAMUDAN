"""Jinja2 SSR page routes and HTMX partial routes for KAMUDAN Web Application."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from urllib.parse import unquote

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import HTMLResponse
from fastapi.templating import Jinja2Templates

from kamudan.repositories.position_action_repository import PositionActionRepository
from kamudan.repositories.user_extras_repository import UserExtrasRepository
from kamudan.repositories.user_repository import UserRepository
from kamudan.services.city_service import CityService
from kamudan.services.notification_service import NotificationRepository
from kamudan.services.sbb_analytics import (
    INSTITUTION_ALIASES,
    TR_MONTH_NAMES,
    analyze_sbb_database,
    get_institution_history,
)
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
def page_ilan_detay(
    request: Request,
    job_id: int,
    pos: str | None = Query(default=None),
) -> HTMLResponse:
    ctx = _base_context(request, "ilanlar")
    db_path = get_db_path(request)
    job = get_job_detail(
        db_path,
        job_id,
        profile=ctx["profile_obj"],
        user_id=ctx["user_id"],
        focus_position=pos,
    )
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


@router.get("/ozet", response_class=HTMLResponse)
def page_ozet(request: Request) -> HTMLResponse:
    ctx = _base_context(request, "ozet")
    db_path = get_db_path(request)

    base_tab = "matched" if ctx["profile_obj"] is not None else "all"
    primary = list_active_jobs_evaluated(
        db_path,
        profile=ctx["profile_obj"],
        user_id=ctx["user_id"],
        tab=base_tab,
        page=1,
        page_size=100,
    )
    items = primary["items"]
    urgent_items = [it for it in items if it.get("is_urgent")]
    recent_items = [it for it in items if it.get("is_recent")]

    near_miss_items: list[dict[str, Any]] = []
    if ctx["profile_obj"] is not None:
        near_res = list_active_jobs_evaluated(
            db_path,
            profile=ctx["profile_obj"],
            user_id=ctx["user_id"],
            tab="near_miss",
            page=1,
            page_size=25,
        )
        near_miss_items = near_res["items"]

    ctx.update(
        {
            "urgent_items": urgent_items,
            "recent_items": recent_items,
            "near_miss_items": near_miss_items,
        }
    )
    return templates.TemplateResponse(request, "ozet.html", ctx)


@router.get("/analiz", response_class=HTMLResponse)
def page_analiz(
    request: Request,
    year: str | None = Query(default=None),
) -> HTMLResponse:
    ctx = _base_context(request, "analiz")
    db_path = get_db_path(request)

    selected_year: int | None = None
    if year and str(year).strip().isdigit():
        y_val = int(str(year).strip())
        if 2015 <= y_val <= 2035:
            selected_year = y_val

    all_summary = analyze_sbb_database(db_path=str(db_path))
    available_years = sorted((int(y) for y in all_summary.get("by_year", {}).keys() if str(y).isdigit()), reverse=True)
    summary = analyze_sbb_database(db_path=str(db_path), year=selected_year) if selected_year else all_summary

    seas = summary.get("seasonality_by_month") or {}
    max_m = max(seas.values(), default=1) or 1
    month_bars = [
        (TR_MONTH_NAMES[m], seas.get(TR_MONTH_NAMES[m], 0), round((seas.get(TR_MONTH_NAMES[m], 0) / max_m) * 100))
        for m in range(1, 13)
        if seas.get(TR_MONTH_NAMES[m], 0) > 0
    ]

    by_year = summary.get("by_year") or {}
    max_y = max(by_year.values(), default=1) or 1
    year_bars = [(yr, cnt, round((cnt / max_y) * 100)) for yr, cnt in by_year.items()]

    ctx.update(
        {
            "summary": summary,
            "selected_year": selected_year,
            "available_years": available_years,
            "month_bars": month_bars,
            "year_bars": year_bars,
        }
    )
    return templates.TemplateResponse(request, "analiz.html", ctx)


def _render_kurum_page(request: Request, query: str) -> HTMLResponse:
    ctx = _base_context(request, "kurum")
    db_path = get_db_path(request)
    clean_q = unquote(query or "").strip()
    history = get_institution_history(kurum_adi=clean_q, db_path=str(db_path)) if clean_q else None

    year_bars: list[tuple[str, int, int]] = []
    if history and history.get("found") and history.get("by_year"):
        by_y = history["by_year"]
        max_y = max(by_y.values(), default=1) or 1
        year_bars = [(yr, cnt, round((cnt / max_y) * 100)) for yr, cnt in by_y.items()]

    quick_abbr = sorted(k.upper() for k in INSTITUTION_ALIASES.keys())[:16]
    ctx.update(
        {
            "query": clean_q,
            "history": history,
            "year_bars": year_bars,
            "quick_abbreviations": quick_abbr,
        }
    )
    return templates.TemplateResponse(request, "kurum.html", ctx)


@router.get("/kurum", response_class=HTMLResponse)
def page_kurum_index(request: Request, q: str = Query(default="")) -> HTMLResponse:
    return _render_kurum_page(request, q)


@router.get("/kurum/{slug:path}", response_class=HTMLResponse)
def page_kurum_detail(request: Request, slug: str) -> HTMLResponse:
    return _render_kurum_page(request, slug)


@router.get("/takvim", response_class=HTMLResponse)
def page_takvim(request: Request) -> HTMLResponse:
    ctx = _base_context(request, "takvim")
    db_path = get_db_path(request)
    tracked_items: list[dict[str, Any]] = []
    matched_items: list[dict[str, Any]] = []

    if ctx["user_id"] is not None:
        saved_res = list_active_jobs_evaluated(
            db_path,
            profile=ctx["profile_obj"],
            user_id=ctx["user_id"],
            tab="saved",
            page=1,
            page_size=100,
        )
        applied_res = list_active_jobs_evaluated(
            db_path,
            profile=ctx["profile_obj"],
            user_id=ctx["user_id"],
            tab="applied",
            page=1,
            page_size=100,
        )
        seen_ak: set[str] = set()
        for it in saved_res["items"] + applied_res["items"]:
            if it["action_key"] not in seen_ak:
                seen_ak.add(it["action_key"])
                tracked_items.append(it)
        if ctx["profile_obj"] is not None:
            matched_res = list_active_jobs_evaluated(
                db_path,
                profile=ctx["profile_obj"],
                user_id=ctx["user_id"],
                tab="matched",
                page=1,
                page_size=100,
            )
            matched_items = matched_res["items"]

    ctx["tracked_items"] = tracked_items
    ctx["matched_items"] = matched_items
    return templates.TemplateResponse(request, "takvim.html", ctx)
