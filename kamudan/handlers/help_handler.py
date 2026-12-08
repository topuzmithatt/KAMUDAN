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
• */durum* - Mevcut profilinizi görüntüler ve her alanı (eğitim, bölüm, KPSS kayıtları, şehir, genel ilan izni) ayrı ayrı düzenlemenizi sağlar.
• */profil* - Profilinizi sıfırdan oluşturur veya baştan düzenler.
• */ilanlar* - Profilinizle eşleşen kamu personeli alım ilanlarını listeler.
• */bildirim* - Yeni eşleşen ilanlar için otomatik bildirim tercihlerinizi yönetir ve test bildirimi gönderir.
• */yardim* - Bu bilgilendirme mesajını gösterir.
• */iptal* - Devam eden herhangi bir profil veya durum akışını güvenle iptal eder.

*İlanlar ve Eşleştirme Arayüzü (/ilanlar):*
1. *Bölümler:* İlanlar "Eşleşenler" ve "Doğrulanamayanlar" (şartları belirsiz veya inceleme gerektirenler) olarak iki bölümde sunulur. Uyumsuz ilanlar varsayılan olarak gizlidir; "Uyumsuzları da göster" düğmesiyle açılabilir.
2. *İlan Kartları:* Her pozisyon için unvan, kurum, son başvuru tarihi, il, kontenjan, kaynak linki, eşleşen alanlar, belirsiz/çelişen koşullar ve kontrol edilmeyen şartlar özetlenir.
3. *Detay Düğmesi:* İlanın ham koşul satırlarını ve denetlenemeyen şartların tam listesini gösterir.
4. *Sıralama ve Sayfalama:* İlanlar son başvuru tarihi en yakın olandan uzağa doğru sıralanır (tarihsizler en sonda). Her sayfada 5 ilan kartı yer alır.
5. *Genel İlan Filtresi:* Profilinizde genel ilan izni kapalıysa 2001, 3001 ve 4001 kodlu pozisyonlar listelenmez.

*Önemli Not:* Eşleştirme sonuçları karar destek amaçlıdır, kesin uygunluk garantisi vermez ve resmî başvuru yerine geçmez. Başvuru yapmadan önce ilanın resmî kaynak metnini mutlaka inceleyiniz.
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
