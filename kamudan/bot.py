"""Main entry point for KAMUDAN Telegram Bot."""

from __future__ import annotations

import logging
import sys

from telegram import Update
from telegram.error import Conflict
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)

from kamudan.config import KAMUDAN_DB, TELEGRAM_BOT_TOKEN
from kamudan.database import init_db
from kamudan.handlers.durum_handler import get_durum_conversation_handler
from kamudan.handlers.help_handler import cancel_command, help_command
from kamudan.handlers.ilanlar_handler import (
    ilanlar_callback_handler,
    ilanlar_command,
    start_profil_callback_handler,
)
from kamudan.handlers.profile_handler import get_profile_conversation_handler
from kamudan.handlers.start_handler import start_command
from kamudan.logging_config import setup_logging

logger = logging.getLogger("kamudan.bot")

_consecutive_conflicts: int = 0


def get_consecutive_conflicts() -> int:
    """Helper for testing consecutive conflict count."""
    return _consecutive_conflicts


def reset_consecutive_conflicts() -> None:
    """Helper to reset consecutive conflict count."""
    global _consecutive_conflicts
    _consecutive_conflicts = 0


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log the error and inform user politely without exposing tracebacks."""
    global _consecutive_conflicts

    if isinstance(context.error, Conflict):
        _consecutive_conflicts += 1
        logger.warning("Başka bir bot kopyası çalışıyor, bu kopya kapatılıyor")
        if _consecutive_conflicts >= 3:
            logger.warning("3 ardışık çakışma (Conflict) algılandı, bot polling durduruluyor.")
            if context.application:
                context.application.stop_running()
        return

    _consecutive_conflicts = 0
    logger.error("Telegram güncellemesi işlenirken hata oluştu:", exc_info=context.error)
    if isinstance(update, Update) and update.effective_message:
        try:
            await update.effective_message.reply_text(
                "⚠️ Bir hata oluştu. Lütfen tekrar deneyin veya /iptal yazarak işlemi sıfırlayın."
            )
        except Exception as exc:
            # Bilinçli: Kullanıcıya Telegram mesajı iletilemezse (engellemiş/ağ kopuk) logla
            logger.warning("Hata bildirimi kullanıcıya iletilemedi: %s", type(exc).__name__)


def build_application(token: str | None = None) -> Application:
    """Build and configure the Telegram application with all command and conversation handlers."""
    effective_token = token or TELEGRAM_BOT_TOKEN
    if not effective_token:
        raise ValueError(
            "TELEGRAM_BOT_TOKEN ortam değişkeni ayarlanmamış! "
            ".env dosyasını veya ortam değişkenlerini kontrol edin."
        )

    app = ApplicationBuilder().token(effective_token).build()

    # Register handlers
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(get_profile_conversation_handler())
    app.add_handler(get_durum_conversation_handler())
    app.add_handler(CommandHandler("ilanlar", ilanlar_command))
    app.add_handler(CallbackQueryHandler(ilanlar_command, pattern=r"^menu:jobs$"))
    app.add_handler(CallbackQueryHandler(ilanlar_callback_handler, pattern=r"^(?:ilan_|sart:)"))
    app.add_handler(CallbackQueryHandler(start_profil_callback_handler, pattern=r"^start_profil$"))
    app.add_handler(CommandHandler("yardim", help_command))
    app.add_handler(CallbackQueryHandler(help_command, pattern=r"^menu:help$"))
    app.add_handler(CommandHandler("iptal", cancel_command))

    # Global error handler
    app.add_error_handler(error_handler)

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
