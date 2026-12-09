"""Thin adapter layer translating domain models & MatchingEngine outputs into Web view models.

Strictly reuses existing core services (IlanlarService, MatchingEngine, LocationResolver,
PositionActionRepository, UserExtrasRepository, CalendarService) with ZERO logic duplication.
"""

from __future__ import annotations

import datetime
import json
import math
from pathlib import Path
from typing import Any

from kamudan.config import EDUCATION_LEVELS
from kamudan.handlers.ilanlar_handler import (
    CRITICAL_CATEGORIES,
    IlanlarService,
    _compact_city,
    _compact_critical_warnings,
    _compact_reason,
    _fold_turkish,
    _format_matched_fields,
    _format_short_deadline,
    _format_unverified_conflicted_fields,
    _is_job_recent,
    _is_position_nokpss,
    _matches_search_query,
    _pretty_institution,
    categorize_uncontrolled_item,
    clean_display_title,
    extract_job_links_and_meta,
    format_turkish_date,
    get_job_sort_key,
    get_upcoming_start_info,
    is_job_expired,
    is_ranking_only_position,
    is_sbb_job,
    matches_any_keyword,
)
from kamudan.models import Job, JobPosition, MatchingStatus, MatchResult, Profile
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.position_action_repository import (
    PositionActionRepository,
    position_action_key,
)
from kamudan.repositories.user_extras_repository import UserExtrasRepository
from kamudan.services.location_resolver import get_location_resolver

HONEST_DISCLAIMER = (
    "Profilinizdeki bilgilere göre değerlendirilmiştir — kontrol edilmeyen özel şartlar için "
    "resmî ilan metnini mutlaka inceleyin."
)

VALID_WEB_TABS = frozenset(
    {
        "matched",
        "uncertain",
        "near_miss",
        "all",
        "last_3_days",
        "no_kpss",
        "saved",
        "applied",
        "hidden",
        "unmatched",
    }
)


def _web_links_for_job(job: Job) -> dict[str, Any]:
    """Return consistent İlan · Başvuru links for Web UI."""
    ilan_url, basvuru_url, edevlet_url, iln_no = extract_job_links_and_meta(job)
    sbb = is_sbb_job(job)
    if sbb and job.id is not None:
        primary_url = f"/view/{job.id}"
        pdf_download_url = f"/pdf/{job.id}.pdf"
    else:
        primary_url = ilan_url
        pdf_download_url = None
    apply_url = edevlet_url or basvuru_url
    return {
        "ilan_url": primary_url,
        "ilan_label": "İlan",
        "apply_url": apply_url,
        "apply_label": "Başvuru" if apply_url else None,
        "pdf_download_url": pdf_download_url,
        "ilan_no": iln_no,
        "is_sbb": sbb,
        "source": "sbb_kamuilan" if sbb else "kariyer_kapisi",
        "source_label": "SBB Kamu İlan" if sbb else "Kariyer Kapısı",
    }


def _extract_raw_and_grouped_conditions(pos: JobPosition) -> tuple[list[str], dict[str, list[str]], list[str]]:
    """Return (raw_lines, grouped_uncontrolled, critical_warnings) for a position."""
    raw_lines: list[str] = []
    gc: dict[str, Any] = {}
    if pos.general_conditions:
        try:
            parsed = json.loads(pos.general_conditions)
            if isinstance(parsed, dict):
                gc = parsed
        except (json.JSONDecodeError, TypeError):
            gc = {}

    if gc.get("raw_cleaned_text"):
        raw_lines = [ln.strip() for ln in str(gc["raw_cleaned_text"]).split("\n") if ln.strip()]
    elif pos.source_evidences:
        for ev in pos.source_evidences:
            quote = getattr(ev, "snippet", None) or getattr(ev, "raw_quote", None)
            if quote:
                raw_lines.append(str(quote).strip())

    raw_uncontrolled = pos.uncontrolled_conditions or gc.get("uncontrolled_conditions") or []
    grouped: dict[str, list[str]] = {}
    for c in raw_uncontrolled:
        txt = c if isinstance(c, str) else getattr(c, "raw_text", str(c))
        if not txt or not str(txt).strip():
            continue
        cat, clean_txt = categorize_uncontrolled_item(str(txt))
        if clean_txt:
            grouped.setdefault(cat, []).append(clean_txt)

    crit_warnings = [cat for cat in CRITICAL_CATEGORIES if cat in grouped]
    return raw_lines, grouped, crit_warnings


