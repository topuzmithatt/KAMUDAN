"""Handlers for /ozet (digest), /takvim (.ics calendar export), and personal application notes."""

from __future__ import annotations

import io
import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, InputFile, Update
from telegram.ext import (
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from kamudan.handlers.help_handler import cancel_command
from kamudan.handlers.ilanlar_handler import IlanlarService, clean_display_title, matches_any_keyword
from kamudan.repositories.position_action_repository import PositionActionRepository, position_action_key
from kamudan.repositories.user_extras_repository import UserExtrasRepository
from kamudan.repositories.user_repository import UserRepository
from kamudan.services.calendar_service import build_ics_calendar
from kamudan.services.notification_service import NotificationService

logger = logging.getLogger(__name__)

STATE_NOTE_INPUT = 0


async def ozet_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /ozet command or menu:ozet button."""
    user = update.effective_user
    if not user:
        return

    user_repo = UserRepository()
    if not user_repo.has_profile(user.id):
        msg = "⚠️ Özet bülteni görebilmek için önce /profil komutu ile profilinizi oluşturmalısınız."
        if update.callback_query:
            await update.callback_query.answer()
            await update.callback_query.message.reply_text(msg)
        elif update.message:
            await update.message.reply_text(msg)
        return

    svc = NotificationService()
    built = svc.build_digest_message(user.id)
    if not built:
        return
    text, kb = built
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.message.reply_text(
            text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True
        )
    elif update.message:
        await update.message.reply_text(
            text, reply_markup=kb, parse_mode="HTML", disable_web_page_preview=True
        )


async def takvim_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Export saved/applied (or matched) active job deadlines as RFC 5545 .ics file."""
    user = update.effective_user
    if not user:
        return

    target_msg = update.message or (update.callback_query.message if update.callback_query else None)
    if update.callback_query:
        await update.callback_query.answer("Takvim dosyası hazırlanıyor...")
    if not target_msg:
        return

    service = IlanlarService()
    profile = service.get_user_profile(user.id)
    if not profile:
        await target_msg.reply_text("⚠️ Takvim dışa aktarmak için önce /profil ile profilinizi oluşturun.")
        return

    matched, unverified, incompatible, _, _ = service.evaluate_all_jobs(profile)
    actions = PositionActionRepository(service.db_path).get_user_actions(user.id)
    extras_repo = UserExtrasRepository(service.db_path)
    notes_map = extras_repo.get_all_notes(user.id)
    exclude_kws = extras_repo.get_keyword_filters(user.id)["exclude"]

    tracked_keys = actions["saved"] | actions["applied"]
    hidden_keys = actions["hidden"]

    items = []
    source_label = "kaydedilen / başvurulan"
    if tracked_keys:
        for job, pos, _ in (matched + unverified + incompatible):
            k = position_action_key(job, pos)
            if k in tracked_keys and k not in hidden_keys:
                items.append((job, pos, notes_map.get(k)))
    if not items:
        source_label = "eşleşen aktif"
        for job, pos, _ in matched:
            k = position_action_key(job, pos)
            if k not in hidden_keys and not matches_any_keyword(job, pos, exclude_kws):
                items.append((job, pos, notes_map.get(k)))

    ics_bytes = build_ics_calendar(items)
    if not ics_bytes:
        await target_msg.reply_text(
            "ℹ️ Takvime aktarılabilecek son başvuru tarihi tanımlı aktif ilan bulunamadı."
        )
        return

    caption = (
        f"📅 <b>KAMUDAN Son Başvuru Takvimi</b> ({len(items)} {source_label} ilan)\n\n"
        "Dosyaya dokunarak <b>Google Takvim</b>, <b>Apple Takvim</b> veya <b>Samsung Takvim</b> "
        "uygulamasına doğrudan aktarabilirsiniz. Her ilan için <b>48 saat</b> ve <b>3 saat</b> kala otomatik hatırlatıcı eklenmiştir."
    )
    await target_msg.reply_document(
        document=InputFile(io.BytesIO(ics_bytes), filename="kamudan_takvim.ics"),
        caption=caption,
        parse_mode="HTML",
    )


async def single_position_ics_callback(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Export a single position's deadline as an .ics file from the detail view button."""
    query = update.callback_query
    user = update.effective_user
    if not query or not user or not query.data:
        return

    parts = query.data.split(":")
    if len(parts) < 3:
        await query.answer("Geçersiz takvim verisi.")
        return

    try:
        target_uid = int(parts[1])
        pos_id = int(parts[2])
    except ValueError:
        await query.answer("Geçersiz pozisyon verisi.")
        return

    if user.id != target_uid:
        await query.answer("Bu işlem başka bir kullanıcıya aittir.", show_alert=True)
        return

    service = IlanlarService()
    job, pos = None, None
    for j in service.job_repo.list_all_jobs(include_quarantined=False):
        for p in j.positions:
            if p.id == pos_id:
                job, pos = j, p
                break
        if job:
            break

    if not job or not pos:
        await query.answer("Pozisyon bulunamadı.", show_alert=True)
        return
    if not job.is_active:
        await query.answer("Bu ilanın başvuru süresi dolmuştur.", show_alert=True)
        return

    pos_key = position_action_key(job, pos)
    note = UserExtrasRepository(service.db_path).get_note(user.id, pos_key)
    ics_bytes = build_ics_calendar([(job, pos, note)])
    if not ics_bytes:
        await query.answer("Bu ilanda son başvuru tarihi tanımlı değil.", show_alert=True)
        return

    await query.answer("Takvim dosyası gönderiliyor...")
    title = clean_display_title(pos.advertisement_title or pos.title)
    fname = f"kamudan_{job.ilan_no or pos_id}.ics"
    await query.message.reply_document(
        document=InputFile(io.BytesIO(ics_bytes), filename=fname),
        caption=(
            f"📅 <b>{title}</b>\n"
            "Google Takvim, Apple Takvim veya <b>Samsung Takvim</b> ile açarak 1 dokunuşla ekleyebilirsiniz."
        ),
        parse_mode="HTML",
    )


# ---------------- Application Tracking Notes (/not + Detay button) ----------------

async def note_button_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Entry point when user clicks '📝 Not Ekle / Düzenle' on a position detail card."""
    query = update.callback_query
    user = update.effective_user
    if not query or not user or not query.data:
        return ConversationHandler.END

    parts = query.data.split(":")
    if len(parts) < 3:
        await query.answer("Geçersiz not verisi.")
        return ConversationHandler.END

    try:
        target_uid = int(parts[1])
        pos_id = int(parts[2])
    except ValueError:
        await query.answer("Pozisyon verisi okunamadı.")
        return ConversationHandler.END

    if user.id != target_uid:
        await query.answer("Bu işlem başka bir kullanıcıya aittir.", show_alert=True)
        return ConversationHandler.END

    service = IlanlarService()
    job, pos = None, None
    for j in service.job_repo.list_all_jobs(include_quarantined=False):
        for p in j.positions:
            if p.id == pos_id:
                job, pos = j, p
                break
        if job:
            break

    if not job or not pos:
        await query.answer("Pozisyon bulunamadı.", show_alert=True)
        return ConversationHandler.END

    pos_key = position_action_key(job, pos)
    existing = UserExtrasRepository(service.db_path).get_note(user.id, pos_key)
    title = clean_display_title(pos.advertisement_title or pos.title)
    context.user_data["pending_note_pos_key"] = pos_key
    context.user_data["pending_note_title"] = title

    await query.answer()
    existing_block = f"\n• Mevcut Not: <i>{existing}</i>\n" if existing else "\n"
    kb_rows = []
    if existing:
        kb_rows.append([InlineKeyboardButton("🗑️ Notu Sil", callback_data="note_act:delete")])
    kb_rows.append([InlineKeyboardButton("❌ Vazgeç", callback_data="note_act:cancel")])

    await query.message.reply_text(
        f"📝 <b>Başvuru Takip Notu — {title}</b>{existing_block}\n"
        "Bu ilan için notunuzu yazıp gönderin (Örn: <i>e-Devlet'ten başvuruldu, belge yüklendi</i>).\n"
        "İptal etmek için /iptal yazabilirsiniz:",
        reply_markup=InlineKeyboardMarkup(kb_rows),
        parse_mode="HTML",
    )
    return STATE_NOTE_INPUT


async def note_text_received(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Save or delete the user's personal note for the selected position."""
    user = update.effective_user
    if not user:
        return ConversationHandler.END

    pos_key = context.user_data.pop("pending_note_pos_key", None)
    title = context.user_data.pop("pending_note_title", "Seçili İlan")
    if not pos_key:
        return ConversationHandler.END

    if update.callback_query:
        query = update.callback_query
        await query.answer()
        if query.data == "note_act:delete":
            UserExtrasRepository().delete_note(user.id, pos_key)
            await query.edit_message_text(f"🗑️ <b>{title}</b> için notunuz silindi.", parse_mode="HTML")
        else:
            await query.edit_message_text("❌ Not düzenleme iptal edildi.")
        return ConversationHandler.END

    raw = (update.message.text or "").strip()
    if raw == "-":
        UserExtrasRepository().delete_note(user.id, pos_key)
        await update.message.reply_text(f"🗑️ <b>{title}</b> için notunuz silindi.", parse_mode="HTML")
        return ConversationHandler.END

    UserExtrasRepository().set_note(user.id, pos_key, raw)
    await update.message.reply_text(
        f"✅ <b>{title}</b> için notunuz kaydedildi:\n📝 <i>{raw[:300]}</i>",
        parse_mode="HTML",
    )
    return ConversationHandler.END


async def not_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """List all personal application tracking notes via /not."""
    user = update.effective_user
    if not user or not update.message:
        return

    notes_map = UserExtrasRepository().get_all_notes(user.id)
    if not notes_map:
        await update.message.reply_text(
            "📝 Henüz kayıtlı bir başvuru takip notunuz yok.\n"
            "/ilanlar menüsünde herhangi bir ilanın <b>🔍 Detay</b> ekranından <b>📝 Not Ekle</b> düğmesiyle not ekleyebilirsiniz.",
            parse_mode="HTML",
        )
        return

    service = IlanlarService()
    pos_lookup: dict[str, tuple[str, str]] = {}
    for j in service.job_repo.list_all_jobs(include_quarantined=False):
        for p in j.positions:
            pos_lookup[position_action_key(j, p)] = (
                clean_display_title(p.advertisement_title or p.title),
                j.institution or "-",
            )

    lines = ["📝 <b>BAŞVURU TAKİP NOTLARINIZ</b>\n"]
    for idx, (pkey, note_txt) in enumerate(notes_map.items(), 1):
        title, inst = pos_lookup.get(pkey, (pkey, ""))
        inst_part = f" ({inst})" if inst else ""
        lines.append(f"{idx}. <b>{title}</b>{inst_part}\n   💬 {note_txt}")

    await update.message.reply_text("\n".join(lines), parse_mode="HTML")


def get_note_conversation_handler() -> ConversationHandler:
    """Build ConversationHandler for interactive position note editing."""
    return ConversationHandler(
        entry_points=[
            CallbackQueryHandler(note_button_entry, pattern=r"^ilan_note:"),
        ],
        states={
            STATE_NOTE_INPUT: [
                CallbackQueryHandler(note_text_received, pattern=r"^note_act:"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, note_text_received),
            ],
        },
        fallbacks=[CommandHandler("iptal", cancel_command)],
        allow_reentry=True,
        per_user=True,
        per_chat=True,
    )

