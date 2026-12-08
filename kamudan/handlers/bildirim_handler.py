"""Handlers for /bildirim command and inline notification settings management."""

from __future__ import annotations

import logging

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from kamudan.config import AUTO_FETCH_LIVE, AUTO_NOTIFY_ENABLED, AUTO_NOTIFY_INTERVAL_MINUTES
from kamudan.repositories.user_repository import UserRepository
from kamudan.services.notification_service import NotificationRepository, NotificationService

logger = logging.getLogger(__name__)


def _build_bildirim_view(user_id: int, db_path: str | None = None) -> tuple[str, InlineKeyboardMarkup]:
    """Render notification settings summary text and inline keyboard."""
    repo = NotificationRepository(db_path)
    settings = repo.get_settings(user_id)
    delivered_count = repo.count_deliveries(user_id)

    status_badge = "🔔 <b>AÇIK</b>" if settings.enabled else "🔕 <b>KAPALI</b>"
    uncertain_badge = "Açık" if settings.include_uncertain else "Kapalı"
    deadline_badge = "Açık" if settings.remind_deadline else "Kapalı"
    digest_labels = {
        "off": "Kapalı",
        "daily": "Günlük (20:00)",
        "weekly": "Haftalık (Pazar 20:00)",
    }
    digest_badge = digest_labels.get(settings.digest_mode, "Kapalı")
    if AUTO_NOTIFY_ENABLED:
        fetch_note = "canlı Kariyer Kapısı + DB" if AUTO_FETCH_LIVE else "DB"
        sched_line = f"⏱️ <b>Otomatik Kontrol:</b> Her {AUTO_NOTIFY_INTERVAL_MINUTES} dakikada bir ({fetch_note})"
    else:
        sched_line = "⏱️ <b>Otomatik Kontrol:</b> Arka plan zamanlayıcı kapalı (elle kontrol aktif)"

    text = (
        "🔔 <b>OTOMATİK İLAN BİLDİRİM AYARLARI</b>\n\n"
        f"• <b>Durum:</b> {status_badge}\n"
        f"• <b>Doğrulanamayan (🟡) İlanları Bildir:</b> {uncertain_badge}\n"
        f"• <b>Son 48 Saat Hatırlatıcısı (⏰):</b> {deadline_badge}\n"
        f"• <b>Özet Bülteni (📰):</b> {digest_badge}\n"
        f"• <b>Daha Önce Bildirilen Pozisyon:</b> {delivered_count}\n"
        f"{sched_line}\n\n"
        "Bildirimler açıkken yeni eşleşen ilanlar, son 48 saat hatırlatıcıları ve ilan değişiklikleri "
        "(süre uzatma / kontenjan güncellemesi) otomatik iletilir."
    )

    toggle_label = "🔕 Bildirimleri Kapat" if settings.enabled else "🔔 Bildirimleri Aç"
    uncertain_label = (
        "🟡 Doğrulanamayanları Bildir: Açık"
        if settings.include_uncertain
        else "🟡 Doğrulanamayanları Bildir: Kapalı"
    )
    deadline_label = (
        "⏰ Son 48 Saat Hatırlatıcı: Açık"
        if settings.remind_deadline
        else "⏰ Son 48 Saat Hatırlatıcı: Kapalı"
    )
    digest_btn_label = f"📰 Özet Bülteni: {digest_badge}"

    keyboard = InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(toggle_label, callback_data="bildirim:toggle")],
            [InlineKeyboardButton(uncertain_label, callback_data="bildirim:toggle_uncertain")],
            [InlineKeyboardButton(deadline_label, callback_data="bildirim:toggle_deadline")],
            [InlineKeyboardButton(digest_btn_label, callback_data="bildirim:cycle_digest")],
            [InlineKeyboardButton("🧪 Test Bildirimi Gönder", callback_data="bildirim:test")],
            [InlineKeyboardButton("🔄 Şimdi Yeni İlanları Kontrol Et", callback_data="bildirim:check_now")],
            [InlineKeyboardButton("🗑️ Bildirim Geçmişini Sıfırla", callback_data="bildirim:reset")],
        ]
    )
    return text, keyboard