def _status_code(res: MatchResult | None) -> str:
    if res is None:
        return "neutral"
    if res.status == MatchingStatus.ESLESIYOR:
        return "matched"
    if res.status in (MatchingStatus.BELIRSIZ, MatchingStatus.INCELEME_GEREKLI):
        return "uncertain"
    return "unmatched"


def _status_label(code: str) -> str:
    return {
        "matched": "Eşleşen",
        "uncertain": "Doğrulanamayan",
        "unmatched": "Uyumsuz",
        "neutral": "Değerlendirilmedi",
    }.get(code, "Değerlendirilmedi")


def _deadline_hours_left(application_end: str | None, now: datetime.datetime | None = None) -> float | None:
    from kamudan.time_utils import hours_until_deadline

    return hours_until_deadline(application_end, now=now)


def serialize_position_item(
    job: Job,
    pos: JobPosition,
    res: MatchResult | None = None,
    *,
    actions: set[str] | None = None,
    note: str | None = None,
    include_full_conditions: bool = False,
    now: datetime.datetime | None = None,
) -> dict[str, Any]:
    """Serialize a (job, position, optional match_result) tuple for JSON API and templates."""
    links = _web_links_for_job(job)
    status = _status_code(res)
    act_key = position_action_key(job, pos)
    acts = set(actions or ())

    kpss_types: list[str] = []
    if pos.general_conditions:
        try:
            gc = json.loads(pos.general_conditions)
            if isinstance(gc, dict) and gc.get("kpss_types"):
                kpss_types = [str(x).upper() for x in gc["kpss_types"] if x]
        except (json.JSONDecodeError, TypeError):
            pass
    if not kpss_types and pos.kpss_type:
        kpss_types = [str(pos.kpss_type).upper()]

    hours_left = _deadline_hours_left(job.application_end, now=now)
    job_active = _is_job_strictly_active(job, now=now)
    is_urgent = job_active and hours_left is not None and 0.0 <= hours_left <= 48.0
    upcoming = get_upcoming_start_info(job.application_start, now=now) if job_active else None
    if not job_active:
        links["ilan_url"] = None
        links["apply_url"] = None
        links["edevlet_url"] = None
        links["basvuru_url"] = None

    crit_list = _compact_critical_warnings(pos)
    city_full = (pos.city or "").strip() or "Belirtilmemiş"
    city_compact = _compact_city(pos.city) or city_full
    city_folded = _fold_turkish(city_full)
    is_nationwide = any(k in city_folded for k in ("turkiye geneli", "81 il", "tum iller"))
    city_list = (
        []
        if (is_nationwide or city_full.lower() == "belirtilmemiş")
        else [p.strip() for p in city_full.split(",") if p.strip()]
    )
    city_has_more = (not is_nationwide) and len(city_list) > 2

    item: dict[str, Any] = {
        "job_id": job.id,
        "position_id": pos.id,
        "action_key": act_key,
        "title": clean_display_title(pos.advertisement_title or pos.title or job.title),
        "job_title": clean_display_title(job.title),
        "institution": _pretty_institution(job.institution),
        "institution_raw": job.institution,
        "city": city_full,
        "city_compact": city_compact,
        "city_list": city_list,
        "city_has_more": city_has_more,
        "quota": pos.quota,
        "education_level": pos.education_level,
        "education_label": EDUCATION_LEVELS.get(pos.education_level or "", pos.education_level or "Belirtilmemiş"),
        "qualification_codes": list(pos.qualification_codes or []),
        "kpss_required": not _is_position_nokpss(pos),
        "kpss_year": pos.kpss_year,
        "kpss_type": pos.kpss_type,
        "kpss_types": kpss_types,
        "kpss_min_score": pos.kpss_min_score,
        "kpss_is_ranking_only": is_ranking_only_position(pos),
        "application_start": job.application_start,
        "application_end": job.application_end,
        "start_formatted": format_turkish_date(job.application_start) if job.application_start else "",
        "is_upcoming": upcoming is not None,
        "start_badge_text": upcoming["badge_text"] if upcoming else "",
        "start_detail_text": upcoming["detail_text"] if upcoming else "",
        "deadline_formatted": format_turkish_date(job.application_end),
        "deadline_short": _format_short_deadline(job.application_end, now=now),
        "is_active": job_active,
        "is_expired": not job_active,
        "is_urgent": is_urgent,
        "is_recent": _is_job_recent(job, now=now),
        "status": status,
        "status_label": _status_label(status),
        "matched_fields_text": _format_matched_fields(res, pos) if res else "",
        "issues_text": _format_unverified_conflicted_fields(res) if res else "",
        "compact_reason": _compact_reason(res) if res else "",
        "explanation": res.explanation if res else "",
        "near_miss_reasons": list(getattr(res, "near_miss_reasons", None) or []) if res else [],
        "critical_warnings": crit_list,
        "critical_warnings_text": " · ".join(crit_list),
        "actions": sorted(acts),
        "is_saved": "saved" in acts,
        "is_applied": "applied" in acts,
        "is_hidden": "hidden" in acts,
        "note": note or "",
        **links,
    }

    if include_full_conditions:
        raw_lines, grouped, crit_list = _extract_raw_and_grouped_conditions(pos)
        item["raw_condition_lines"] = raw_lines
        item["grouped_uncontrolled"] = grouped
        item["critical_warnings"] = crit_list
        item["is_external_reference"] = bool(pos.is_external_reference)
        item["is_education_unresolved"] = bool(pos.is_education_unresolved)
        item["disclaimer"] = HONEST_DISCLAIMER

    return item


