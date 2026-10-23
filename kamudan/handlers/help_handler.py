"""Handlers for /yardim and /iptal commands."""

from __future__ import annotations

import logging
from telegram import Update
from telegram.ext import ContextTypes, ConversationHandler

logger = logging.getLogger(__name__)

HELP_TEXT = """
ℹ️ *KAMUDAN Bot Kullanım Kılavuzu*

*Kullanılabilir Komutlar:*
• */start* - Botu başlatır ve ana menüyü görüntüler. Profilinizi asla silmez.
• */durum* - Mevcut profilinizi görüntüler ve her alanı ayrı ayrı düzenlemenizi sağlar.
• */profil* - Eğitim, KPSS ve şehir tercihlerinizi sıfırdan oluşturur veya baştan düzenler.
• */ilanlar* - Profilinize uygun kamu personeli ilanlarını listeler.
• */yardim* - Bu bilgilendirme mesajını gösterir.
• */iptal* - Devam eden herhangi bir profil akışını iptal eder.

*Profil ve Eşleştirme Kuralları:*
1. *Eğitim Düzeyi:* Ortaöğretim, Ön lisans, Lisans, Yüksek lisans veya Doktora seçilir.
2. *Düz Lise:* Bölüm sorulmaz, doğrudan genel 2001 nitelik kodu atanır.
3. *Meslek Lisesi:* Alan/dal adı resmî kılavuzdan taranır ve bulunan tüm kodlar için onay istenir.
4. *Ön Lisans & Lisans:* Bölüm adı resmî tablolarda aranır. Kodunuz otomatik eşleşir veya benzer isimler sunulur. Ayrıca otomatik olarak 3001 veya 4001 genel kodu eklenir.
5. *KPSS:* Yıl ve puan bilgisi ilan koşullarıyla kontrol edilir.
6. *Şehir:* İstediğiniz illeri virgülle yazabilir veya tüm Türkiye için *Tümü* yazabilirsiniz.

*Not:* Eşleştirme sonuçları hukuki bağlayıcılık taşımaz; başvuru yapmadan önce resmî ilan metnini inceleyiniz.
"""


async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Send help message to user."""
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.message.reply_text(
            HELP_TEXT,
            parse_mode="Markdown",
        )
    elif update.message:
        await update.message.reply_text(
            HELP_TEXT,
            parse_mode="Markdown",
        )


async def cancel_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Safely cancel current active conversation without modifying stored profile."""
    context.user_data.clear()
    msg = "❌ İşlem iptal edildi. Kaydedilmiş profilinizde herhangi bir değişiklik yapılmadı.\n\nAna menü için /start komutunu kullanabilirsiniz."
    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text(msg)
    elif update.message:
        await update.message.reply_text(msg)
    return ConversationHandler.END
