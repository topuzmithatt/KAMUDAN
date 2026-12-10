"""Main entry point for KAMUDAN Telegram Bot."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import sys
import time
import warnings

from telegram import BotCommand, Update
from telegram.error import Conflict
from telegram.ext import (
    Application,
    ApplicationBuilder,
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
)
from telegram.warnings import PTBUserWarning

warnings.filterwarnings("ignore", category=PTBUserWarning)

from kamudan.config import (
    AUTO_FETCH_LIVE,
    AUTO_FETCH_SBB,
    AUTO_FETCH_SBB_INTERVAL_HOURS,
    AUTO_FETCH_SBB_MAX_ILAN,
    AUTO_NOTIFY_ENABLED,
    AUTO_NOTIFY_INTERVAL_MINUTES,
    KAMUDAN_DB,
    TELEGRAM_BOT_TOKEN,
)
from kamudan.database import init_db
from kamudan.handlers.analytics_handler import analiz_command, kurum_command
from kamudan.handlers.bildirim_handler import bildirim_callback_handler, bildirim_command
from kamudan.handlers.durum_handler import get_durum_conversation_handler
from kamudan.handlers.extras_handler import (
    get_note_conversation_handler,
    not_command,
    ozet_command,
    single_position_ics_callback,
    takvim_command,
)
from kamudan.handlers.help_handler import cancel_command, help_command
from kamudan.handlers.ilanlar_handler import (
    ilanlar_callback_handler,
    ilanlar_command,
    start_profil_callback_handler,
)
from kamudan.handlers.profile_handler import get_profile_conversation_handler
from kamudan.handlers.start_handler import start_command
from kamudan.handlers.web_link_handler import web_command
from kamudan.logging_config import setup_logging
from kamudan.services.notification_service import NotificationService

logger = logging.getLogger("kamudan.bot")

_consecutive_conflicts: int = 0


def get_consecutive_conflicts() -> int:
    """Helper for testing consecutive conflict count."""
    return _consecutive_conflicts


def reset_consecutive_conflicts() -> None:
    """Helper to reset consecutive conflict count."""
    global _consecutive_conflicts
    _consecutive_conflicts = 0


# Brief deploy/restart overlaps make BOTH copies see Conflict. Stopping after only a few
# consecutive Conflicts used to shut every copy down and leave the bot dead until manual restart.
_CONFLICT_YIELD_AFTER = 30
_CONFLICT_BACKOFF_CAP_SECONDS = 30.0


async def error_handler(update: object, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Log the error and inform user politely without exposing tracebacks."""
    global _consecutive_conflicts

    if isinstance(context.error, Conflict):
        _consecutive_conflicts += 1
        backoff = min(_CONFLICT_BACKOFF_CAP_SECONDS, float(2 ** min(_consecutive_conflicts, 4)))
        logger.warning(
            "Başka bir bot kopyası getUpdates kullanıyor (çakışma #%s). %.0fs geri çekiliniyor; "
            "diğer kopya kapanırsa bu süreç yeniden bağlanır.",
            _consecutive_conflicts,
            backoff,
        )
        await asyncio.sleep(backoff)
        # Only yield after a long sustained fight so a short overlap cannot kill every copy.
        if _consecutive_conflicts >= _CONFLICT_YIELD_AFTER and context.application:
            logger.warning(
                "%s ardışık Conflict — bu kopya kapanıyor. Aynı token ile yalnızca bir süreç çalıştırın.",
                _CONFLICT_YIELD_AFTER,
            )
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


def _run_scheduled_live_fetch() -> int:
    """Run polite live Kariyer Kapısı fetch respecting built-in cooldown and DB backup rules."""
    from kamudan.scrapers.live_fetcher import run_live_fetch

    return run_live_fetch(
        confirm_live=True,
        max_ilan=10,
        write=True,
        db_path=str(KAMUDAN_DB),
        allow_production=True,
        yes=True,
    )


def _run_scheduled_sbb_fetch() -> int:
    """Run polite incremental live SBB Kamu İlan fetch (skips already-stored ads before downloading PDFs)."""
    from kamudan.scrapers.sbb_fetcher import run_sbb_fetch

    return run_sbb_fetch(
        confirm_live=True,
        max_ilan=AUTO_FETCH_SBB_MAX_ILAN,
        write=True,
        db_path=str(KAMUDAN_DB),
        allow_production=True,
        yes=True,
    )