def _matches_city_filter(pos: JobPosition, job: Job, city_filter: str) -> bool:
    if not city_filter or not city_filter.strip():
        return True
    target = _fold_turkish(city_filter)
    city_txt = _fold_turkish(pos.city or "")
    if target in city_txt:
        return True
    # Nationwide positions match any city filter
    if any(k in city_txt for k in ("türkiye geneli", "turkiye geneli", "81 il", "tüm iller", "tum iller")):
        return True
    provs = get_location_resolver().extract_provinces_from_city_text(pos.city)
    if any(_fold_turkish(p) == target for p in provs):
        return True
    return False


def _matches_source_filter(job: Job, source_filter: str) -> bool:
    if not source_filter or not source_filter.strip():
        return True
    sf = source_filter.strip().lower()
    src = "sbb_kamuilan" if is_sbb_job(job) else "kariyer_kapisi"
    return sf == src


def _is_historical_archive(job: Job) -> bool:
    """Return True strictly for SBB historical archive imports (`is_archive=True`)."""
    if job.raw_data:
        try:
            rm = json.loads(job.raw_data)
            if isinstance(rm, dict) and rm.get("is_archive") is True:
                return True
        except (json.JSONDecodeError, TypeError):
            pass
    return False


def _is_job_strictly_active(job: Job, now: datetime.datetime | None = None) -> bool:
    """Strictly exclude archived/inactive or expired jobs from active web listings."""
    if job.raw_data:
        try:
            rm = json.loads(job.raw_data)
            if isinstance(rm, dict) and (rm.get("is_active") is False or rm.get("is_archive") is True):
                return False
        except (json.JSONDecodeError, TypeError):
            pass
    if is_job_expired(job.application_end, now=now):
        return False
    return True


def _load_calendar_user_state(
    db_path: Path | str,
    *,
    user_id: int | None,
    guest_actions: dict[str, set[str]] | None,
    guest_keyword_filters: dict[str, list[str]] | None,
) -> tuple[set[str], set[str], set[str], dict[str, str], list[str]]:
    saved_keys: set[str] = set()
    hidden_keys: set[str] = set()
    applied_keys: set[str] = set()
    notes_map: dict[str, str] = {}
    exclude_kws: list[str] = []

    if user_id is not None:
        acts = PositionActionRepository(db_path).get_user_actions(user_id)
        saved_keys = set(acts["saved"])
        hidden_keys = set(acts["hidden"])
        applied_keys = set(acts["applied"])
        extras = UserExtrasRepository(db_path)
        notes_map = extras.get_all_notes(user_id)
        exclude_kws = extras.get_keyword_filters(user_id)["exclude"]
    else:
        if guest_actions:
            saved_keys = set(guest_actions.get("saved") or ())
            hidden_keys = set(guest_actions.get("hidden") or ())
            applied_keys = set(guest_actions.get("applied") or ())
        if guest_keyword_filters:
            exclude_kws = list(guest_keyword_filters.get("exclude") or [])

    return saved_keys, applied_keys, hidden_keys, notes_map, exclude_kws


