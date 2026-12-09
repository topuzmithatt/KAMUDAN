"""JSON API endpoints for authenticated user profile and notification settings."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request

from kamudan.repositories.user_extras_repository import UserExtrasRepository
from kamudan.repositories.user_repository import UserRepository
from kamudan.services.notification_service import NotificationRepository
from kamudan.web.deps import (
    build_profile_from_payload,
    ensure_wal_pragmas,
    get_current_user_id,
    get_db_path,
    serialize_profile,
)
from kamudan.web.schemas import NotificationSettingsUpdate, ProfilePayload

router = APIRouter(prefix="/api", tags=["profile"])


@router.get("/profile")
def api_get_profile(request: Request) -> dict[str, Any]:
    """Return the authenticated user's profile and keyword filters."""
    user_id = get_current_user_id(request)
    if user_id is None:
        return {"authenticated": False, "profile": None}

    db_path = get_db_path(request)
    u_repo = UserRepository(db_path)
    user = u_repo.get_user(user_id)
    profile = u_repo.get_profile(user_id)
    try:
        kw = UserExtrasRepository(db_path).get_keyword_filters(user_id)
    except Exception:
        kw = {"exclude": [], "prefer": []}

    return {
        "authenticated": True,
        "user": {
            "telegram_id": user.telegram_id,
            "username": user.username,
            "first_name": user.first_name,
        }
        if user
        else {"telegram_id": user_id, "username": None, "first_name": None},
        "profile": serialize_profile(profile, kw),
    }


@router.put("/profile")
def api_put_profile(request: Request, body: ProfilePayload) -> dict[str, Any]:
    """Save or update the authenticated user's profile and watchlist/blacklist in SQLite."""
    user_id = get_current_user_id(request)
    if user_id is None:
        raise HTTPException(
            status_code=401,
            detail="Profili sunucuya kaydetmek için Telegram hesabınızı bağlayın.",
        )

    db_path = get_db_path(request)
    ensure_wal_pragmas(db_path)

    payload_dict = body.model_dump()
    profile = build_profile_from_payload(payload_dict, user_id=user_id, db_path=db_path)
    u_repo = UserRepository(db_path)
    u_repo.save_profile(profile)

    if body.keyword_filters is not None:
        extras = UserExtrasRepository(db_path)
        extras.clear_keyword_filters(user_id)
        for kw in body.keyword_filters.exclude:
            if kw.strip():
                extras.add_keyword_filter(user_id, "exclude", kw.strip())
        for kw in body.keyword_filters.prefer:
            if kw.strip():
                extras.add_keyword_filter(user_id, "prefer", kw.strip())

    saved = u_repo.get_profile(user_id)
    kw_out = UserExtrasRepository(db_path).get_keyword_filters(user_id)
    return {
        "authenticated": True,
        "saved": True,
        "profile": serialize_profile(saved, kw_out),
    }


@router.get("/notifications/settings")
def api_get_notification_settings(request: Request) -> dict[str, Any]:
    """Return the authenticated user's Telegram notification preferences."""
    user_id = get_current_user_id(request)
    if user_id is None:
        raise HTTPException(
            status_code=401,
            detail="Bildirim ayarlarını görmek için Telegram hesabınızı bağlayın.",
        )

    db_path = get_db_path(request)
    repo = NotificationRepository(str(db_path))
    s = repo.get_settings(user_id)
    return {
        "user_id": s.user_id,
        "enabled": s.enabled,
        "include_uncertain": s.include_uncertain,
        "remind_deadline": s.remind_deadline,
        "digest_mode": s.digest_mode,
        "last_digest_at": s.last_digest_at,
        "updated_at": s.updated_at,
    }


@router.put("/notifications/settings")
def api_put_notification_settings(
    request: Request,
    body: NotificationSettingsUpdate,
) -> dict[str, Any]:
    """Update the authenticated user's Telegram notification preferences."""
    user_id = get_current_user_id(request)
    if user_id is None:
        raise HTTPException(
            status_code=401,
            detail="Bildirim ayarlarını güncellemek için Telegram hesabınızı bağlayın.",
        )

    db_path = get_db_path(request)
    ensure_wal_pragmas(db_path)
    # Ensure user row exists for FK integrity
    UserRepository(db_path).get_or_create_user(telegram_id=user_id)

    repo = NotificationRepository(str(db_path))
    s = repo.set_settings(
        user_id=user_id,
        enabled=body.enabled,
        include_uncertain=body.include_uncertain,
        remind_deadline=body.remind_deadline,
        digest_mode=body.digest_mode,
    )
    return {
        "saved": True,
        "user_id": s.user_id,
        "enabled": s.enabled,
        "include_uncertain": s.include_uncertain,
        "remind_deadline": s.remind_deadline,
        "digest_mode": s.digest_mode,
        "last_digest_at": s.last_digest_at,
        "updated_at": s.updated_at,
    }
