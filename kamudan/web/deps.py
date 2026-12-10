"""Database WAL concurrency helpers, signed session cookies, and shared profile builders."""

from __future__ import annotations

from contextlib import contextmanager
import datetime
import hashlib
import hmac
import json
import os
from pathlib import Path
import sqlite3
import time
from typing import Any, Generator

from fastapi import Request

from kamudan.config import EDUCATION_LEVELS, KAMUDAN_DB, TELEGRAM_BOT_TOKEN, resolve_db_path
from kamudan.models import (
    Profile,
    UserCity,
    UserKPSS,
    UserProgram,
    UserQualificationCode,
)
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.services.city_service import CityService

SESSION_COOKIE_NAME = "kamudan_session"
SESSION_MAX_AGE_SECONDS = 10 * 365 * 24 * 3600  # 10 years (persistent until logout)


def get_db_path(request: Request | None = None) -> Path:
    """Resolve the active SQLite database path for the web app (test-overrideable via app.state.db_path)."""
    if request is not None:
        override = getattr(request.app.state, "db_path", None)
        if override:
            return resolve_db_path(str(override))
    env_override = os.getenv("KAMUDAN_WEB_DB") or os.getenv("KAMUDAN_DB")
    if env_override:
        return resolve_db_path(env_override)
    return KAMUDAN_DB


def get_cache_root(request: Request | None = None) -> Path | None:
    """Optional override for SBB PDF cache root (used in tests)."""
    if request is not None:
        override = getattr(request.app.state, "cache_root", None)
        if override:
            return Path(override)
    return None