def list_calendar_items(
    db_path: Path | str,
    *,
    profile: Profile | None = None,
    user_id: int | None = None,
    guest_actions: dict[str, set[str]] | None = None,
    guest_keyword_filters: dict[str, list[str]] | None = None,
    now: datetime.datetime | None = None,
) -> dict[str, list[dict[str, Any]]]:
    """
    Build tracked & matched calendar datasets for /takvim.

    Includes both active jobs and non-archive expired jobs (flagged with `is_expired=True`,
    without apply links) so expired entries remain visible in dimmed state on the calendar.
    Historical SBB archive imports (`is_archive=True`) are excluded unless explicitly saved/applied.
    """
    svc = IlanlarService(str(db_path))
    saved_keys, applied_keys, hidden_keys, notes_map, exclude_kws = _load_calendar_user_state(
        db_path,
        user_id=user_id,
        guest_actions=guest_actions,
        guest_keyword_filters=guest_keyword_filters,
    )
    tracked_keys = saved_keys | applied_keys
    general_codes = {"2001", "3001", "4001"}

    all_jobs = svc.job_repo.list_all_jobs(include_quarantined=False)
    tracked_items: list[dict[str, Any]] = []
    matched_items: list[dict[str, Any]] = []

    for job in all_jobs:
        is_arch = _is_historical_archive(job)
        job_active = _is_job_strictly_active(job, now=now)

        for pos in job.positions:
            ak = position_action_key(job, pos)
            if ak in hidden_keys:
                continue

            is_tracked = ak in tracked_keys
            if is_arch and not is_tracked:
                continue

            res = svc.matching_engine.match(profile, pos) if profile is not None else None
            acts: set[str] = set()
            if ak in saved_keys:
                acts.add("saved")
            if ak in applied_keys:
                acts.add("applied")

            if is_tracked:
                tracked_items.append(
                    serialize_position_item(
                        job, pos, res, actions=acts, note=notes_map.get(ak, ""), now=now
                    )
                )

            if (
                profile is not None
                and not is_arch
                and res is not None
                and res.status == MatchingStatus.ESLESIYOR
            ):
                if not profile.allow_general and any(c in general_codes for c in pos.qualification_codes):
                    continue
                if matches_any_keyword(job, pos, exclude_kws):
                    continue
                matched_items.append(
                    serialize_position_item(
                        job, pos, res, actions=acts, note=notes_map.get(ak, ""), now=now
                    )
                )

    def _cal_sort_key(it: dict[str, Any]) -> tuple[int, str]:
        end_s = str(it.get("application_end") or "9999-99-99")
        # Active nearest deadline first; expired items grouped below
        return (1 if it.get("is_expired") else 0, end_s)

    tracked_items.sort(key=_cal_sort_key)
    matched_items.sort(key=_cal_sort_key)
    return {"tracked": tracked_items, "matched": matched_items}


