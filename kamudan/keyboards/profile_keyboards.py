"""Inline keyboards used across user registration and profile flows."""

from __future__ import annotations

from telegram import InlineKeyboardButton, InlineKeyboardMarkup

from kamudan.config import EDUCATION_LEVELS


def get_education_level_keyboard() -> InlineKeyboardMarkup:
    """Return education level selection buttons."""
    buttons = [
        [InlineKeyboardButton(text=name, callback_data=f"edu:{key}")]
        for key, name in EDUCATION_LEVELS.items()
    ]
    return InlineKeyboardMarkup(buttons)


def get_high_school_type_keyboard() -> InlineKeyboardMarkup:
    """Return high school category selection buttons."""
    buttons = [
        [InlineKeyboardButton(text="🏫 Düz Lise (Genel Lise)", callback_data="hs:duz")],
        [InlineKeyboardButton(text="🛠️ Meslek Lisesi / Teknik Lise", callback_data="hs:meslek")],
    ]
    return InlineKeyboardMarkup(buttons)


def get_confirm_keyboard(
    confirm_data: str = "cf:yes",
    reject_data: str = "cf:no",
    confirm_text: str = "✅ Onayla",
    reject_text: str = "❌ Hayır, Yeniden Gir",
) -> InlineKeyboardMarkup:
    """Return standard double-confirmation keyboard."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(text=confirm_text, callback_data=confirm_data),
                InlineKeyboardButton(text=reject_text, callback_data=reject_data),
            ]
        ]
    )


def get_allow_general_keyboard() -> InlineKeyboardMarkup:
    """Return general ads permission keyboard."""
    return InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(text="✅ Evet (Varsayılan)", callback_data="gen:yes"),
                InlineKeyboardButton(text="❌ Hayır", callback_data="gen:no"),
            ]
        ]
    )


def get_skip_keyboard(
    skip_data: str = "skip:action",
    text: str = "⏭️ Atla / Belirtmek İstemiyorum",
) -> InlineKeyboardMarkup:
    """Return optional skip keyboard."""
    return InlineKeyboardMarkup([[InlineKeyboardButton(text=text, callback_data=skip_data)]])


def get_main_menu_keyboard(has_profile: bool = True) -> InlineKeyboardMarkup:
    """Return main menu buttons."""
    if has_profile:
        buttons = [
            [InlineKeyboardButton(text="👤 Profilimi Görüntüle / Düzenle", callback_data="menu:durum")],
            [InlineKeyboardButton(text="📢 İlanları Listele", callback_data="menu:jobs")],
            [
                InlineKeyboardButton(text="📰 Özet Bülteni", callback_data="menu:ozet"),
                InlineKeyboardButton(text="📅 Takvim (.ics)", callback_data="menu:takvim"),
            ],
            [InlineKeyboardButton(text="🔔 Bildirim Ayarları", callback_data="menu:bildirim")],
            [InlineKeyboardButton(text="ℹ️ Yardım", callback_data="menu:help")],
        ]
    else:
        buttons = [
            [InlineKeyboardButton(text="📝 Profil Oluştur", callback_data="menu:profile")],
            [InlineKeyboardButton(text="ℹ️ Yardım", callback_data="menu:help")],
        ]
    return InlineKeyboardMarkup(buttons)


def get_selection_keyboard(
    options: list[tuple[str, str]],
    extra_buttons: list[tuple[str, str]] | None = None,
) -> InlineKeyboardMarkup:
    """
    Return dynamic keyboard for code disambiguation or suggestions.
    options is a list of (display_text, callback_data).
    """
    buttons = [[InlineKeyboardButton(text=label, callback_data=cb)] for label, cb in options]
    if extra_buttons:
        for label, cb in extra_buttons:
            buttons.append([InlineKeyboardButton(text=label, callback_data=cb)])
    return InlineKeyboardMarkup(buttons)


def get_kpss_more_keyboard() -> InlineKeyboardMarkup:
    """Return keyboard to add another KPSS record or continue."""
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(text="➕ Başka KPSS Ekle", callback_data="kpss:add_more")],
            [InlineKeyboardButton(text="➡️ Devam Et", callback_data="kpss:continue")],
        ]
    )


def get_durum_kpss_menu_keyboard(has_records: bool = True) -> InlineKeyboardMarkup:
    """Return keyboard for managing KPSS records in /durum."""
    buttons = [
        [InlineKeyboardButton(text="➕ Yeni KPSS Kaydı Ekle", callback_data="kpss_action:add")],
    ]
    if has_records:
        buttons.extend(
            [
                [InlineKeyboardButton(text="✏️ Kayıt Düzenle", callback_data="kpss_action:edit_list")],
                [InlineKeyboardButton(text="🗑️ Kayıt Sil", callback_data="kpss_action:delete_list")],
                [InlineKeyboardButton(text="❌ Tüm KPSS Kayıtlarını Kaldır", callback_data="kpss_action:clear_all")],
            ]
        )
    buttons.append([InlineKeyboardButton(text="⬅️ Geri", callback_data="cancel:edit")])
    return InlineKeyboardMarkup(buttons)


def get_durum_keyboard() -> InlineKeyboardMarkup:
    """Return inline keyboard with a 'Değiştir' button for every profile field."""
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(text="🎓 Eğitim Düzeyini Değiştir", callback_data="edit:edu")],
            [InlineKeyboardButton(text="📚 Bölüm / Alanı Değiştir", callback_data="edit:program")],
            [InlineKeyboardButton(text="📅 KPSS Kayıtlarını Yönet", callback_data="edit:kpss")],
            [InlineKeyboardButton(text="🌐 Genel İlan İznini Değiştir", callback_data="edit:allow_gen")],
            [InlineKeyboardButton(text="🗺️ Şehir Tercihlerini Değiştir", callback_data="edit:cities")],
            [InlineKeyboardButton(text="🪪 Ek Bilgiler (Yaş · YDS · Ehliyet)", callback_data="edit:extras")],
            [InlineKeyboardButton(text="🚫 Kara Liste & 📌 Kurum Takibi", callback_data="edit:keywords")],
        ]
    )


def get_clear_or_cancel_keyboard(
    clear_data: str,
    cancel_data: str = "cancel:edit",
) -> InlineKeyboardMarkup:
    """Return keyboard with a clear/remove button and cancel button."""
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(text="🗑️ Kaldır (Boş Bırak)", callback_data=clear_data)],
            [InlineKeyboardButton(text="❌ Vazgeç", callback_data=cancel_data)],
        ]
    )


def get_cancel_keyboard(cancel_data: str = "cancel:edit") -> InlineKeyboardMarkup:
    """Return single cancel button."""
    return InlineKeyboardMarkup(
        [[InlineKeyboardButton(text="❌ Vazgeç", callback_data=cancel_data)]]
    )


KPSS_TYPE_GUIDE_TEXT = (
    "ℹ️ *KPSS Puan Türü Rehberi:*\n"
    "• *Ortaöğretim (Lise):* *P94*\n"
    "• *Ön lisans:* *P93*\n"
    "• *Lisans (Genel / B Grubu):* *P3*\n"
    "• _Lisans A Grubu / Öğretmenlik:_ P1, P2, P4, P10, P48, P121 vb.\n\n"
    "Aşağıdan doğrudan seçebilir veya farklı bir kodu yazabilirsiniz:"
)


def get_kpss_type_keyboard(
    education_level: str | None = None,
    keep_type: str | None = None,
    show_cancel: bool = False,
) -> InlineKeyboardMarkup:
    """Return one-tap KPSS P-code buttons ordered by the user's education level."""
    rows: list[list[InlineKeyboardButton]] = []
    if education_level == "ortaogretim":
        rows.append([InlineKeyboardButton("⭐ P94 (Ortaöğretim / Lise — Önerilen)", callback_data="kpss_type_pick:P94")])
        rows.append(
            [
                InlineKeyboardButton("P93 (Ön lisans)", callback_data="kpss_type_pick:P93"),
                InlineKeyboardButton("P3 (Lisans)", callback_data="kpss_type_pick:P3"),
            ]
        )
    elif education_level == "onlisans":
        rows.append([InlineKeyboardButton("⭐ P93 (Ön lisans — Önerilen)", callback_data="kpss_type_pick:P93")])
        rows.append(
            [
                InlineKeyboardButton("P94 (Ortaöğretim)", callback_data="kpss_type_pick:P94"),
                InlineKeyboardButton("P3 (Lisans)", callback_data="kpss_type_pick:P3"),
            ]
        )
    elif education_level in ("lisans", "yuksek_lisans", "doktora"):
        rows.append([InlineKeyboardButton("⭐ P3 (Lisans B Grubu — Önerilen)", callback_data="kpss_type_pick:P3")])
        rows.append(
            [
                InlineKeyboardButton("P1 (A Grubu)", callback_data="kpss_type_pick:P1"),
                InlineKeyboardButton("P10 (Öğretmenlik)", callback_data="kpss_type_pick:P10"),
            ]
        )
        rows.append(
            [
                InlineKeyboardButton("P93 (Ön lisans)", callback_data="kpss_type_pick:P93"),
                InlineKeyboardButton("P94 (Ortaöğretim)", callback_data="kpss_type_pick:P94"),
            ]
        )
    else:
        rows.append(
            [
                InlineKeyboardButton("P94 (Lise)", callback_data="kpss_type_pick:P94"),
                InlineKeyboardButton("P93 (Ön lisans)", callback_data="kpss_type_pick:P93"),
                InlineKeyboardButton("P3 (Lisans)", callback_data="kpss_type_pick:P3"),
            ]
        )

    if keep_type:
        rows.append([InlineKeyboardButton(f"⏭️ Mevcut Türü Koru ({keep_type})", callback_data="keep:kpss_type")])
    if show_cancel:
        rows.append([InlineKeyboardButton("❌ Vazgeç", callback_data="cancel:edit")])
    return InlineKeyboardMarkup(rows)
