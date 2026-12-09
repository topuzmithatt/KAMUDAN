"""JSON API endpoints for jobs, guest evaluation, OSYM qualification search, locations, actions, notes, and .ics."""

from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request, Response

from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.position_action_repository import (
    PositionActionRepository,
    position_action_key,
)
from kamudan.repositories.qualification_repository import QualificationRepository, normalize_tr
from kamudan.repositories.user_extras_repository import UserExtrasRepository
from kamudan.repositories.user_repository import UserRepository
from kamudan.services.calendar_service import build_ics_calendar
from kamudan.services.city_service import CityService
from kamudan.web.deps import (
    build_profile_from_payload,
    ensure_wal_pragmas,
    get_current_user_id,
    get_db_path,
)
from kamudan.web.schemas import (
    GuestCalendarRequest,
    GuestEvaluateRequest,
    PositionActionRequest,
    PositionNoteRequest,
    ProfilePayload,
)
from kamudan.web.services import (
    get_job_detail,
    list_active_jobs_evaluated,
    list_calendar_items,
    resolve_position_action_key,
)

router = APIRouter(prefix="/api", tags=["jobs"])

_ACTION_MAP = {
    "save": "saved",
    "apply": "applied",
    "hide": "hidden",
}


@router.get("/jobs")
def api_list_jobs(
    request: Request,
    tab: str | None = Query(default=None),
    q: str = Query(default=""),
    city: str = Query(default=""),
    source: str = Query(default=""),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    """List active jobs with optional authenticated profile matching, tabs, search, and pagination."""
    db_path = get_db_path(request)
    user_id = get_current_user_id(request)
    profile = UserRepository(db_path).get_profile(user_id) if user_id is not None else None
    return list_active_jobs_evaluated(
        db_path,
        profile=profile,
        user_id=user_id,
        tab=tab,
        q=q,
        city=city,
        source=source,
        page=page,
        page_size=page_size,
    )


@router.post("/jobs/evaluate")
def api_evaluate_guest_jobs(
    request: Request,
    body: GuestEvaluateRequest,
) -> dict[str, Any]:
    """Evaluate active jobs against an unauthenticated guest profile JSON (localStorage) via MatchingEngine."""
    db_path = get_db_path(request)
    payload_dict = body.profile.model_dump()
    profile = build_profile_from_payload(payload_dict, user_id=0, db_path=db_path)

    guest_actions: dict[str, set[str]] | None = None
    if body.actions:
        guest_actions = {
            "saved": set(body.actions.get("saved") or []),
            "applied": set(body.actions.get("applied") or []),
            "hidden": set(body.actions.get("hidden") or []),
        }
    kw = payload_dict.get("keyword_filters") or {"exclude": [], "prefer": []}

    return list_active_jobs_evaluated(
        db_path,
        profile=profile,
        user_id=None,
        tab=body.tab,
        q=body.q,
        city=body.city,
        source=body.source,
        page=body.page,
        page_size=body.page_size,
        guest_actions=guest_actions,
        guest_keyword_filters=kw,
    )


@router.get("/jobs/{job_id}")
def api_get_job_detail(
    request: Request,
    job_id: int,
    pos: str | None = Query(default=None),
) -> dict[str, Any]:
    """Return full detail for a job posting and all its positions."""
    db_path = get_db_path(request)
    user_id = get_current_user_id(request)
    profile = UserRepository(db_path).get_profile(user_id) if user_id is not None else None
    detail = get_job_detail(db_path, job_id, profile=profile, user_id=user_id, focus_position=pos)
    if detail is None:
        raise HTTPException(status_code=404, detail="İlan bulunamadı.")
    return detail


@router.post("/jobs/{job_id}/evaluate")
def api_evaluate_single_job_guest(
    request: Request,
    job_id: int,
    body: ProfilePayload,
    pos: str | None = Query(default=None),
) -> dict[str, Any]:
    """Evaluate a single job posting against a guest profile (used by slide-over drawer & detail page)."""
    db_path = get_db_path(request)
    profile = build_profile_from_payload(body.model_dump(), user_id=0, db_path=db_path)
    detail = get_job_detail(db_path, job_id, profile=profile, user_id=None, focus_position=pos)
    if detail is None:
        raise HTTPException(status_code=404, detail="İlan bulunamadı.")
    return detail


@router.get("/qualifications/search")
def api_search_qualifications(
    request: Request,
    level: str = Query(default="lisans"),
    q: str = Query(default=""),
    limit: int = Query(default=25, ge=1, le=100),
) -> dict[str, Any]:
    """Search official OSYM qualification codes and programs in SQLite (NEVER fabricates codes)."""
    db_path = get_db_path(request)
    norm_level = level.strip().lower()
    if norm_level in ("yuksek_lisans", "doktora", "yukseklisans"):
        norm_level = "lisans"
    if norm_level not in ("ortaogretim", "onlisans", "lisans", "all"):
        norm_level = "lisans"

    q_clean = (q or "").strip()
    norm_q = normalize_tr(q_clean)
    q_repo = QualificationRepository(db_path, read_only=True)

    results: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()

    # Direct code match first
    if q_clean.isdigit():
        for entry in q_repo.find_by_code(q_clean):
            if norm_level != "all" and entry.level != norm_level:
                continue
            label = (
                entry.program_names_derived[0]
                if entry.program_names_derived
                else (entry.field_branch_name or entry.education_condition_raw[:80])
            )
            key = (entry.code, label)
            if key not in seen:
                seen.add(key)
                results.append(
                    {
                        "code": entry.code,
                        "level": entry.level,
                        "program_name": label,
                        "condition_raw": entry.education_condition_raw,
                        "field_branch_name": entry.field_branch_name,
                    }
                )

    if norm_q:
        from kamudan.web.deps import open_web_db

        search_levels = ["ortaogretim", "onlisans", "lisans"] if norm_level == "all" else [norm_level]
        with open_web_db(db_path, read_only=True) as conn:
            placeholders = ",".join("?" for _ in search_levels)
            rows = conn.execute(
                f"""
                SELECT level, code, education_condition_raw, field_branch_name, program_names_derived
                FROM qualifications
                WHERE level IN ({placeholders})
                """,
                tuple(search_levels),
            ).fetchall()

        for row in rows:
            lvl = str(row["level"])
            code = str(row["code"])
            cond_raw = str(row["education_condition_raw"] or "")
            fb_name = row["field_branch_name"] or ""
            if lvl == "ortaogretim":
                if norm_q in normalize_tr(fb_name) or norm_q in normalize_tr(cond_raw):
                    label = fb_name or cond_raw[:90]
                    key = (code, label)
                    if key not in seen:
                        seen.add(key)
                        results.append(
                            {
                                "code": code,
                                "level": lvl,
                                "program_name": label,
                                "condition_raw": cond_raw,
                                "field_branch_name": fb_name or None,
                            }
                        )
            else:
                progs: list[str] = json.loads(row["program_names_derived"] or "[]")
                matched_progs = [p for p in progs if norm_q in normalize_tr(p) or normalize_tr(p) in norm_q]
                for prog_name in matched_progs:
                    key = (code, prog_name)
                    if key not in seen:
                        seen.add(key)
                        results.append(
                            {
                                "code": code,
                                "level": lvl,
                                "program_name": prog_name,
                                "condition_raw": cond_raw,
                                "field_branch_name": None,
                            }
                        )

    # Deduplicate and rank exact matches first
    def _rank(item: dict[str, Any]) -> tuple[int, int, str]:
        pn = normalize_tr(item["program_name"])
        if item["code"] == q_clean:
            return (0, 0, pn)
        if pn == norm_q:
            return (1, 0, pn)
        if pn.startswith(norm_q):
            return (2, len(pn), pn)
        return (3, len(pn), pn)

    results.sort(key=_rank)
    return {
        "level": norm_level,
        "query": q_clean,
        "count": len(results[:limit]),
        "items": results[:limit],
    }


@router.get("/locations")
def api_locations() -> dict[str, Any]:
    """Return canonical list of all 81 Turkish provinces."""
    provs = CityService().all_provinces
    return {"count": len(provs), "provinces": provs}


@router.post("/positions/{position_id:path}/action")
def api_position_action(
    request: Request,
    position_id: str,
    body: PositionActionRequest,
) -> dict[str, Any]:
    """Toggle save/apply/hide or clear actions on a position for authenticated users."""
    user_id = get_current_user_id(request)
    if user_id is None:
        raise HTTPException(
            status_code=401,
            detail="İşlemi hesabınıza kaydetmek için Telegram hesabınızı bağlayın veya misafir modunu kullanın.",
        )

    db_path = get_db_path(request)
    ensure_wal_pragmas(db_path)
    action_key = resolve_position_action_key(db_path, position_id)
    if not action_key:
        raise HTTPException(status_code=404, detail="Pozisyon bulunamadı.")

    repo = PositionActionRepository(db_path)
    if body.action == "clear":
        current = repo.get_position_actions(user_id, action_key)
        for act in list(current):
            repo.toggle_action(user_id, action_key, act)
        return {"action_key": action_key, "actions": [], "active": False}

    db_action = _ACTION_MAP[body.action]
    now_active = repo.toggle_action(user_id, action_key, db_action)
    updated = sorted(repo.get_position_actions(user_id, action_key))
    return {"action_key": action_key, "action": db_action, "active": now_active, "actions": updated}


@router.put("/positions/{position_id:path}/note")
def api_position_note(
    request: Request,
    position_id: str,
    body: PositionNoteRequest,
) -> dict[str, Any]:
    """Set or clear a personal tracking note on a position (synced with Telegram /not)."""
    user_id = get_current_user_id(request)
    if user_id is None:
        raise HTTPException(
            status_code=401,
            detail="Kişisel not kaydetmek için Telegram hesabınızı bağlayın.",
        )

    db_path = get_db_path(request)
    ensure_wal_pragmas(db_path)
    action_key = resolve_position_action_key(db_path, position_id)
    if not action_key:
        raise HTTPException(status_code=404, detail="Pozisyon bulunamadı.")

    extras = UserExtrasRepository(db_path)
    extras.set_note(user_id, action_key, body.note)
    saved_note = extras.get_note(user_id, action_key) or ""
    return {"action_key": action_key, "note": saved_note}


@router.post("/calendar/items")
def api_calendar_items(
    request: Request,
    body: GuestCalendarRequest,
) -> dict[str, Any]:
    """Return tracked & matched calendar items (including dimmed expired entries) for /takvim."""
    db_path = get_db_path(request)
    user_id = get_current_user_id(request)
    if user_id is not None:
        profile = UserRepository(db_path).get_profile(user_id)
        return list_calendar_items(db_path, profile=profile, user_id=user_id)

    profile = None
    kw: dict[str, list[str]] = {"exclude": [], "prefer": []}
    if body.profile is not None:
        payload_dict = body.profile.model_dump()
        profile = build_profile_from_payload(payload_dict, user_id=0, db_path=db_path)
        kw = payload_dict.get("keyword_filters") or kw

    guest_actions: dict[str, set[str]] | None = None
    if body.actions:
        guest_actions = {
            "saved": set(body.actions.get("saved") or []),
            "applied": set(body.actions.get("applied") or []),
            "hidden": set(body.actions.get("hidden") or []),
        }
    return list_calendar_items(
        db_path,
        profile=profile,
        user_id=None,
        guest_actions=guest_actions,
        guest_keyword_filters=kw,
    )


@router.get("/calendar.ics")
def api_calendar_ics(
    request: Request,
    scope: str = Query(default="saved"),
    job_id: int | None = Query(default=None),
    keys: str | None = Query(default=None),
) -> Response:
    """Export RFC 5545 .ics calendar file for a single job or saved/applied positions."""
    db_path = get_db_path(request)
    repo = JobRepository(str(db_path))
    all_jobs = repo.list_all_jobs(include_quarantined=False)

    items: list[tuple[Any, Any, str | None]] = []
    cal_name = "KAMUDAN Son Başvuru Takvimi"
    filename = "kamudan_takvim.ics"

    if scope == "job" and job_id is not None:
        for j in all_jobs:
            if j.id == job_id:
                if not j.is_active:
                    break
                for p in j.positions:
                    items.append((j, p, None))
                cal_name = f"KAMUDAN - {j.institution}"
                filename = f"kamudan_ilan_{job_id}.ics"
                break
    else:
        user_id = get_current_user_id(request)
        target_keys: set[str] = set()
        notes_map: dict[str, str] = {}

        if keys:
            target_keys = {k.strip() for k in keys.split(",") if k.strip()}
        elif user_id is not None:
            acts = PositionActionRepository(db_path).get_user_actions(user_id)
            notes_map = UserExtrasRepository(db_path).get_all_notes(user_id)
            if scope == "applied":
                target_keys = acts["applied"]
                filename = "kamudan_basvurular.ics"
            elif scope == "all_tracked":
                target_keys = acts["saved"] | acts["applied"]
                filename = "kamudan_takipler.ics"
            else:
                target_keys = acts["saved"]
                filename = "kamudan_kaydedilenler.ics"

        for j in all_jobs:
            if not j.is_active:
                continue
            for p in j.positions:
                ak = position_action_key(j, p)
                if ak in target_keys:
                    items.append((j, p, notes_map.get(ak)))

    ics_bytes = build_ics_calendar(items, cal_name=cal_name)
    if not ics_bytes:
        raise HTTPException(
            status_code=404,
            detail="Takvime aktarılacak son başvuru tarihli ilan bulunamadı.",
        )

    return Response(
        content=ics_bytes,
        media_type="text/calendar; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
