"""Telegram `/web` command handler for 6-digit one-time Web <-> Telegram account linking."""

from __future__ import annotations

import logging
from pathlib import Path

from telegram import Update
from telegram.ext import ContextTypes

from kamudan.repositories.user_repository import UserRepository
from kamudan.repositories.web_link_repository import WebLinkRepository

logger = logging.getLogger(__name__)


async def web_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    db_path: Path | str | None = None,
) -> None:
    """Handle `/web` (generate 6-digit code) or `/web <code>` (approve web-generated code)."""
    user = update.effective_user
    message = update.effective_message
    if not user or not message:
        return

    UserRepository(db_path).get_or_create_user(
        telegram_id=user.id,
        username=user.username,
        first_name=user.first_name,
        last_name=user.last_name,
    )
    link_repo = WebLinkRepository(db_path)

    args = getattr(context, "args", None) or []
    if args:
        raw_code = "".join(ch for ch in str(args[0]) if ch.isdigit())
        if link_repo.bind_telegram_to_code(raw_code, user.id):
            await message.reply_text(
                f"✅ Web eşleme kodu (<code>{raw_code}</code>) hesabınızla ilişkilendirildi.\n\n"
                "Şimdi tarayıcıdaki KAMUDAN penceresine dönüp <b>Hesabı Bağla</b> düğmesine tıklayabilirsiniz.",
                parse_mode="HTML",
            )
            return
        await message.reply_text(
            "⚠️ Girdiğiniz eşleme kodu bulunamadı veya süresi doldu.\n\n"
            "Yeni bir 6 haneli kod almak için yalnızca <code>/web</code> yazabilirsiniz.",
            parse_mode="HTML",
        )
        return

    created = link_repo.create_code_for_telegram(user.id)
    code = created["code"]
    await message.reply_text(
        "🔗 <b>KAMUDAN Web Eşleme Kodu</b>\n\n"
        f"Eşleme kodunuz: <code>{code}</code>\n"
        "♾️ Geçerlilik: Süresiz (oturumunuz da çıkış yapana kadar açık kalır)\n\n"
        "KAMUDAN Web uygulamasında sağ üstteki <b>Telegram Bağla</b> düğmesine tıklayıp bu kodu girerek "
        "profil, favoriler, başvuru notları ve bildirim ayarlarınızı çift yönlü senkronize edebilirsiniz.",
        parse_mode="HTML",
    )