def list_active_jobs_evaluated(
    db_path: Path | str,
    *,
    profile: Profile | None = None,
    user_id: int | None = None,
    tab: str | None = None,
    q: str = "",
    city: str = "",
    source: str = "",
    page: int = 1,
    page_size: int = 20,
    guest_actions: dict[str, set[str]] | None = None,
    guest_keyword_filters: dict[str, list[str]] | None = None,
    now: datetime.datetime | None = None,
) -> dict[str, Any]:
    """Evaluate & filter active jobs using IlanlarService (or unprofiled active list) with ZERO archive leakage."""
    svc = IlanlarService(str(db_path))

    saved_keys: set[str] = set()
    hidden_keys: set[str] = set()
    applied_keys: set[str] = set()
    exclude_kws: list[str] = []
    prefer_kws: list[str] = []
    notes_map: dict[str, str] = {}

    if user_id is not None:
        try:
            act_map = PositionActionRepository(db_path).get_user_actions(user_id)
            saved_keys = act_map["saved"]
            hidden_keys = act_map["hidden"]
            applied_keys = act_map["applied"]
        except Exception:
            pass
        try:
            extras = UserExtrasRepository(db_path)
            kw = extras.get_keyword_filters(user_id)
            exclude_kws = kw.get("exclude", [])
            prefer_kws = kw.get("prefer", [])
            notes_map = extras.get_all_notes(user_id)
        except Exception:
            pass
    else:
        if guest_actions:
            saved_keys = set(guest_actions.get("saved") or ())
            hidden_keys = set(guest_actions.get("hidden") or ())
            applied_keys = set(guest_actions.get("applied") or ())
        if guest_keyword_filters:
            exclude_kws = list(guest_keyword_filters.get("exclude") or [])
            prefer_kws = list(guest_keyword_filters.get("prefer") or [])

    def _actions_for(job: Job, pos: JobPosition) -> set[str]:
        k = position_action_key(job, pos)
        out: set[str] = set()
        if k in saved_keys:
            out.add("saved")
        if k in applied_keys:
            out.add("applied")
        if k in hidden_keys:
            out.add("hidden")
        return out

    # No profile: browse all active positions cleanly
    if profile is None:
        all_jobs = svc.job_repo.list_all_jobs(include_quarantined=False)
        all_jobs.sort(key=get_job_sort_key)
        active_triples: list[tuple[Job, JobPosition, MatchResult | None]] = []
        for j in all_jobs:
            if not _is_job_strictly_active(j, now=now):
                continue
            for p in j.positions:
                active_triples.append((j, p, None))

        effective_tab = tab if tab in VALID_WEB_TABS else "all"
        if effective_tab in ("matched", "uncertain", "near_miss", "unmatched"):
            effective_tab = "all"

        counts = {
            "matched": 0,
            "uncertain": 0,
            "near_miss": 0,
            "all": len(active_triples),
            "last_3_days": sum(1 for j, _p, _r in active_triples if _is_job_recent(j, now=now)),
            "no_kpss": sum(1 for _j, p, _r in active_triples if _is_position_nokpss(p)),
            "saved": sum(1 for j, p, _r in active_triples if position_action_key(j, p) in saved_keys),
            "applied": sum(1 for j, p, _r in active_triples if position_action_key(j, p) in applied_keys),
            "hidden": sum(1 for j, p, _r in active_triples if position_action_key(j, p) in hidden_keys),
            "unmatched": 0,
        }

        filtered: list[tuple[Job, JobPosition, MatchResult | None]] = []
        for j, p, r in active_triples:
            ak = position_action_key(j, p)
            if effective_tab == "last_3_days" and not _is_job_recent(j, now=now):
                continue
            if effective_tab == "no_kpss" and not _is_position_nokpss(p):
                continue
            if effective_tab == "saved" and ak not in saved_keys:
                continue
            if effective_tab == "applied" and ak not in applied_keys:
                continue
            if effective_tab == "hidden" and ak not in hidden_keys:
                continue
            if effective_tab != "hidden" and ak in hidden_keys:
                continue
            if q and not _matches_search_query(j, p, q):
                continue
            if city and not _matches_city_filter(p, j, city):
                continue
            if source and not _matches_source_filter(j, source):
                continue
            filtered.append((j, p, r))

        total = len(filtered)
        total_pages = max(1, math.ceil(total / page_size))
        cur_page = max(1, min(page, total_pages))
        start = (cur_page - 1) * page_size
        page_slice = filtered[start : start + page_size]

        return {
            "has_profile": False,
            "tab": effective_tab,
            "counts": counts,
            "total": total,
            "page": cur_page,
            "page_size": page_size,
            "total_pages": total_pages,
            "items": [
                serialize_position_item(
                    j,
                    p,
                    r,
                    actions=_actions_for(j, p),
                    note=notes_map.get(position_action_key(j, p), ""),
                    now=now,
                )
                for j, p, r in page_slice
            ],
            "disclaimer": HONEST_DISCLAIMER,
        }

    # Profile present -> use exact IlanlarService.evaluate_all_jobs (reuses MatchingEngine!)
    matched, unverified, incompatible, hidden_general_count, expired_count = svc.evaluate_all_jobs(
        profile, now=now
    )

    # Extra defensive filter ensuring zero archive jobs can ever leak
    matched = [(j, p, r) for j, p, r in matched if _is_job_strictly_active(j, now=now)]
    unverified = [(j, p, r) for j, p, r in unverified if _is_job_strictly_active(j, now=now)]
    incompatible = [(j, p, r) for j, p, r in incompatible if _is_job_strictly_active(j, now=now)]

    def _is_visible(j: Job, p: JobPosition) -> bool:
        return position_action_key(j, p) not in hidden_keys and not matches_any_keyword(j, p, exclude_kws)

    vis_matched = [(j, p, r) for j, p, r in matched if _is_visible(j, p)]
    vis_unverified = [(j, p, r) for j, p, r in unverified if _is_visible(j, p)]
    vis_incompatible = [(j, p, r) for j, p, r in incompatible if _is_visible(j, p)]
    near_miss = [
        (j, p, r)
        for j, p, r in vis_incompatible
        if getattr(r, "near_miss_reasons", None)
    ]

    all_evaluated = matched + unverified + incompatible
    all_visible = vis_matched + vis_unverified

    counts = {
        "matched": len(vis_matched),
        "uncertain": len(vis_unverified),
        "near_miss": len(near_miss),
        "all": len(all_visible),
        "last_3_days": sum(1 for j, _p, _r in all_visible if _is_job_recent(j, now=now)),
        "no_kpss": sum(1 for _j, p, _r in all_visible if _is_position_nokpss(p)),
        "saved": sum(1 for j, p, _r in all_evaluated if position_action_key(j, p) in saved_keys),
        "applied": sum(1 for j, p, _r in all_evaluated if position_action_key(j, p) in applied_keys),
        "hidden": sum(1 for j, p, _r in all_evaluated if position_action_key(j, p) in hidden_keys),
        "unmatched": len(vis_incompatible),
    }

    if tab is None or tab not in VALID_WEB_TABS:
        effective_tab = "matched" if vis_matched else ("uncertain" if vis_unverified else "all")
    else:
        effective_tab = tab

    if effective_tab == "matched":
        bucket = vis_matched
    elif effective_tab == "uncertain":
        bucket = vis_unverified
    elif effective_tab == "near_miss":
        bucket = near_miss
    elif effective_tab == "unmatched":
        bucket = vis_incompatible
    elif effective_tab == "last_3_days":
        bucket = [(j, p, r) for j, p, r in all_visible if _is_job_recent(j, now=now)]
    elif effective_tab == "no_kpss":
        bucket = [(j, p, r) for j, p, r in all_visible if _is_position_nokpss(p)]
    elif effective_tab == "saved":
        bucket = [(j, p, r) for j, p, r in all_evaluated if position_action_key(j, p) in saved_keys]
    elif effective_tab == "applied":
        bucket = [(j, p, r) for j, p, r in all_evaluated if position_action_key(j, p) in applied_keys]
    elif effective_tab == "hidden":
        bucket = [(j, p, r) for j, p, r in all_evaluated if position_action_key(j, p) in hidden_keys]
    else:  # 'all'
        bucket = all_visible

    # Boost preferred watchlist items first while keeping deadline order
    if prefer_kws and bucket:
        bucket = sorted(
            bucket,
            key=lambda it: 0 if matches_any_keyword(it[0], it[1], prefer_kws) else 1,
        )

    filtered_bucket = [
        (j, p, r)
        for j, p, r in bucket
        if (not q or _matches_search_query(j, p, q))
        and (not city or _matches_city_filter(p, j, city))
        and (not source or _matches_source_filter(j, source))
    ]

    total = len(filtered_bucket)
    total_pages = max(1, math.ceil(total / page_size))
    cur_page = max(1, min(page, total_pages))
    start = (cur_page - 1) * page_size
    page_slice = filtered_bucket[start : start + page_size]

    return {
        "has_profile": True,
        "tab": effective_tab,
        "counts": counts,
        "hidden_general_count": hidden_general_count,
        "expired_count": expired_count,
        "total": total,
        "page": cur_page,
        "page_size": page_size,
        "total_pages": total_pages,
        "items": [
            serialize_position_item(
                j,
                p,
                r,
                actions=_actions_for(j, p),
                note=notes_map.get(position_action_key(j, p), ""),
                now=now,
            )
            for j, p, r in page_slice
        ],
        "disclaimer": HONEST_DISCLAIMER,
    }


