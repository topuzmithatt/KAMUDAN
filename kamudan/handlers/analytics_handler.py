"""Telegram handlers for /analiz (SBB active + archive analytics) and /kurum (institution history)."""

from __future__ import annotations

import logging
from telegram import Update
from telegram.ext import ContextTypes

from kamudan.services.sbb_analytics import (
    analyze_sbb_database,
    format_institution_history_report,
    format_telegram_analysis_message,
    get_institution_history,
)

logger = logging.getLogger(__name__)


async def analiz_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    db_path: str | None = None,
) -> None:
    """Handle `/analiz [YYYY]` — show active + historical archive seasonality and KPSS summary."""
    target_msg = update.effective_message
    if update.callback_query:
        await update.callback_query.answer()
        target_msg = update.callback_query.message
    if not target_msg:
        return

    year_filter: int | None = None
    args = getattr(context, "args", None) or []
    if args:
        raw_arg = str(args[0]).strip()
        if raw_arg.isdigit() and 2014 <= int(raw_arg) <= 2030:
            year_filter = int(raw_arg)

    try:
        summary = analyze_sbb_database(db_path=db_path, year=year_filter)
        text = format_telegram_analysis_message(summary)
    except FileNotFoundError:
        text = "⚠️ Veritabanı henüz hazır değil."
    except Exception as exc:
        logger.warning("/analiz komutu hatası: %s", type(exc).__name__)
        text = "⚠️ Analiz verileri şu anda oluşturulamadı. Lütfen tekrar deneyin."

    await target_msg.reply_text(text)


async def kurum_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    db_path: str | None = None,
) -> None:
    """Handle `/kurum <kurum adı>` — show active ads + historical recruitment calendar for an institution."""
    target_msg = update.effective_message
    if update.callback_query:
        await update.callback_query.answer()
        target_msg = update.callback_query.message
    if not target_msg:
        return

    args = getattr(context, "args", None) or []
    query = " ".join(str(a).strip() for a in args if str(a).strip()).strip()
    if not query:
        hint = (
            "🏛 *Kurum Geçmişi ve Alım Takvimi*\n\n"
            "Kullanım: `/kurum <kurum adı>`\n"
            "Örnekler:\n"
            "• `/kurum sağlık bakanlığı`\n"
            "• `/kurum hazine`\n"
            "• `/kurum tarım ve orman`\n"
            "• `/kurum belediye`"
        )
        await target_msg.reply_text(hint, parse_mode="Markdown")
        return

    try:
        hist = get_institution_history(query, db_path=db_path)
        text = format_institution_history_report(hist, telegram=True)
    except FileNotFoundError:
        text = "⚠️ Veritabanı henüz hazır değil."
    except Exception as exc:
        logger.warning("/kurum komutu hatası: %s", type(exc).__name__)
        text = "⚠️ Kurum geçmişi şu anda sorgulanamadı. Lütfen tekrar deneyin."

    await target_msg.reply_text(text)