@contextmanager
def open_web_db(
    db_path: Path | str,
    *,
    read_only: bool = False,
) -> Generator[sqlite3.Connection, None, None]:
    """Open a concurrency-safe SQLite connection for web handlers.

    Always enforces:
      - PRAGMA journal_mode=WAL; (on writable connections)
      - PRAGMA busy_timeout=5000;
      - PRAGMA foreign_keys=ON;
    """
    resolved = resolve_db_path(str(db_path))
    db_url = os.getenv("DATABASE_URL", "").strip()
    if db_url and resolved == KAMUDAN_DB:
        import psycopg
        from kamudan.database import discard_pooled_pg_connection, get_pooled_pg_connection
        from kamudan.db_compat import PgConnectionWrapper

        pg_conn = get_pooled_pg_connection(db_url)
        wrapper = PgConnectionWrapper(pg_conn, pooled=True)
        try:
            yield wrapper
            if not read_only:
                wrapper.commit()
            else:
                wrapper.rollback()
        except (psycopg.OperationalError, psycopg.InterfaceError):
            discard_pooled_pg_connection()
            raise
        except Exception:
            try:
                wrapper.rollback()
            except Exception:
                discard_pooled_pg_connection()
            raise
        finally:
            wrapper.close()
        return

    if read_only:
        if not resolved.exists():
            raise FileNotFoundError(f"Veritabanı dosyası bulunamadı: {resolved}")
        conn = sqlite3.connect(
            f"file:{resolved.as_posix()}?mode=ro",
            uri=True,
            timeout=10.0,
            detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES,
        )
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA busy_timeout=5000;")
        conn.execute("PRAGMA foreign_keys=ON;")
        try:
            yield conn
        finally:
            conn.close()
        return

    conn = sqlite3.connect(
        str(resolved),
        timeout=10.0,
        detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL;")
    conn.execute("PRAGMA busy_timeout=5000;")
    conn.execute("PRAGMA foreign_keys=ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def ensure_wal_pragmas(db_path: Path | str) -> dict[str, Any]:
    """Ensure WAL mode and busy_timeout on a writable DB path and return active PRAGMA values."""
    resolved = resolve_db_path(str(db_path))
    if os.getenv("DATABASE_URL", "").strip() and resolved == KAMUDAN_DB:
        return {"journal_mode": "postgresql", "busy_timeout": 5000, "foreign_keys": 1}
    with open_web_db(db_path, read_only=False) as conn:
        jm = conn.execute("PRAGMA journal_mode;").fetchone()[0]
        bt = conn.execute("PRAGMA busy_timeout;").fetchone()[0]
        fk = conn.execute("PRAGMA foreign_keys;").fetchone()[0]
        return {"journal_mode": str(jm).lower(), "busy_timeout": int(bt), "foreign_keys": int(fk)}


# ---------------- Signed HTTP-only Session Cookie ----------------


def _session_secret() -> bytes:
    raw = (
        os.getenv("WEB_SESSION_SECRET", "").strip()
        or TELEGRAM_BOT_TOKEN
        or "kamudan-dev-session-secret-change-in-production"
    )
    return hashlib.sha256(f"kamudan-web-v1:{raw}".encode("utf-8")).digest()


def sign_session_token(user_id: int, expires_at: int | None = None) -> str:
    """Create a compact HMAC-SHA256 signed session token (`<user_id>.<exp>.<sig>`)."""
    exp = int(expires_at if expires_at is not None else (time.time() + SESSION_MAX_AGE_SECONDS))
    payload = f"{int(user_id)}.{exp}"
    sig = hmac.new(_session_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    return f"{payload}.{sig}"


def verify_session_token(token: str | None) -> int | None:
    """Verify signed session cookie token and return Telegram user_id or None."""
    if not token or not isinstance(token, str):
        return None
    parts = token.strip().split(".")
    if len(parts) != 3:
        return None
    uid_str, exp_str, sig = parts
    if not uid_str.isdigit() or not exp_str.isdigit():
        return None
    exp = int(exp_str)
    if exp < int(time.time()):
        return None
    payload = f"{uid_str}.{exp_str}"
    expected_sig = hmac.new(_session_secret(), payload.encode("utf-8"), hashlib.sha256).hexdigest()[:32]
    if not hmac.compare_digest(sig, expected_sig):
        return None
    return int(uid_str)


def get_current_user_id(request: Request) -> int | None:
    """Return authenticated Telegram user_id from HTTP-only session cookie, or None for guests."""
    token = request.cookies.get(SESSION_COOKIE_NAME)
    return verify_session_token(token)


# ---------------- Profile Payload -> Domain Profile ----------------


def _normalize_education_level(raw: str | None) -> str:
    val = (raw or "lisans").strip().lower()
    if val == "yukseklisans":
        val = "yuksek_lisans"
    if val not in EDUCATION_LEVELS:
        return "lisans"
    return val


def build_profile_from_payload(
    payload: dict[str, Any],
    *,
    user_id: int = 0,
    db_path: Path | str | None = None,
) -> Profile:
    """Convert a JSON profile payload (guest localStorage or PUT /api/profile) into a domain Profile.

    Uses official QualificationRepository lookups (NEVER fabricates OSYM codes).
    """
    ed_level = _normalize_education_level(payload.get("education_level"))
    hs_type = payload.get("high_school_type")
    if ed_level == "ortaogretim":
        hs_type = hs_type if hs_type in ("duz", "meslek") else "duz"
    else:
        hs_type = None

    allow_general = bool(payload.get("allow_general", True))

    q_repo = QualificationRepository(db_path, read_only=True)

    # Programs & explicit qualification codes
    raw_programs = payload.get("programs") or []
    raw_codes = payload.get("qualification_codes") or []

    programs: list[UserProgram] = []
    codes: list[UserQualificationCode] = []
    seen_codes: set[str] = set()

    def _add_code(code_str: str, source_type: str) -> None:
        c = str(code_str).strip()
        if not c or not c.isdigit() or c in seen_codes:
            return
        # Only accept codes that actually exist in official OSYM table when DB is populated
        if q_repo.count() > 0 and not q_repo.find_by_code(c):
            return
        seen_codes.add(c)
        codes.append(UserQualificationCode(user_id=user_id, code=c, source_type=source_type))

    # First honor explicitly selected official OSYM codes from search UI
    for rc in raw_codes:
        if isinstance(rc, dict):
            _add_code(str(rc.get("code") or ""), str(rc.get("source_type") or "program"))
        elif isinstance(rc, str):
            _add_code(rc, "program")

    # Resolve program names
    for rp in raw_programs:
        if isinstance(rp, dict):
            pname = str(rp.get("program_name") or "").strip()
            pstatus = str(rp.get("status") or "confirmed").strip()
        else:
            pname = str(rp or "").strip()
            pstatus = "confirmed"
        if not pname:
            continue

        if ed_level == "ortaogretim":
            if hs_type == "meslek":
                matches = q_repo.search_vocational_field(pname)
                for m in matches:
                    _add_code(m.code, "high_school")
                programs.append(
                    UserProgram(
                        user_id=user_id,
                        program_name=pname,
                        status="confirmed" if matches else "unresolved",
                    )
                )
            else:
                programs.append(UserProgram(user_id=user_id, program_name=pname, status="confirmed"))
        else:
            search_level = "lisans" if ed_level in ("yuksek_lisans", "doktora") else ed_level
            matches = q_repo.search_programs(search_level, pname)
            if matches:
                matched_name, code, _ = matches[0]
                programs.append(UserProgram(user_id=user_id, program_name=matched_name, status="confirmed"))
                _add_code(code, "program")
            else:
                programs.append(
                    UserProgram(
                        user_id=user_id,
                        program_name=pname,
                        status=pstatus if pstatus in ("confirmed", "custom", "unresolved") else "unresolved",
                    )
                )

    # General level code (2001 / 3001 / 4001) — official OSYM general graduation codes
    gen_code = (
        "2001"
        if ed_level == "ortaogretim"
        else ("3001" if ed_level == "onlisans" else "4001")
    )
    if gen_code not in seen_codes:
        seen_codes.add(gen_code)
        codes.append(UserQualificationCode(user_id=user_id, code=gen_code, source_type="general_2001_3001_4001"))

    # Cities
    raw_cities = payload.get("cities")
    is_all_cities = bool(payload.get("all_cities", False))
    cities: list[UserCity] = []
    if is_all_cities or not raw_cities:
        cities = [UserCity(user_id=user_id, city_name="TÜMÜ", is_all=True)]
    else:
        city_svc = CityService()
        names = [
            (c.get("city_name") if isinstance(c, dict) else str(c)).strip()
            for c in raw_cities
            if (c.get("city_name") if isinstance(c, dict) else str(c)).strip()
        ]
        valid, _invalid, parsed_all = city_svc.parse_and_validate(", ".join(names))
        if parsed_all or not valid:
            cities = [UserCity(user_id=user_id, city_name="TÜMÜ", is_all=True)]
        else:
            cities = [UserCity(user_id=user_id, city_name=cname, is_all=False) for cname in valid]

    # KPSS records
    kpss_records: list[UserKPSS] = []
    for rk in payload.get("kpss_records") or []:
        if not isinstance(rk, dict):
            continue
        yr_raw = rk.get("kpss_year")
        if yr_raw is None or str(yr_raw).strip() == "":
            continue
        try:
            yr = int(yr_raw)
        except (TypeError, ValueError):
            continue
        k_type_raw = rk.get("kpss_type")
        k_type = str(k_type_raw).strip().upper() if k_type_raw and str(k_type_raw).strip() else None
        score_raw = rk.get("kpss_score")
        score: float | None = None
        if score_raw is not None and str(score_raw).strip() != "":
            try:
                score = float(str(score_raw).replace(",", "."))
            except ValueError:
                score = None
        kpss_records.append(
            UserKPSS(
                user_id=user_id,
                kpss_year=yr,
                kpss_type=k_type,
                kpss_score=score,
            )
        )

    # Optional extra fields
    def _opt_int(key: str) -> int | None:
        v = payload.get(key)
        if v is None or str(v).strip() == "":
            return None
        try:
            return int(v)
        except (TypeError, ValueError):
            return None

    def _opt_float(key: str) -> float | None:
        v = payload.get(key)
        if v is None or str(v).strip() == "":
            return None
        try:
            return float(str(v).replace(",", "."))
        except (TypeError, ValueError):
            return None

    def _opt_bool(key: str) -> bool | None:
        v = payload.get(key)
        if v is None or v == "":
            return None
        if isinstance(v, bool):
            return v
        s = str(v).strip().lower()
        if s in ("true", "1", "evet", "yes"):
            return True
        if s in ("false", "0", "hayir", "hayır", "no"):
            return False
        return None

    def _opt_str(key: str, allowed: set[str]) -> str | None:
        v = payload.get(key)
        if v is None or not str(v).strip():
            return None
        s = str(v).strip().lower()
        return s if s in allowed else None

    raw_dl = payload.get("driver_licenses")
    if raw_dl is None:
        driver_licenses: list[str] | None = None
    else:
        driver_licenses = sorted({str(x).strip().upper() for x in raw_dl if str(x).strip()})

    raw_certs = payload.get("certificates")
    if raw_certs is None:
        certificates: list[str] | None = None
    else:
        certificates = sorted({str(x).strip() for x in raw_certs if str(x).strip()})

    return Profile(
        user_id=user_id,
        education_level=ed_level,
        high_school_type=hs_type,
        allow_general=allow_general,
        programs=programs,
        cities=cities,
        qualification_codes=codes,
        kpss_records=kpss_records,
        birth_year=_opt_int("birth_year"),
        has_yds=_opt_bool("has_yds"),
        yds_score=_opt_float("yds_score"),
        driver_licenses=driver_licenses,
        gender=_opt_str("gender", {"erkek", "kadin"}),
        experience_years=_opt_int("experience_years"),
        accepts_shift=_opt_bool("accepts_shift"),
        accepts_travel=_opt_bool("accepts_travel"),
        military_status=_opt_str("military_status", {"yapildi_muaf", "tecilli", "yapilmadi"}),
        is_formal_student=_opt_bool("is_formal_student"),
        height_cm=_opt_int("height_cm"),
        weight_kg=_opt_int("weight_kg"),
        certificates=certificates,
        is_disabled=bool(payload.get("is_disabled", False)),
        is_ex_convict=bool(payload.get("is_ex_convict", False)),
    )


def serialize_profile(
    profile: Profile | None,
    keyword_filters: dict[str, list[str]] | None = None,
) -> dict[str, Any] | None:
    """Serialize domain Profile to a clean JSON dictionary for API and templates."""
    if profile is None:
        return None
    kw = keyword_filters or {"exclude": [], "prefer": []}
    return {
        "user_id": profile.user_id,
        "education_level": profile.education_level,
        "education_label": EDUCATION_LEVELS.get(profile.education_level, profile.education_level),
        "high_school_type": profile.high_school_type,
        "allow_general": profile.allow_general,
        "programs": [
            {"program_name": p.program_name, "status": p.status}
            for p in profile.programs
        ],
        "qualification_codes": [
            {"code": c.code, "source_type": c.source_type}
            for c in profile.qualification_codes
        ],
        "kpss_records": [
            {
                "id": k.id,
                "kpss_year": k.kpss_year,
                "kpss_type": k.kpss_type,
                "kpss_score": k.kpss_score,
            }
            for k in profile.kpss_records
        ],
        "all_cities": profile.has_all_cities,
        "cities": [] if profile.has_all_cities else [c.city_name for c in profile.cities],
        "birth_year": profile.birth_year,
        "has_yds": profile.has_yds,
        "yds_score": profile.yds_score,
        "driver_licenses": profile.driver_licenses,
        "gender": profile.gender,
        "experience_years": profile.experience_years,
        "accepts_shift": profile.accepts_shift,
        "accepts_travel": profile.accepts_travel,
        "military_status": profile.military_status,
        "is_formal_student": profile.is_formal_student,
        "height_cm": profile.height_cm,
        "weight_kg": profile.weight_kg,
        "certificates": profile.certificates,
        "is_disabled": bool(getattr(profile, "is_disabled", False)),
        "is_ex_convict": bool(getattr(profile, "is_ex_convict", False)),
        "keyword_filters": {
            "exclude": list(kw.get("exclude") or []),
            "prefer": list(kw.get("prefer") or []),
        },
        "updated_at": profile.updated_at,
    }

