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
• */durum* - Profilinizi görüntüler; eğitim, bölüm, KPSS (tek alan dahil), şehir, *Yaş/YDS/Ehliyet* ve *Kara Liste / Kurum Takibi* ayarlarını düzenlemenizi sağlar.
• */profil* - Profilinizi sıfırdan oluşturur veya baştan düzenler.
• */ilanlar* - Profilinizle eşleşen ilanları listeler (*/ilanlar ankara*, */ilanlar tekniker* gibi arama destekler).
• */ozet* - Eşleşen, son 7 günde açılan, yaklaşan ve *💡 … olsaydı başvurabilirdin* ilanlarının özet bültenini gösterir.
• */analiz* - SBB aktif ve geçmiş arşiv ilanlarının mevsimsel yoğunluk, kurum ve KPSS taban puan analizini gösterir (ör. */analiz 2025*).
• */kurum* - Yazdığınız kurumun aktif ilanlarını ve geçmiş yıllarda hangi aylarda ilan açtığını listeler (ör. */kurum sağlık bakanlığı*).
• */takvim* - Kaydedilen/eşleşen ilanların son başvuru tarihlerini *Google, Apple ve Samsung Takvim* uyumlu `.ics` dosyası olarak indirir.
• */not* - İlanlara eklediğiniz kişisel başvuru takip notlarınızı listeler.
• */bildirim* - Otomatik yeni ilan, son 48 saat hatırlatıcısı, ilan değişiklik bildirimi ve günlük/haftalık özet bülteni ayarlarını yönetir.
• */web* - KAMUDAN Web uygulamasıyla profil, favori, not ve bildirim ayarlarını eşlemek için 6 haneli tek seferlik kod üretir.
• */yardim* - Bu bilgilendirme mesajını gösterir.
• */iptal* - Devam eden herhangi bir işlemi güvenle iptal eder.

*İlanlar ve Eşleştirme Arayüzü (/ilanlar):*
1. *Bölümler & Hızlı Filtreler:* İlanları "Tümü", "🟢 Eşleşen", "🆕 3 Gün", "KPSS'siz", "⭐ Kayıtlı", "✅ Başvuru" ve "🙈 Gizli" düğmeleriyle anında filtreleyebilirsiniz.
2. *İlan Kartları:* Her pozisyon için unvan, kurum, son başvuru tarihi, il, kontenjan, kaynak linki, eşleşen alanlar, belirsiz/çelişen koşullar ve kontrol edilmeyen şartlar özetlenir.
3. *Detay ve İşlem Düğmeleri:* Her ilanın detay ekranında ve bildirim kartlarında *⭐ Kaydet*, *✅ Başvurdum* ve *🙈 Gizle* düğmelerini kullanabilirsiniz. Gizlediğiniz ilanlar listede ve otomatik bildirimlerde çıkmaz.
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
