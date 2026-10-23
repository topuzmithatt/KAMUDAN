"""Main entry point for KAMUDAN Telegram Bot."""

from __future__ import annotations

import logging
import sys

from kamudan.config import KAMUDAN_DB, TELEGRAM_BOT_TOKEN
from kamudan.database import init_db
from kamudan.logging_config import setup_logging

logger = logging.getLogger("kamudan.bot")


def build_application():
    """Build and configure the Telegram application."""
    if not TELEGRAM_BOT_TOKEN:
        raise ValueError(
            "TELEGRAM_BOT_TOKEN ortam değişkeni ayarlanmamış! "
            ".env dosyasını veya ortam değişkenlerini kontrol edin."
        )

    # Deferred import to ensure environment and logging are configured first
    from telegram.ext import ApplicationBuilder

    app = ApplicationBuilder().token(TELEGRAM_BOT_TOKEN).build()
    # Handlers will be registered here in Stages 2 and 5
    return app


def main() -> None:
    """Run bot application."""
    setup_logging()
    logger.info("KAMUDAN Telegram Bot başlatılıyor...")

    # Ensure SQLite schema is initialized
    init_db()
    logger.info("Veritabanı şeması doğrulandı.")

    if not TELEGRAM_BOT_TOKEN:
        logger.warning(
            "UYARI: TELEGRAM_BOT_TOKEN tanımlanmadı. "
            "Bot canlı polling başlatamıyor ancak veritabanı ve CLI kullanılabilir."
        )
        return

    app = build_application()
    logger.info("Telegram polling başlatılıyor...")
    app.run_polling()


if __name__ == "__main__":
    main()
