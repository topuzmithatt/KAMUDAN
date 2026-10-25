"""Logging configuration with sensitive secret redaction."""

from __future__ import annotations

import logging
import re
import sys

from kamudan.config import LOG_LEVEL, TELEGRAM_BOT_TOKEN

# Regex matching Telegram Bot tokens: e.g. 123456789:ABCdefGHIjklMNOpqrSTUvwxYZ_1234567
TELEGRAM_TOKEN_REGEX = re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,45}\b")


class SensitiveDataFilter(logging.Filter):
    """Logging filter that scrubs sensitive tokens and keys from log records."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.msg, str):
            record.msg = self.mask_secrets(record.msg)
        if record.args:
            if isinstance(record.args, dict):
                record.args = {
                    k: (self.mask_secrets(str(v)) if isinstance(v, str) else v)
                    for k, v in record.args.items()
                }
            elif isinstance(record.args, tuple):
                record.args = tuple(
                    (
                        {k: (self.mask_secrets(str(v)) if isinstance(v, str) else v) for k, v in a.items()}
                        if isinstance(a, dict)
                        else (self.mask_secrets(str(a)) if isinstance(a, str) else a)
                    )
                    for a in record.args
                )
        return True

    @staticmethod
    def mask_secrets(text: str) -> str:
        if not text:
            return text
        # Redact regex matched telegram tokens
        masked = TELEGRAM_TOKEN_REGEX.sub("[REDACTED_BOT_TOKEN]", text)
        # Redact configured token if present
        if TELEGRAM_BOT_TOKEN and len(TELEGRAM_BOT_TOKEN) > 6:
            masked = masked.replace(TELEGRAM_BOT_TOKEN, "[REDACTED_BOT_TOKEN]")
        return masked


def setup_logging(level: str | None = None) -> None:
    """Initialize root logging handler with formatting and secret redaction."""
    effective_level = level or LOG_LEVEL
    log_level_int = getattr(logging, effective_level, logging.INFO)

    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)
    handler.addFilter(SensitiveDataFilter())

    root_logger = logging.getLogger()
    root_logger.setLevel(log_level_int)

    # Avoid duplicate handlers on re-initialization
    root_logger.handlers.clear()
    root_logger.addHandler(handler)

    # Suppress overly chatty third-party loggers if needed
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("telegram").setLevel(logging.INFO)
