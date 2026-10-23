"""Tests for config and logging configuration."""

from __future__ import annotations

import datetime
from pathlib import Path
import pytest

from kamudan.config import (
    MIN_KPSS_YEAR,
    PROJECT_ROOT,
    get_max_kpss_year,
    resolve_db_path,
    validate_kpss_year,
)
from kamudan.logging_config import SensitiveDataFilter


def test_resolve_db_path_relative():
    """Relative paths must be resolved to absolute paths under project root."""
    resolved = resolve_db_path("data/test.sqlite3")
    assert resolved.is_absolute()
    assert resolved == (PROJECT_ROOT / "data/test.sqlite3").resolve()


def test_resolve_db_path_absolute(tmp_path: Path):
    """Absolute paths must remain absolute."""
    target = tmp_path / "custom.sqlite3"
    resolved = resolve_db_path(str(target))
    assert resolved == target.resolve()


def test_resolve_db_path_rejects_directory(tmp_path: Path):
    """Passing an existing directory must raise ValueError."""
    dir_path = tmp_path / "somedir"
    dir_path.mkdir()
    with pytest.raises(ValueError, match="points to a directory"):
        resolve_db_path(str(dir_path))


def test_kpss_year_validation():
    """KPSS year validation must enforce min year from config and max year from runtime."""
    current_year = datetime.date.today().year
    assert get_max_kpss_year() == current_year

    assert validate_kpss_year(MIN_KPSS_YEAR) is True
    assert validate_kpss_year(current_year) is True
    assert validate_kpss_year(MIN_KPSS_YEAR - 1) is False
    assert validate_kpss_year(current_year + 1) is False


def test_sensitive_data_filter_masks_token():
    """Logging filter must mask Telegram tokens."""
    token = "1234567890:ABCdefGHIjklMNOpqrSTUvwxYZ_1234567"
    raw_message = f"Connecting to Telegram with token {token} now."
    masked = SensitiveDataFilter.mask_secrets(raw_message)
    assert token not in masked
    assert "[REDACTED_BOT_TOKEN]" in masked