async def _auto_notification_loop(
    app: Application,
    interval_minutes: int,
    fetch_live: bool = False,
    fetch_sbb: bool = False,
    sbb_interval_hours: float = 6.0,
    initial_delay_seconds: float = 15.0,
) -> None:
    """Periodic background loop that optionally fetches Kariyer Kapısı & SBB jobs and sends opt-in notifications."""
    interval_seconds = max(60, int(interval_minutes) * 60)
    sbb_interval_seconds = max(1800.0, float(sbb_interval_hours) * 3600.0)
    last_sbb_run_ts: float = 0.0
    logger.info(
        "Otomatik bildirim zamanlayıcısı başlatıldı (aralık=%s dk, KK canlı=%s, SBB otonom=%s/%sh).",
        interval_minutes,
        fetch_live,
        fetch_sbb,
        sbb_interval_hours,
    )
    try:
        if initial_delay_seconds > 0:
            await asyncio.sleep(initial_delay_seconds)
        while True:
            if fetch_live:
                try:
                    rc = await asyncio.to_thread(_run_scheduled_live_fetch)
                    logger.info("Zamanlanmış Kariyer Kapısı canlı kontrolü tamamlandı (rc=%s).", rc)
                except Exception as exc:
                    logger.warning("Zamanlanmış Kariyer Kapısı canlı kontrolü hata verdi: %s", type(exc).__name__)

            if fetch_sbb and (time.monotonic() - last_sbb_run_ts >= sbb_interval_seconds or last_sbb_run_ts == 0.0):
                last_sbb_run_ts = time.monotonic()
                try:
                    rc_sbb = await asyncio.to_thread(_run_scheduled_sbb_fetch)
                    logger.info("Zamanlanmış SBB Kamu İlan kontrolü tamamlandı (rc=%s).", rc_sbb)
                except Exception as exc:
                    logger.warning("Zamanlanmış SBB Kamu İlan kontrolü hata verdi: %s", type(exc).__name__)

            try:
                summary = await NotificationService().dispatch_all_pending(app.bot)
                logger.info(
                    "Otomatik bildirim döngüsü tamamlandı: users=%s, sent=%s, errors=%s",
                    summary["users_checked"],
                    summary["messages_sent"],
                    summary["errors"],
                )
            except Exception as exc:
                logger.warning("Otomatik bildirim döngüsü hata verdi: %s", type(exc).__name__)

            await asyncio.sleep(interval_seconds)
    except asyncio.CancelledError:
        logger.info("Otomatik bildirim zamanlayıcısı durduruldu.")
        raise


BOT_COMMANDS: list[BotCommand] = [
    BotCommand("start", "Ana menü ve profil özeti"),
    BotCommand("ilanlar", "Uygun ilanları listele (/ilanlar kelime)"),
    BotCommand("ozet", "İlan özet bülteni (yeni, acil, yakın)"),
    BotCommand("analiz", "SBB aktif ve arşiv ilan istatistikleri"),
    BotCommand("kurum", "Kurum geçmiş alım takvimi (/kurum ad)"),
    BotCommand("takvim", "Son başvuru takvimini indir (.ics)"),
    BotCommand("not", "Başvuru takip notlarım"),
    BotCommand("durum", "Profil, ek bilgiler ve kara liste"),
    BotCommand("bildirim", "Otomatik bildirim, hatırlatıcı ve bülten"),
    BotCommand("web", "Web uygulaması hesap eşleme kodu üret"),
    BotCommand("profil", "Yeni profil oluştur / sıfırla"),
    BotCommand("yardim", "Yardım ve komut rehberi"),
    BotCommand("iptal", "Mevcut işlemi iptal et"),
]


async def _register_bot_commands(application: Application) -> None:
    """Register Telegram client slash-command menu safely on startup."""
    try:
        await application.bot.set_my_commands(BOT_COMMANDS)
        logger.info("Telegram komut menüsü kaydedildi (%s komut).", len(BOT_COMMANDS))
    except Exception as exc:
        logger.warning("Telegram komut menüsü kaydedilemedi: %s", type(exc).__name__)


