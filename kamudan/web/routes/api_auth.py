"""Web <-> Telegram 6-digit one-time code authentication and session cookie routes."""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request, Response

from kamudan.repositories.user_extras_repository import UserExtrasRepository
from kamudan.repositories.user_repository import UserRepository
from kamudan.repositories.web_link_repository import WebLinkRepository
from kamudan.web.deps import (
    SESSION_COOKIE_NAME,
    SESSION_MAX_AGE_SECONDS,
    build_profile_from_payload,
    ensure_wal_pragmas,
    get_current_user_id,
    get_db_path,
    serialize_profile,
    sign_session_token,
)
from kamudan.web.schemas import TelegramVerifyRequest

router = APIRouter(prefix="/api/auth", tags=["auth"])


@router.get("/me")
def api_auth_me(request: Request) -> dict[str, Any]:
    """Return current session authentication status."""
    user_id = get_current_user_id(request)
    if user_id is None:
        return {"authenticated": False, "user": None}
    db_path = get_db_path(request)
    user = UserRepository(db_path).get_user(user_id)
    return {
        "authenticated": True,
        "user": {
            "telegram_id": user.telegram_id if user else user_id,
            "username": user.username if user else None,
            "first_name": user.first_name if user else None,
        },
    }


@router.post("/telegram/request-code")
def api_request_telegram_code(request: Request) -> dict[str, Any]:
    """Generate a 6-digit pending code (10 min TTL) for `/web <code>` approval in Telegram."""
    db_path = get_db_path(request)
    repo = WebLinkRepository(db_path)
    created = repo.create_pending_web_code()
    return {
        "code": created["code"],
        "expires_at": created["expires_at"],
        "ttl_seconds": created["ttl_seconds"],
        "instruction": f"Telegram botuna `/web {created['code']}` komutunu gönderdikten sonra bu kodu doğrulayın.",
    }


@router.post("/telegram/verify")
def api_verify_telegram_code(
    request: Request,
    response: Response,
    body: TelegramVerifyRequest,
) -> dict[str, Any]:
    """Verify a 6-digit one-time code, set an HTTP-only signed cookie, and optionally import guest profile."""
    db_path = get_db_path(request)
    ensure_wal_pragmas(db_path)
    repo = WebLinkRepository(db_path)
    telegram_id = repo.consume_code(body.code)
    if telegram_id is None:
        raise HTTPException(
            status_code=400,
            detail="Kod geçersiz, süresi dolmuş veya Telegram botunda henüz onaylanmamış.",
        )

    u_repo = UserRepository(db_path)
    user, _created = u_repo.get_or_create_user(telegram_id=telegram_id)

    imported_guest = False
    if body.import_guest_profile and body.guest_profile is not None:
        payload_dict = body.guest_profile.model_dump()
        prof = build_profile_from_payload(payload_dict, user_id=telegram_id, db_path=db_path)
        u_repo.save_profile(prof)
        if body.guest_profile.keyword_filters is not None:
            extras = UserExtrasRepository(db_path)
            extras.clear_keyword_filters(telegram_id)
            for kw in body.guest_profile.keyword_filters.exclude:
                if kw.strip():
                    extras.add_keyword_filter(telegram_id, "exclude", kw.strip())
            for kw in body.guest_profile.keyword_filters.prefer:
                if kw.strip():
                    extras.add_keyword_filter(telegram_id, "prefer", kw.strip())
        imported_guest = True

    token = sign_session_token(telegram_id)
    is_https = request.url.scheme == "https"
    response.set_cookie(
        key=SESSION_COOKIE_NAME,
        value=token,
        max_age=SESSION_MAX_AGE_SECONDS,
        httponly=True,
        samesite="lax",
        secure=is_https,
        path="/",
    )

    profile = u_repo.get_profile(telegram_id)
    try:
        kw_out = UserExtrasRepository(db_path).get_keyword_filters(telegram_id)
    except Exception:
        kw_out = {"exclude": [], "prefer": []}

    return {
        "authenticated": True,
        "imported_guest_profile": imported_guest,
        "user": {
            "telegram_id": user.telegram_id,
            "username": user.username,
            "first_name": user.first_name,
        },
        "profile": serialize_profile(profile, kw_out),
    }


@router.post("/logout")
def api_logout(response: Response) -> dict[str, Any]:
    """Clear the HTTP-only session cookie."""
    response.delete_cookie(key=SESSION_COOKIE_NAME, path="/")
    return {"authenticated": False, "logged_out": True}
