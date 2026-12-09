"""Application configuration and environment variable management."""

from __future__ import annotations

import datetime
import os
from pathlib import Path
import sys
import warnings

from dotenv import load_dotenv

# Load .env file if available
load_dotenv()

# Verify Python version requirement (>= 3.12)
REQUIRED_PYTHON_VERSION = (3, 12)
if sys.version_info < REQUIRED_PYTHON_VERSION:
    warnings.warn(
        f"KAMUDAN requires Python >= 3.12, but running on {sys.version}. "
        "Some features may behave unexpectedly.",
        RuntimeWarning,
        stacklevel=2,
    )

# Base project directory
PROJECT_ROOT: Path = Path(__file__).resolve().parent.parent

# Data directory
DATA_DIR: Path = PROJECT_ROOT / "data"

# Database Configuration
def resolve_db_path(raw_path: str | None = None) -> Path:
    """Resolve and validate the SQLite database path to an absolute path."""
    env_path = raw_path or os.getenv("KAMUDAN_DB") or "data/kamudan.sqlite3"
    candidate = Path(env_path)
    if not candidate.is_absolute():
        candidate = (PROJECT_ROOT / candidate).resolve()
    else:
        candidate = candidate.resolve()

    # Validate parent directory can be created/accessed
    try:
        candidate.parent.mkdir(parents=True, exist_ok=True)
    except (OSError, PermissionError) as exc:
        raise ValueError(
            f"Invalid database directory in path '{candidate}': {type(exc).__name__}"
        ) from exc

    # Ensure it's not pointing directly to a directory
    if candidate.is_dir():
        raise ValueError(
            f"Database path '{candidate}' points to a directory, not a database file."
        )

    return candidate


KAMUDAN_DB: Path = resolve_db_path()
DATABASE_URL: str = os.getenv("DATABASE_URL", "").strip()

# Telegram Configuration
TELEGRAM_BOT_TOKEN: str = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()

# Job Detail URL Template (uses Kariyer Kapısı direct authenticated detail page UyeIlanDetay
# because public /IlanDetay redirects logged-in users to generic /Ilanlar/UyeIlanlar losing ?i={guid})
ILAN_URL_TEMPLATE: str = os.getenv(
    "ILAN_URL_TEMPLATE", "https://kariyerkapisi.gov.tr/Ilanlar/UyeIlanDetay?i={guid}"
).strip()

# Built-in SBB PDF WebView Server (opens SBB PDFs directly in browser/WebView without chat file spam)
PDF_SERVER_ENABLED: bool = os.getenv("PDF_SERVER_ENABLED", "true").lower() in ("true", "1", "yes")
PDF_SERVER_HOST: str = os.getenv("PDF_SERVER_HOST", "127.0.0.1").strip() or "127.0.0.1"
PDF_SERVER_PORT: int = int(os.getenv("PDF_SERVER_PORT", "8765"))
# Public HTTPS base URL for production/phone access (e.g. https://pdf.example.com or Cloudflare Tunnel URL).
# When left empty and PDF_SERVER_ENABLED=true, bot automatically binds http://127.0.0.1:<PDF_SERVER_PORT> locally.
SBB_PDF_BASE_URL: str = os.getenv("SBB_PDF_BASE_URL", "").strip().rstrip("/")

# Production DB backup rotation: keep only the latest N timestamped backups
DB_BACKUP_KEEP_COUNT: int = max(1, int(os.getenv("DB_BACKUP_KEEP_COUNT", "5")))

# Autonomous SBB Kamu İlan scheduled fetcher (disabled by default unless enabled in .env)
AUTO_FETCH_SBB: bool = os.getenv("AUTO_FETCH_SBB", "false").lower() in ("true", "1", "yes")
AUTO_FETCH_SBB_INTERVAL_HOURS: float = max(0.5, float(os.getenv("AUTO_FETCH_SBB_INTERVAL_HOURS", "6")))
AUTO_FETCH_SBB_MAX_ILAN: int = max(1, int(os.getenv("AUTO_FETCH_SBB_MAX_ILAN", "15")))

# KPSS Year Configuration
MIN_KPSS_YEAR: int = int(os.getenv("MIN_KPSS_YEAR", "2000"))


def get_max_kpss_year() -> int:
    """Get dynamic runtime upper bound for KPSS year (current year)."""
    return datetime.date.today().year


def validate_kpss_year(year: int) -> bool:
    """Validate whether the KPSS year is within acceptable bounds."""
    return MIN_KPSS_YEAR <= year <= get_max_kpss_year()


import re

KPSS_TYPE_REGEX = re.compile(r"^P\d+$", re.IGNORECASE)


def validate_kpss_type(type_str: str) -> bool:
    """Validate KPSS score type format (e.g., P3, P93, P94). List is not hardcoded."""
    if not type_str:
        return False
    return bool(KPSS_TYPE_REGEX.match(type_str.strip()))


# Matching Configuration
# KPSS year match rule:
# If True (default): Exact match (user must have taken the exact exam year specified in the job).
# If False: Progressive match (user's exam year may be the specified year or later).
KPSS_YEAR_STRICT_MATCH: bool = os.getenv("KPSS_YEAR_STRICT_MATCH", "true").lower() in ("true", "1", "yes")


# Logging Configuration
LOG_LEVEL: str = os.getenv("LOG_LEVEL", "INFO").upper()

# Automatic Notification Configuration (strictly opt-in via env and per-user /bildirim setting)
AUTO_NOTIFY_ENABLED: bool = os.getenv("AUTO_NOTIFY_ENABLED", "false").lower() in ("true", "1", "yes")
AUTO_NOTIFY_INTERVAL_MINUTES: int = max(1, int(os.getenv("AUTO_NOTIFY_INTERVAL_MINUTES", "360")))
AUTO_FETCH_LIVE: bool = os.getenv("AUTO_FETCH_LIVE", "false").lower() in ("true", "1", "yes")

# Domain constants
QUALIFICATION_SOURCE_VERSION: str = "t1d03072026"
PROVINCES_FILE: Path = DATA_DIR / "provinces.json"

# Education levels allowed
EDUCATION_LEVELS: dict[str, str] = {
    "ortaogretim": "Ortaöğretim",
    "onlisans": "Ön lisans",
    "lisans": "Lisans",
    "yuksek_lisans": "Yüksek lisans",
    "doktora": "Doktora",
}
