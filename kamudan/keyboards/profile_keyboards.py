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


def get_durum_keyboard() -> InlineKeyboardMarkup:
    """Return inline keyboard with a 'Değiştir' button for every profile field."""
    return InlineKeyboardMarkup(
        [
            [InlineKeyboardButton(text="🎓 Eğitim Düzeyini Değiştir", callback_data="edit:edu")],
            [InlineKeyboardButton(text="📚 Bölüm / Alanı Değiştir", callback_data="edit:program")],
            [InlineKeyboardButton(text="📅 KPSS Yılını Değiştir", callback_data="edit:kpss_year")],
            [InlineKeyboardButton(text="📊 KPSS Puanını Değiştir", callback_data="edit:kpss_score")],
            [InlineKeyboardButton(text="🌐 Genel İlan İznini Değiştir", callback_data="edit:allow_gen")],
            [InlineKeyboardButton(text="🗺️ Şehir Tercihlerini Değiştir", callback_data="edit:cities")],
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