def build_application(
    token: str | None = None,
    enable_auto_notify: bool | None = None,
    notify_interval_minutes: int | None = None,
    fetch_live: bool | None = None,
    fetch_sbb: bool | None = None,
    sbb_interval_hours: float | None = None,
) -> Application:
    """Build and configure the Telegram application with all command and conversation handlers."""
    effective_token = token or TELEGRAM_BOT_TOKEN
    if not effective_token:
        raise ValueError(
            "TELEGRAM_BOT_TOKEN ortam değişkeni ayarlanmamış! "
            ".env dosyasını veya ortam değişkenlerini kontrol edin."
        )

    auto_notify = AUTO_NOTIFY_ENABLED if enable_auto_notify is None else enable_auto_notify
    interval = AUTO_NOTIFY_INTERVAL_MINUTES if notify_interval_minutes is None else max(1, int(notify_interval_minutes))
    do_fetch_live = AUTO_FETCH_LIVE if fetch_live is None else fetch_live
    do_fetch_sbb = AUTO_FETCH_SBB if fetch_sbb is None else fetch_sbb
    eff_sbb_hours = AUTO_FETCH_SBB_INTERVAL_HOURS if sbb_interval_hours is None else max(0.5, float(sbb_interval_hours))

    async def _post_init(application: Application) -> None:
        from kamudan.config import (
            PDF_SERVER_ENABLED,
            PDF_SERVER_HOST,
            PDF_SERVER_PORT,
            SBB_PDF_BASE_URL,
        )
        from kamudan.handlers.ilanlar_handler import set_bot_username, set_pdf_base_url
        from kamudan.services.pdf_server import SbbPdfServer

        # Stale webhooks silently block polling; clear before getUpdates starts.
        try:
            await application.bot.delete_webhook(drop_pending_updates=False)
            logger.info("Telegram webhook temizlendi; polling hazır.")
        except Exception as exc:
            logger.warning("Webhook temizlenemedi: %s", type(exc).__name__)

        try:
            me = await application.bot.get_me()
            set_bot_username(getattr(me, "username", None))
            logger.info("Telegram bot bağlantısı doğrulandı: @%s", getattr(me, "username", "?"))
        except Exception as exc:
            logger.warning("Bot kullanıcı adı alınamadı: %s", exc)

        if PDF_SERVER_ENABLED:
            try:
                pdf_srv = SbbPdfServer(host=PDF_SERVER_HOST, port=PDF_SERVER_PORT)
                local_url = pdf_srv.start()
                application.bot_data["_pdf_server"] = pdf_srv
                set_pdf_base_url(SBB_PDF_BASE_URL or local_url)
            except Exception as exc:
                logger.warning("SBB PDF sunucusu başlatılamadı: %s", exc)
                if SBB_PDF_BASE_URL:
                    set_pdf_base_url(SBB_PDF_BASE_URL)
        elif SBB_PDF_BASE_URL:
            set_pdf_base_url(SBB_PDF_BASE_URL)

        await _register_bot_commands(application)
        if auto_notify:
            application.bot_data["_auto_notify_task"] = asyncio.create_task(
                _auto_notification_loop(
                    application,
                    interval_minutes=interval,
                    fetch_live=do_fetch_live,
                    fetch_sbb=do_fetch_sbb,
                    sbb_interval_hours=eff_sbb_hours,
                )
            )

    async def _post_shutdown(application: Application) -> None:
        from kamudan.handlers.ilanlar_handler import set_pdf_base_url

        pdf_srv = application.bot_data.pop("_pdf_server", None)
        if pdf_srv is not None:
            pdf_srv.stop()
        set_pdf_base_url(None)
        task = application.bot_data.pop("_auto_notify_task", None)
        if task and not task.done():
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task

    builder = ApplicationBuilder().token(effective_token).post_init(_post_init).post_shutdown(_post_shutdown)
    app = builder.build()
    app.bot_data["auto_notify_enabled"] = bool(auto_notify)

    # Register handlers
    app.add_handler(CommandHandler("start", start_command))
    app.add_handler(get_profile_conversation_handler())
    app.add_handler(get_durum_conversation_handler())
    app.add_handler(get_note_conversation_handler())
    app.add_handler(CommandHandler("ilanlar", ilanlar_command))
    app.add_handler(CallbackQueryHandler(ilanlar_command, pattern=r"^menu:jobs$"))
    app.add_handler(CallbackQueryHandler(single_position_ics_callback, pattern=r"^ilan_ics:"))
    app.add_handler(CallbackQueryHandler(ilanlar_callback_handler, pattern=r"^(?:ilan_|sart:)"))
    app.add_handler(CommandHandler("ozet", ozet_command))
    app.add_handler(CallbackQueryHandler(ozet_command, pattern=r"^menu:ozet$"))
    app.add_handler(CommandHandler("analiz", analiz_command))
    app.add_handler(CommandHandler("kurum", kurum_command))
    app.add_handler(CommandHandler("takvim", takvim_command))
    app.add_handler(CallbackQueryHandler(takvim_command, pattern=r"^menu:takvim$"))
    app.add_handler(CommandHandler("not", not_command))
    app.add_handler(CommandHandler("bildirim", bildirim_command))
    app.add_handler(CallbackQueryHandler(bildirim_callback_handler, pattern=r"^(?:bildirim:[a-z_]+|menu:bildirim)$"))
    app.add_handler(CommandHandler("web", web_command))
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
    app.run_polling(
        allowed_updates=Update.ALL_TYPES,
        bootstrap_retries=-1,
        drop_pending_updates=False,
    )


if __name__ == "__main__":
    main()
