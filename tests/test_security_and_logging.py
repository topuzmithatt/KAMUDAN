"""Tests for security safeguards, token masking in logging, and repository isolation."""

import logging
from pathlib import Path
import pytest

from kamudan.logging_config import SensitiveDataFilter, setup_logging


def test_token_masking_in_logging_messages():
    """SensitiveDataFilter must redact Telegram Bot tokens from log text."""
    log_filter = SensitiveDataFilter()

    # Synthetic sample bot token
    raw_token = "123456789:ABCdefGHIjklMNOpqrSTUvwxYZ_1234567"
    raw_message = f"Connecting to Telegram with token {raw_token} now."

    record = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname="test.py",
        lineno=1,
        msg=raw_message,
        args=(),
        exc_info=None,
    )
    log_filter.filter(record)

    assert raw_token not in record.msg
    assert "[REDACTED_BOT_TOKEN]" in record.msg


def test_token_masking_in_logging_args():
    """SensitiveDataFilter must redact tokens passed inside format arguments."""
    log_filter = SensitiveDataFilter()
    raw_token = "987654321:XYZabc123-token_payload_4567890123"

    # Tuple args
    record_tuple = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname="test.py",
        lineno=1,
        msg="Bot token is %s",
        args=(raw_token,),
        exc_info=None,
    )
    log_filter.filter(record_tuple)
    assert raw_token not in str(record_tuple.args)
    assert "[REDACTED_BOT_TOKEN]" in str(record_tuple.args)

    # Dict args wrapped in tuple as standard in Python logging
    record_dict = logging.LogRecord(
        name="test",
        level=logging.INFO,
        pathname="test.py",
        lineno=1,
        msg="Configuration: %(token)s",
        args=({"token": raw_token},),
        exc_info=None,
    )
    log_filter.filter(record_dict)
    assert raw_token not in str(record_dict.args)
    assert "[REDACTED_BOT_TOKEN]" in str(record_dict.args)


def test_gitignore_protects_env_and_databases():
    """Verify that .gitignore excludes .env files and SQLite databases."""
    repo_root = Path(__file__).resolve().parent.parent
    gitignore_path = repo_root / ".gitignore"
    assert gitignore_path.exists(), ".gitignore file must exist"

    content = gitignore_path.read_text(encoding="utf-8")
    assert ".env" in content
    assert "*.sqlite3" in content