async def bildirim_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /bildirim command or menu:bildirim button."""
    user = update.effective_user
    if not user:
        return

    user_repo = UserRepository()
    user_repo.get_or_create_user(
        telegram_id=user.id,
        username=user.username,
        first_name=user.first_name,
        last_name=user.last_name,
    )

    if not user_repo.has_profile(user.id):
        msg = "⚠️ Otomatik bildirimleri açmadan önce /profil komutu ile profilinizi oluşturmalısınız."
        if update.callback_query:
            await update.callback_query.answer()
            await update.callback_query.message.reply_text(msg)
        elif update.message:
            await update.message.reply_text(msg)
        return

    text, keyboard = _build_bildirim_view(user.id)
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.message.reply_text(text, reply_markup=keyboard, parse_mode="HTML")
    elif update.message:
        await update.message.reply_text(text, reply_markup=keyboard, parse_mode="HTML")


async def bildirim_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle inline button callbacks under bildirim:* and menu:bildirim."""
    query = update.callback_query
    user = update.effective_user
    if not query or not user:
        return

    data = query.data or ""
    if data == "menu:bildirim":
        await bildirim_command(update, context)
        return

    user_repo = UserRepository()
    if not user_repo.has_profile(user.id):
        await query.answer("Önce /profil ile profil oluşturun.", show_alert=True)
        return

    repo = NotificationRepository()
    svc = NotificationService()

    if data == "bildirim:toggle":
        current = repo.get_settings(user.id)
        updated = repo.set_settings(user.id, enabled=not current.enabled)
        await query.answer("Bildirimler açıldı!" if updated.enabled else "Bildirimler kapatıldı.")
        text, keyboard = _build_bildirim_view(user.id)
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="HTML")
        return

    if data == "bildirim:toggle_uncertain":
        current = repo.get_settings(user.id)
        updated = repo.set_settings(user.id, include_uncertain=not current.include_uncertain)
        await query.answer(
            "Doğrulanamayan ilanlar da bildirilecek."
            if updated.include_uncertain
            else "Yalnızca tam eşleşen ilanlar bildirilecek."
        )
        text, keyboard = _build_bildirim_view(user.id)
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="HTML")
        return

    if data == "bildirim:toggle_deadline":
        current = repo.get_settings(user.id)
        updated = repo.set_settings(user.id, remind_deadline=not current.remind_deadline)
        await query.answer(
            "Son 48 saat başvuru hatırlatıcısı açıldı."
            if updated.remind_deadline
            else "Son 48 saat başvuru hatırlatıcısı kapatıldı."
        )
        text, keyboard = _build_bildirim_view(user.id)
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="HTML")
        return

    if data == "bildirim:cycle_digest":
        current = repo.get_settings(user.id)
        order = ("off", "weekly", "daily")
        nxt = order[(order.index(current.digest_mode) + 1) % len(order)] if current.digest_mode in order else "weekly"
        updated = repo.set_settings(user.id, digest_mode=nxt)
        msg_map = {
            "off": "Otomatik özet bülteni kapatıldı.",
            "weekly": "Haftalık özet bülteni (Pazar 20:00) açıldı.",
            "daily": "Günlük özet bülteni (Her gün 20:00) açıldı.",
        }
        await query.answer(msg_map[updated.digest_mode])
        text, keyboard = _build_bildirim_view(user.id)
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="HTML")
        return

    if data == "bildirim:test":
        await query.answer("Test bildirimi hazırlanıyor...")
        sent = await svc.send_test_notification(context.bot, user.id)
        if not sent:
            await query.message.reply_text(
                "ℹ️ Şu an profilinizle eşleşen veya doğrulanamayan aktif ilan bulunamadığı için test kartı oluşturulamadı."
            )
        return

    if data == "bildirim:check_now":
        await query.answer("Yeni ilanlar, son başvurular ve değişiklikler kontrol ediliyor...")
        sent_count = await svc.dispatch_for_user(context.bot, user.id)
        reminder_count = await svc.dispatch_deadline_reminders_for_user(context.bot, user.id)
        change_count = await svc.dispatch_job_change_notifications_for_user(context.bot, user.id)
        parts_msg = []
        if sent_count > 0:
            parts_msg.append(f"{sent_count} yeni uygun pozisyon bildirimi")
        if reminder_count > 0:
            parts_msg.append(f"{reminder_count} son başvuru hatırlatıcısı")
        if change_count > 0:
            parts_msg.append(f"{change_count} ilan değişiklik bildirimi")
        if parts_msg:
            await query.message.reply_text(f"✅ {' ve '.join(parts_msg)} gönderildi.")
        else:
            await query.message.reply_text(
                "ℹ️ Şu an daha önce bildirilmemiş yeni bir eşleşen ilan, değişiklik veya yaklaşan son başvuru bulunmuyor."
            )
        text, keyboard = _build_bildirim_view(user.id)
        try:
            await query.edit_message_text(text, reply_markup=keyboard, parse_mode="HTML")
        except Exception as exc:
            logger.debug("Bildirim paneli güncellenemedi (değişiklik yok): %s", type(exc).__name__)
        return

    if data == "bildirim:reset":
        cleared = repo.clear_deliveries(user.id)
        await query.answer(f"Bildirim geçmişi sıfırlandı ({cleared} kayıt silindi).")
        text, keyboard = _build_bildirim_view(user.id)
        try:
            await query.edit_message_text(text, reply_markup=keyboard, parse_mode="HTML")
        except Exception as exc:
            logger.debug("Bildirim paneli güncellenemedi (değişiklik yok): %s", type(exc).__name__)
        return

    await query.answer()