def get_job_detail(
    db_path: Path | str,
    job_id: int,
    *,
    profile: Profile | None = None,
    user_id: int | None = None,
    focus_position: str | None = None,
    now: datetime.datetime | None = None,
) -> dict[str, Any] | None:
    """Fetch a single job and all its positions with match results, conditions, actions, and notes."""
    svc = IlanlarService(str(db_path))
    job: Job | None = None
    for j in svc.job_repo.list_all_jobs(include_quarantined=False):
        if j.id == job_id:
            job = j
            break
    if job is None:
        return None

    actions_map: dict[str, set[str]] = {"saved": set(), "hidden": set(), "applied": set()}
    notes_map: dict[str, str] = {}
    if user_id is not None:
        try:
            actions_map = PositionActionRepository(db_path).get_user_actions(user_id)
            notes_map = UserExtrasRepository(db_path).get_all_notes(user_id)
        except Exception:
            pass

    links = _web_links_for_job(job)
    positions_data: list[dict[str, Any]] = []
    for pos in job.positions:
        res = svc.matching_engine.match(profile, pos) if profile is not None else None
        ak = position_action_key(job, pos)
        acts: set[str] = set()
        if ak in actions_map["saved"]:
            acts.add("saved")
        if ak in actions_map["applied"]:
            acts.add("applied")
        if ak in actions_map["hidden"]:
            acts.add("hidden")
        positions_data.append(
            serialize_position_item(
                job,
                pos,
                res,
                actions=acts,
                note=notes_map.get(ak, ""),
                include_full_conditions=True,
                now=now,
            )
        )

    focus_clean = str(focus_position).strip() if focus_position is not None and str(focus_position).strip() else None
    for pd in positions_data:
        pd["is_focused"] = bool(
            focus_clean
            and (str(pd.get("position_id")) == focus_clean or pd.get("action_key") == focus_clean)
        )

    status_rank = {"matched": 0, "uncertain": 1, "neutral": 2, "unmatched": 3}
    positions_data.sort(
        key=lambda p: (
            0 if p["is_focused"] else 1,
            status_rank.get(p["status"], 2),
        )
    )

    job_active = _is_job_strictly_active(job, now=now)
    upcoming = get_upcoming_start_info(job.application_start, now=now) if job_active else None
    if not job_active:
        links["ilan_url"] = None
        links["apply_url"] = None
        links["edevlet_url"] = None
        links["basvuru_url"] = None

    return {
        "job_id": job.id,
        "source_job_id": job.source_job_id,
        "title": clean_display_title(job.title),
        "institution": _pretty_institution(job.institution),
        "institution_raw": job.institution,
        "application_start": job.application_start,
        "application_end": job.application_end,
        "start_formatted": format_turkish_date(job.application_start) if job.application_start else "",
        "is_upcoming": upcoming is not None,
        "start_badge_text": upcoming["badge_text"] if upcoming else "",
        "start_detail_text": upcoming["detail_text"] if upcoming else "",
        "deadline_formatted": format_turkish_date(job.application_end),
        "deadline_short": _format_short_deadline(job.application_end, now=now),
        "is_active": job_active,
        "is_expired": not job_active,
        "positions_count": len(positions_data),
        "positions": positions_data,
        "disclaimer": HONEST_DISCLAIMER,
        **links,
    }


def resolve_position_action_key(db_path: Path | str, position_identifier: str) -> str | None:
    """Resolve either an integer job_positions.id or a source_position_id to the canonical action key."""
    ident = str(position_identifier or "").strip()
    if not ident:
        return None
    repo = JobRepository(str(db_path))
    all_jobs = repo.list_all_jobs(include_quarantined=False)
    for j in all_jobs:
        for p in j.positions:
            key = position_action_key(j, p)
            if ident == key or (p.id is not None and ident == str(p.id)):
                return key
    # Allow direct source_position_id fallback if caller already has canonical key
    return ident if ":" in ident or len(ident) >= 4 else None

