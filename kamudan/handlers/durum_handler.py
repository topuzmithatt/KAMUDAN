"""Handler for /durum command and individual profile field editing."""

from __future__ import annotations

import datetime
import logging
import re
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    CallbackQueryHandler,
    CommandHandler,
    ContextTypes,
    ConversationHandler,
    MessageHandler,
    filters,
)

from kamudan.config import (
    EDUCATION_LEVELS,
    MIN_KPSS_YEAR,
    get_max_kpss_year,
    validate_kpss_type,
    validate_kpss_year,
)
from kamudan.handlers.help_handler import cancel_command
from kamudan.handlers.start_handler import format_profile_summary
from kamudan.keyboards.profile_keyboards import (
    KPSS_TYPE_GUIDE_TEXT,
    get_cancel_keyboard,
    get_clear_or_cancel_keyboard,
    get_confirm_keyboard,
    get_durum_keyboard,
    get_durum_kpss_menu_keyboard,
    get_education_level_keyboard,
    get_high_school_type_keyboard,
    get_kpss_type_keyboard,
    get_selection_keyboard,
    get_skip_keyboard,
)
from kamudan.models import (
    Profile,
    UserCity,
    UserKPSS,
    UserProgram,
    UserQualificationCode,
)
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.repositories.user_extras_repository import UserExtrasRepository
from kamudan.repositories.user_repository import UserRepository
from kamudan.services.city_service import CityService

logger = logging.getLogger(__name__)

# States for Durum ConversationHandler
(
    STATE_DURUM_MENU,
    STATE_EDIT_EDU_CONFIRM,
    STATE_EDIT_EDU_SELECT,
    STATE_EDIT_HS_TYPE,
    STATE_EDIT_MESLEK_INPUT,
    STATE_EDIT_MESLEK_CONFIRM,
    STATE_EDIT_PROG_INPUT,
    STATE_EDIT_PROG_CONFIRM,
    STATE_EDIT_PROG_SELECT_CODE,
    STATE_EDIT_PROG_SUGGESTION,
    STATE_EDIT_GRADUATE_INPUT,
    STATE_EDIT_KPSS_MENU,
    STATE_EDIT_KPSS_YEAR,
    STATE_EDIT_KPSS_TYPE,
    STATE_EDIT_KPSS_SCORE,
    STATE_EDIT_KPSS_SELECT_RECORD,
    STATE_EDIT_KPSS_FIELD_MENU,
    STATE_EDIT_ALLOW_GEN,
    STATE_EDIT_CITIES_INPUT,
    STATE_EDIT_CITIES_CONFIRM,
    STATE_EDIT_EXTRAS_MENU,
    STATE_EDIT_BIRTH_YEAR,
    STATE_EDIT_YDS_MENU,
    STATE_EDIT_YDS_SCORE,
    STATE_EDIT_LICENSE_MENU,
    STATE_EDIT_LICENSE_CUSTOM,
    STATE_EDIT_EXTRA_CHOICE,
    STATE_EDIT_EXPERIENCE_CUSTOM,
    STATE_EDIT_HEIGHT_WEIGHT,
    STATE_EDIT_CERTS_MENU,
    STATE_EDIT_KEYWORDS_MENU,
    STATE_EDIT_KEYWORDS_INPUT,
) = range(32)


async def durum_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Entry point for /durum command."""
    user = update.effective_user
    if not user:
        return ConversationHandler.END

    user_repo = UserRepository()
    profile = user_repo.get_profile(user.id)

    if not profile:
        text = (
            "⚠️ *Kayıtlı Profiliniz Bulunmamaktadır!*\n\n"
            "Kamu personeli alım ilanlarıyla eşleşebilmek için lütfen önce profilinizi oluşturun.\n\n"
            "Profil oluşturmak için */profil* komutunu kullanabilirsiniz."
        )
        keyboard = InlineKeyboardMarkup(
            [[InlineKeyboardButton(text="📝 Profil Oluştur", callback_data="menu:profile")]]
        )
        if update.callback_query:
            await update.callback_query.answer()
            await update.callback_query.message.reply_text(text, reply_markup=keyboard, parse_mode="Markdown")
        elif update.message:
            await update.message.reply_text(text, reply_markup=keyboard, parse_mode="Markdown")
        return ConversationHandler.END

    # User has profile: display full summary and field edit buttons
    context.user_data["current_profile"] = profile
    context.user_data["edit_draft"] = {}

    summary = format_profile_summary(profile)
    msg = (
        f"📊 *Profil Durumunuz:*\n\n"
        f"{summary}\n\n"
        "Düzenlemek istediğiniz alanı aşağıdaki düğmelerden seçebilirsiniz:"
    )
    keyboard = get_durum_keyboard()

    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.message.reply_text(msg, reply_markup=keyboard, parse_mode="Markdown")
    elif update.message:
        await update.message.reply_text(msg, reply_markup=keyboard, parse_mode="Markdown")

    return STATE_DURUM_MENU


async def handle_edit_menu_choice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Dispatch to specific field edit flow."""
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    user_id = update.effective_user.id

    user_repo = UserRepository()
    profile = user_repo.get_profile(user_id)
    if not profile:
        await query.edit_message_text("Profil bulunamadı. Lütfen /profil ile oluşturun.")
        return ConversationHandler.END
    context.user_data["current_profile"] = profile
    draft = context.user_data.setdefault("edit_draft", {})

    if data == "edit:edu":
        # Education level change requires explicit warning and confirmation
        text = (
            "⚠️ *Dikkat:* Eğitim düzeyinizi değiştirirseniz mevcut bölümünüz ve nitelik kodlarınız "
            "geçersiz olacak ve yeni düzeyinize göre yeniden belirlenecektir.\n\n"
            "Diğer bilgileriniz (KPSS yılı, puanı, şehir tercihleriniz) korunacaktır.\n\n"
            "Eğitim düzeyinizi değiştirmek istiyor musunuz?"
        )
        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(text="⚠️ Evet, Değiştir", callback_data="cf_educhg:yes"),
                    InlineKeyboardButton(text="❌ Vazgeç", callback_data="cancel:edit"),
                ]
            ]
        )
        await query.edit_message_text(text, reply_markup=keyboard, parse_mode="Markdown")
        return STATE_EDIT_EDU_CONFIRM

    elif data == "edit:program":
        # Change program/field for current education level
        edu_name = EDUCATION_LEVELS.get(profile.education_level, profile.education_level)
        if profile.education_level == "ortaogretim":
            await query.edit_message_text(
                "🏫 *Ortaöğretim Bölüm / Alan Değiştirme*\n\nLütfen lise türünüzü seçin:",
                reply_markup=get_high_school_type_keyboard(),
                parse_mode="Markdown",
            )
            return STATE_EDIT_HS_TYPE
        elif profile.education_level in ("onlisans", "lisans"):
            await query.edit_message_text(
                f"📚 *{edu_name} Bölüm Adı Değiştirme*\n\n"
                "Lütfen mezun olduğunuz yeni bölüm / program adını yazın:\n"
                "*(Eski bölüm ve kodlarınız onaylanana kadar korunur)*",
                reply_markup=get_cancel_keyboard(),
                parse_mode="Markdown",
            )
            return STATE_EDIT_PROG_INPUT
        else:
            await query.edit_message_text(
                f"🎓 *{edu_name} Alan Değiştirme*\n\nLütfen yeni program / anabilim dalı adını yazın:",
                reply_markup=get_cancel_keyboard(),
                parse_mode="Markdown",
            )
            return STATE_EDIT_GRADUATE_INPUT

    elif data in ("edit:kpss", "edit:kpss_year", "edit:kpss_score"):
        return await show_kpss_menu(query, profile)

    elif data == "edit:allow_gen":
        curr_val = "Evet" if profile.allow_general else "Hayır"
        keyboard = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton(text="✅ Evet (Genel İlanlar Dahil)", callback_data="gen_edit:yes"),
                    InlineKeyboardButton(text="❌ Hayır (Yalnızca Alana Özel)", callback_data="gen_edit:no"),
                ],
                [InlineKeyboardButton(text="🔙 Vazgeç", callback_data="cancel:edit")],
            ]
        )
        await query.edit_message_text(
            f"🌐 *Genel İlan İznini Değiştir*\n\n"
            f"• Mevcut Tercih: *{curr_val}*\n\n"
            "Herhangi bir bölüm şartı aramayan genel ilanların gösterilmesini istiyor musunuz?",
            reply_markup=keyboard,
            parse_mode="Markdown",
        )
        return STATE_EDIT_ALLOW_GEN

    elif data == "edit:cities":
        draft["cities_mode"] = "replace"
        curr_cities = "Tümü (81 İl)" if profile.has_all_cities else ", ".join(sorted(profile.city_names))
        city_buttons: list[list[InlineKeyboardButton]] = []
        if not profile.has_all_cities:
            city_buttons.append(
                [
                    InlineKeyboardButton(text="➕ Mevcutlara Şehir Ekle", callback_data="cities_mode:add"),
                    InlineKeyboardButton(text="➖ Şehir Çıkar", callback_data="cities_mode:remove"),
                ]
            )
            city_buttons.append(
                [InlineKeyboardButton(text="🌍 Tüm İller (81 İl) Yap", callback_data="cities_quick:all")]
            )
        city_buttons.append([InlineKeyboardButton(text="❌ Vazgeç", callback_data="cancel:edit")])
        await query.edit_message_text(
            f"🗺️ *Şehir Tercihlerini Değiştir*\n\n"
            f"• Mevcut Tercih: *{curr_cities}*\n\n"
            "Tüm listeyi değiştirmek için il adlarını virgülle ayırarak yazın (Örn: *Ankara, İzmir* veya *Tümü*).\n"
            "Mevcut şehirlerinize tek tek ekleme/çıkarma yapmak için aşağıdaki düğmeleri kullanabilirsiniz:",
            reply_markup=InlineKeyboardMarkup(city_buttons),
            parse_mode="Markdown",
        )
        return STATE_EDIT_CITIES_INPUT

    elif data == "edit:extras":
        return await show_extras_menu(query, profile)

    elif data == "edit:keywords":
        return await show_keywords_menu(query, profile.user_id)

    return STATE_DURUM_MENU


# ---------------- Education Level Change Handlers ----------------

async def edit_edu_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle education level change confirmation."""
    query = update.callback_query
    await query.answer()

    data = query.data or ""
    if data == "cf_educhg:yes":
        await query.edit_message_text(
            "🎓 Lütfen yeni eğitim düzeyinizi seçin:",
            reply_markup=get_education_level_keyboard(),
        )
        return STATE_EDIT_EDU_SELECT
    else:
        return await cancel_edit(update, context)


async def edit_edu_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle new education level choice during edit."""
    query = update.callback_query
    await query.answer()

    data = query.data or ""
    level_key = data.replace("edu:", "")
    draft = context.user_data.setdefault("edit_draft", {})
    draft["new_education_level"] = level_key
    edu_name = EDUCATION_LEVELS.get(level_key, level_key)

    if level_key == "ortaogretim":
        await query.edit_message_text(
            f"✅ *Yeni Düzey:* {edu_name}\n\nLütfen lise türünüzü seçin:",
            reply_markup=get_high_school_type_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_EDIT_HS_TYPE
    elif level_key in ("onlisans", "lisans"):
        await query.edit_message_text(
            f"✅ *Yeni Düzey:* {edu_name}\n\n"
            f"📚 Lütfen mezun olduğunuz {edu_name} bölüm/program adını yazın:",
            reply_markup=get_cancel_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_EDIT_PROG_INPUT
    else:
        await query.edit_message_text(
            f"✅ *Yeni Düzey:* {edu_name}\n\n"
            "🎓 Lütfen tamamladığınız yüksek lisans/doktora program adını yazın:",
            reply_markup=get_cancel_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_EDIT_GRADUATE_INPUT


# ---------------- High School & Vocational Handlers ----------------

async def edit_hs_type_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle high school type selection in edit mode."""
    query = update.callback_query
    await query.answer()

    data = query.data or ""
    hs_type = data.replace("hs:", "")
    user_id = update.effective_user.id
    draft = context.user_data.setdefault("edit_draft", {})
    profile: Profile = context.user_data.get("current_profile")

    if hs_type == "duz":
        # Atomically apply new edu level and programs, keep other profile fields intact!
        profile.education_level = draft.get("new_education_level", "ortaogretim")
        profile.high_school_type = "duz"
        profile.programs = [UserProgram(user_id=user_id, program_name="Düz Lise")]
        profile.qualification_codes = [
            UserQualificationCode(user_id=user_id, code="2001", source_type="general_2001_3001_4001")
        ]
        UserRepository().save_profile(profile)
        return await finalize_edit(update, context, "Eğitim düzeyi ve bölümünüz 'Düz Lise (2001)' olarak güncellendi.")
    else:
        draft["new_high_school_type"] = "meslek"
        await query.edit_message_text(
            "🛠️ Lütfen meslek lisesi alan veya dal adınızı yazın (Örn: *Bilişim Teknolojileri*):",
            reply_markup=get_cancel_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_EDIT_MESLEK_INPUT


async def edit_meslek_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle vocational input in edit mode."""
    term = (update.message.text or "").strip()
    if not term:
        await update.message.reply_text("Lütfen geçerli bir alan adı yazın:")
        return STATE_EDIT_MESLEK_INPUT

    q_repo = QualificationRepository()
    matches = q_repo.search_vocational_field(term)
    draft = context.user_data.setdefault("edit_draft", {})

    if not matches:
        await update.message.reply_text(
            f"❌ *'{term}'* için resmî kılavuzda bir alan/dal bulunamadı. Lütfen tekrar yazın:",
            reply_markup=get_cancel_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_EDIT_MESLEK_INPUT

    matched_codes = sorted({q.code for q in matches})
    draft["pending_meslek_codes"] = matched_codes
    draft["pending_meslek_term"] = term

    codes_preview = ", ".join(f"`{c}`" for c in matched_codes)
    await update.message.reply_text(
        f"🔍 *'{term}'* için şu nitelik kodları bulundu:\n• Kodlar: {codes_preview}\n\nOnaylıyor musunuz?",
        reply_markup=get_confirm_keyboard(confirm_data="cf_m_edit:yes", reject_data="cf_m_edit:no"),
        parse_mode="Markdown",
    )
    return STATE_EDIT_MESLEK_CONFIRM


async def edit_meslek_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle vocational confirmation in edit mode."""
    query = update.callback_query
    await query.answer()

    data = query.data or ""
    if data == "cf_m_edit:no":
        await query.edit_message_text("Lütfen alan veya dal adınızı tekrar yazın:")
        return STATE_EDIT_MESLEK_INPUT

    user_id = update.effective_user.id
    draft = context.user_data.setdefault("edit_draft", {})
    profile: Profile = context.user_data.get("current_profile")

    term = draft.get("pending_meslek_term", "Meslek Lisesi")
    codes = draft.get("pending_meslek_codes", [])

    if "new_education_level" in draft:
        profile.education_level = draft["new_education_level"]
    profile.high_school_type = "meslek"
    profile.programs = [UserProgram(user_id=user_id, program_name=term)]

    q_codes = [UserQualificationCode(user_id=user_id, code=c, source_type="high_school") for c in codes]
    q_codes.append(UserQualificationCode(user_id=user_id, code="2001", source_type="general_2001_3001_4001"))
    profile.qualification_codes = q_codes

    UserRepository().save_profile(profile)
    return await finalize_edit(update, context, f"Meslek lisesi alanınız '{term}' ({', '.join(codes)}) olarak güncellendi.")


# ---------------- Degree Program Edit Handlers ----------------

async def edit_prog_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle degree program input in edit mode."""
    raw_text = (update.message.text or "").strip()
    if not raw_text:
        await update.message.reply_text("Lütfen geçerli bir bölüm adı yazın:")
        return STATE_EDIT_PROG_INPUT

    draft = context.user_data.setdefault("edit_draft", {})
    profile: Profile = context.user_data.get("current_profile")
    level = draft.get("new_education_level", profile.education_level)

    q_repo = QualificationRepository()
    raw_tokens = [t.strip() for t in raw_text.replace(";", ",").split(",") if t.strip()]

    if len(raw_tokens) == 1:
        prog_term = raw_tokens[0]
        results = q_repo.search_programs(level, prog_term)

        if not results:
            suggestions = q_repo.suggest_similar_programs(level, prog_term, limit=4)
            draft["pending_prog_term"] = prog_term
            if suggestions:
                options = [(s, f"sug_edit:{i}") for i, s in enumerate(suggestions)]
                context.user_data["cached_suggestions"] = suggestions
                extra = [("🔄 Tekrar Yaz", "p_edit:retry"), ("⏭️ Kodu Bilmiyorum, Boş Geç", "p_edit:skip")]
                await update.message.reply_text(
                    f"❌ *'{prog_term}'* adıyla tam eşleşen program bulunamadı.\n\nBenzer öneriler:",
                    reply_markup=get_selection_keyboard(options, extra_buttons=extra),
                    parse_mode="Markdown",
                )
            else:
                extra = [("🔄 Tekrar Yaz", "p_edit:retry"), ("⏭️ Kodu Bilmiyorum, Boş Geç", "p_edit:skip")]
                await update.message.reply_text(
                    f"❌ *'{prog_term}'* adıyla resmî tabloda eşleşen program bulunamadı.",
                    reply_markup=get_selection_keyboard([], extra_buttons=extra),
                    parse_mode="Markdown",
                )
            return STATE_EDIT_PROG_SUGGESTION

        code_map: dict[str, list[str]] = {}
        for matched_p, c, _ in results:
            code_map.setdefault(c, []).append(matched_p)

        if len(code_map) == 1:
            code = list(code_map.keys())[0]
            matched_name = code_map[code][0]
            draft["pending_program_entry"] = (matched_name, code)
            await update.message.reply_text(
                f"✅ *{matched_name}* programı *{code}* nitelik koduna sahiptir.\n\nOnaylıyor musunuz?",
                reply_markup=get_confirm_keyboard(confirm_data="cf_p_edit:yes", reject_data="cf_p_edit:no"),
                parse_mode="Markdown",
            )
            return STATE_EDIT_PROG_CONFIRM
        else:
            draft["pending_prog_term"] = prog_term
            options = [(f"Kod: {c} ({', '.join(names[:2])})", f"code_edit:{c}") for c, names in list(code_map.items())[:8]]
            extra = [("🔄 Tekrar Yaz", "p_edit:retry"), ("⏭️ Kodu Bilmiyorum, Boş Geç", "p_edit:skip")]
            context.user_data["code_choice_map"] = {c: names[0] for c, names in code_map.items()}
            await update.message.reply_text(
                f"⚠️ *'{prog_term}'* birden fazla koda karşılık gelmektedir. Lütfen kodunuzu seçin:",
                reply_markup=get_selection_keyboard(options, extra_buttons=extra),
                parse_mode="Markdown",
            )
            return STATE_EDIT_PROG_SELECT_CODE
    else:
        # Multiple programs
        resolved_items: list[tuple[str, str]] = []
        unresolved_items: list[str] = []
        for token in raw_tokens:
            res = q_repo.search_programs(level, token)
            if res:
                matched_p, c, _ = res[0]
                resolved_items.append((matched_p, c))
            else:
                unresolved_items.append(token)

        summary_lines = [f"• *{p_name}* ➔ `{c}`" for p_name, c in resolved_items]
        summary_lines.extend(f"• *{u}* ➔ Kodsuz (boş geçilecek)" for u in unresolved_items)
        draft["pending_multi_programs"] = resolved_items
        draft["pending_multi_unresolved"] = unresolved_items

        await update.message.reply_text(
            "🔍 *Girilen Bölümlerin Eşleşme Özeti:*\n\n"
            + "\n".join(summary_lines)
            + "\n\nOnaylıyor musunuz?",
            reply_markup=get_confirm_keyboard(confirm_data="cf_p_edit:yes", reject_data="cf_p_edit:no"),
            parse_mode="Markdown",
        )
        return STATE_EDIT_PROG_CONFIRM


async def edit_prog_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle program confirmation in edit mode."""
    query = update.callback_query
    await query.answer()

    data = query.data or ""
    if data == "cf_p_edit:no":
        await query.edit_message_text("Lütfen bölüm adınızı tekrar yazın:")
        return STATE_EDIT_PROG_INPUT

    user_id = update.effective_user.id
    draft = context.user_data.setdefault("edit_draft", {})
    profile: Profile = context.user_data.get("current_profile")
    level = draft.get("new_education_level", profile.education_level)

    programs: list[UserProgram] = []
    codes: list[UserQualificationCode] = []

    if "pending_program_entry" in draft:
        prog_name, code = draft["pending_program_entry"]
        programs.append(UserProgram(user_id=user_id, program_name=prog_name, status="confirmed"))
        codes.append(UserQualificationCode(user_id=user_id, code=code, source_type="program"))
    elif "pending_multi_programs" in draft:
        for prog_name, code in draft["pending_multi_programs"]:
            programs.append(UserProgram(user_id=user_id, program_name=prog_name, status="confirmed"))
            codes.append(UserQualificationCode(user_id=user_id, code=code, source_type="program"))
        for unres_name in draft.get("pending_multi_unresolved", []):
            programs.append(UserProgram(user_id=user_id, program_name=unres_name, status="unresolved"))

    gen_code = "3001" if level == "onlisans" else "4001"
    codes.append(UserQualificationCode(user_id=user_id, code=gen_code, source_type="general_2001_3001_4001"))

    if "new_education_level" in draft:
        profile.education_level = draft["new_education_level"]
        profile.high_school_type = None

    profile.programs = programs
    profile.qualification_codes = codes

    UserRepository().save_profile(profile)
    p_names = ", ".join(p.program_name for p in programs)
    return await finalize_edit(update, context, f"Bölümünüz '{p_names}' olarak güncellendi.")


async def edit_prog_select_code(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle code selection in edit mode."""
    query = update.callback_query
    await query.answer()
    data = query.data or ""

    user_id = update.effective_user.id
    draft = context.user_data.setdefault("edit_draft", {})
    profile: Profile = context.user_data.get("current_profile")
    level = draft.get("new_education_level", profile.education_level)

    if data.startswith("code_edit:"):
        code = data.replace("code_edit:", "")
        choice_map = context.user_data.get("code_choice_map", {})
        prog_name = choice_map.get(code, draft.get("pending_prog_term", "Bölüm"))

        programs = [UserProgram(user_id=user_id, program_name=prog_name, status="confirmed")]
        codes = [UserQualificationCode(user_id=user_id, code=code, source_type="program")]
        gen_code = "3001" if level == "onlisans" else "4001"
        codes.append(UserQualificationCode(user_id=user_id, code=gen_code, source_type="general_2001_3001_4001"))

        if "new_education_level" in draft:
            profile.education_level = draft["new_education_level"]
            profile.high_school_type = None

        profile.programs = programs
        profile.qualification_codes = codes
        UserRepository().save_profile(profile)
        return await finalize_edit(update, context, f"Bölüm ve nitelik kodunuz '{prog_name} ({code})' olarak güncellendi.")

    elif data == "p_edit:skip":
        prog_name = draft.get("pending_prog_term", "Bölüm")
        programs = [UserProgram(user_id=user_id, program_name=prog_name, status="unresolved")]
        gen_code = "3001" if level == "onlisans" else "4001"
        codes = [UserQualificationCode(user_id=user_id, code=gen_code, source_type="general_2001_3001_4001")]

        if "new_education_level" in draft:
            profile.education_level = draft["new_education_level"]
            profile.high_school_type = None

        profile.programs = programs
        profile.qualification_codes = codes
        UserRepository().save_profile(profile)
        return await finalize_edit(update, context, f"Bölümünüz '{prog_name}' (kodsuz) olarak kaydedildi.")

    else:
        await query.edit_message_text("Lütfen bölüm adınızı tekrar yazın:")
        return STATE_EDIT_PROG_INPUT


async def edit_prog_suggestion(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle suggestion click in edit mode."""
    query = update.callback_query
    await query.answer()
    data = query.data or ""

    draft = context.user_data.setdefault("edit_draft", {})
    profile: Profile = context.user_data.get("current_profile")
    level = draft.get("new_education_level", profile.education_level)

    if data.startswith("sug_edit:"):
        idx = int(data.replace("sug_edit:", ""))
        suggestions = context.user_data.get("cached_suggestions", [])
        chosen_prog = suggestions[idx] if idx < len(suggestions) else draft.get("pending_prog_term", "")

        q_repo = QualificationRepository()
        results = q_repo.search_programs(level, chosen_prog)
        if results:
            matched_name, code, _ = results[0]
            draft["pending_program_entry"] = (matched_name, code)
            await query.edit_message_text(
                f"✅ *{matched_name}* programı *{code}* nitelik koduna sahiptir.\n\nOnaylıyor musunuz?",
                reply_markup=get_confirm_keyboard(confirm_data="cf_p_edit:yes", reject_data="cf_p_edit:no"),
                parse_mode="Markdown",
            )
            return STATE_EDIT_PROG_CONFIRM
        else:
            user_id = update.effective_user.id
            programs = [UserProgram(user_id=user_id, program_name=chosen_prog, status="unresolved")]
            gen_code = "3001" if level == "onlisans" else "4001"
            codes = [UserQualificationCode(user_id=user_id, code=gen_code, source_type="general_2001_3001_4001")]

            if "new_education_level" in draft:
                profile.education_level = draft["new_education_level"]
                profile.high_school_type = None

            profile.programs = programs
            profile.qualification_codes = codes
            UserRepository().save_profile(profile)
            return await finalize_edit(update, context, f"Bölümünüz '{chosen_prog}' olarak kaydedildi.")

    elif data == "p_edit:skip":
        user_id = update.effective_user.id
        prog_name = draft.get("pending_prog_term", "Bölüm")
        programs = [UserProgram(user_id=user_id, program_name=prog_name, status="unresolved")]
        gen_code = "3001" if level == "onlisans" else "4001"
        codes = [UserQualificationCode(user_id=user_id, code=gen_code, source_type="general_2001_3001_4001")]

        if "new_education_level" in draft:
            profile.education_level = draft["new_education_level"]
            profile.high_school_type = None

        profile.programs = programs
        profile.qualification_codes = codes
        UserRepository().save_profile(profile)
        return await finalize_edit(update, context, f"Bölümünüz '{prog_name}' (kodsuz) olarak kaydedildi.")

    else:
        await query.edit_message_text("Lütfen bölüm adınızı tekrar yazın:")
        return STATE_EDIT_PROG_INPUT


async def edit_graduate_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle graduate program text input in edit mode."""
    term = (update.message.text or "").strip()
    if not term:
        await update.message.reply_text("Lütfen geçerli bir program adı yazın:")
        return STATE_EDIT_GRADUATE_INPUT

    user_id = update.effective_user.id
    draft = context.user_data.setdefault("edit_draft", {})
    profile: Profile = context.user_data.get("current_profile")

    if "new_education_level" in draft:
        profile.education_level = draft["new_education_level"]
        profile.high_school_type = None

    profile.programs = [UserProgram(user_id=user_id, program_name=term, status="unresolved")]
    profile.qualification_codes = []

    UserRepository().save_profile(profile)
    return await finalize_edit(update, context, f"Programınız '{term}' olarak kaydedildi.")


# ---------------- Multi-Record KPSS Management Handlers ----------------

async def show_kpss_menu(query_or_msg, profile: Profile) -> int:
    """Display current KPSS records with options to add, edit, delete, or clear all."""
    lines = ["📅 *KPSS Sınav Kayıtları Yönetimi*\n"]
    if profile.kpss_records:
        lines.append("Mevcut Kayıtlarınız:")
        for idx, rec in enumerate(profile.kpss_records, 1):
            score_str = f"{rec.kpss_score:.2f}" if rec.kpss_score is not None else "Puansız"
            type_str = f" {rec.kpss_type}" if rec.kpss_type else " (Türü Belirtilmemiş)"
            lines.append(f"{idx}. *{rec.kpss_year}{type_str}* — Puan: {score_str}")
    else:
        lines.append("Kayıtlı KPSS sınav bilginiz bulunmamaktadır.")
    lines.append("\nYapmak istediğiniz işlemi seçin:")
    msg = "\n".join(lines)
    keyboard = get_durum_kpss_menu_keyboard(has_records=bool(profile.kpss_records))
    if hasattr(query_or_msg, "edit_message_text"):
        await query_or_msg.edit_message_text(msg, reply_markup=keyboard, parse_mode="Markdown")
    else:
        await query_or_msg.reply_text(msg, reply_markup=keyboard, parse_mode="Markdown")
    return STATE_EDIT_KPSS_MENU


async def edit_kpss_menu_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle choice inside the KPSS management menu."""
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    profile: Profile = context.user_data.get("current_profile")
    draft = context.user_data.setdefault("edit_draft", {})

    if data == "kpss_action:add":
        draft["kpss_op"] = "add"
        curr_year = get_max_kpss_year()
        await query.edit_message_text(
            f"📅 *Yeni KPSS Sınav Yılı Ekle*\n\n"
            f"Lütfen 4 haneli sınav yılınızı yazın ({MIN_KPSS_YEAR} - {curr_year}):",
            reply_markup=get_cancel_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_EDIT_KPSS_YEAR

    elif data == "kpss_action:edit_list":
        draft["kpss_op"] = "edit"
        options = []
        for idx, rec in enumerate(profile.kpss_records):
            score_str = f"{rec.kpss_score:.2f}" if rec.kpss_score is not None else "Puansız"
            type_str = f" {rec.kpss_type}" if rec.kpss_type else ""
            options.append((f"{rec.kpss_year}{type_str} ({score_str})", f"kpss_sel:{idx}"))
        await query.edit_message_text(
            "✏️ *Düzenlemek İstediğiniz KPSS Kaydını Seçin:*",
            reply_markup=get_selection_keyboard(options, extra_buttons=[("❌ Vazgeç", "cancel:edit")]),
            parse_mode="Markdown",
        )
        return STATE_EDIT_KPSS_SELECT_RECORD

    elif data == "kpss_action:delete_list":
        draft["kpss_op"] = "delete"
        options = []
        for idx, rec in enumerate(profile.kpss_records):
            score_str = f"{rec.kpss_score:.2f}" if rec.kpss_score is not None else "Puansız"
            type_str = f" {rec.kpss_type}" if rec.kpss_type else ""
            options.append((f"🗑️ {rec.kpss_year}{type_str} ({score_str})", f"kpss_sel:{idx}"))
        await query.edit_message_text(
            "🗑️ *Silmek İstediğiniz KPSS Kaydını Seçin:*",
            reply_markup=get_selection_keyboard(options, extra_buttons=[("❌ Vazgeç", "cancel:edit")]),
            parse_mode="Markdown",
        )
        return STATE_EDIT_KPSS_SELECT_RECORD

    elif data == "kpss_action:clear_all":
        profile.kpss_records = []
        profile.kpss_year = None
        profile.kpss_score = None
        UserRepository().clear_kpss_records(profile.user_id)
        return await finalize_edit(update, context, "Tüm KPSS sınav kayıtlarınız kaldırıldı.")

    return await cancel_edit(update, context)


async def edit_kpss_select_record(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle selection of a specific KPSS record to edit or delete."""
    query = update.callback_query
    await query.answer()
    data = query.data or ""

    if data == "cancel:edit":
        return await cancel_edit(update, context)

    profile: Profile = context.user_data.get("current_profile")
    draft = context.user_data.setdefault("edit_draft", {})
    idx = int(data.replace("kpss_sel:", ""))

    if draft.get("kpss_op") == "delete":
        if idx < len(profile.kpss_records):
            removed = profile.kpss_records.pop(idx)
            UserRepository().save_profile(profile)
            return await finalize_edit(
                update, context, f"KPSS kaydı ({removed.kpss_year} {removed.kpss_type or ''}) başarıyla silindi."
            )
        return await cancel_edit(update, context)
    else:  # edit -> ask WHICH field of this KPSS record to edit
        if idx >= len(profile.kpss_records):
            return await cancel_edit(update, context)
        draft["editing_kpss_idx"] = idx
        draft["kpss_edit_field"] = None
        curr_rec = profile.kpss_records[idx]
        type_str = curr_rec.kpss_type or "Belirtilmemiş"
        score_str = f"{curr_rec.kpss_score:.2f}" if curr_rec.kpss_score is not None else "Puansız"
        keyboard = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton(f"📅 Sadece Yılı Değiştir ({curr_rec.kpss_year})", callback_data="kpss_field:year")],
                [InlineKeyboardButton(f"🏷️ Sadece Puan Türünü Değiştir ({type_str})", callback_data="kpss_field:type")],
                [InlineKeyboardButton(f"📊 Sadece Puanı Değiştir ({score_str})", callback_data="kpss_field:score")],
                [InlineKeyboardButton("🔄 Tümünü Sırayla Güncelle", callback_data="kpss_field:all")],
                [InlineKeyboardButton("❌ Vazgeç", callback_data="cancel:edit")],
            ]
        )
        await query.edit_message_text(
            f"✏️ *KPSS Kaydı Düzenleme*\n\n"
            f"• Seçilen Kayıt: *{curr_rec.kpss_year} {type_str} — {score_str}*\n\n"
            "Yalnızca değiştirmek istediğiniz alanı seçin:",
            reply_markup=keyboard,
            parse_mode="Markdown",
        )
        return STATE_EDIT_KPSS_FIELD_MENU


async def edit_kpss_field_choice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle single-field vs full-record KPSS edit selection."""
    query = update.callback_query
    await query.answer()
    data = query.data or ""

    if data == "cancel:edit":
        return await cancel_edit(update, context)

    profile: Profile = context.user_data.get("current_profile")
    draft = context.user_data.setdefault("edit_draft", {})
    idx = draft.get("editing_kpss_idx", 0)
    if not profile or idx >= len(profile.kpss_records):
        return await cancel_edit(update, context)

    curr_rec = profile.kpss_records[idx]
    curr_year = get_max_kpss_year()
    field_key = data.replace("kpss_field:", "")
    draft["kpss_edit_field"] = field_key

    if field_key in ("year", "all"):
        kb_rows = []
        if field_key == "all":
            kb_rows.append([InlineKeyboardButton(f"⏭️ Mevcut Yılı Koru ({curr_rec.kpss_year})", callback_data="keep:kpss_year")])
        kb_rows.append([InlineKeyboardButton("❌ Vazgeç", callback_data="cancel:edit")])
        await query.edit_message_text(
            f"📅 *KPSS Sınav Yılı Güncelleme*\n\n"
            f"Mevcut Yıl: *{curr_rec.kpss_year}*\n"
            f"Lütfen yeni 4 haneli sınav yılını yazın (Örn: *{curr_year}*, geçerli aralık: {MIN_KPSS_YEAR} - {curr_year}):",
            reply_markup=InlineKeyboardMarkup(kb_rows),
            parse_mode="Markdown",
        )
        return STATE_EDIT_KPSS_YEAR

    if field_key == "type":
        type_str = curr_rec.kpss_type or "Belirtilmemiş"
        await query.edit_message_text(
            f"🏷️ *KPSS Puan Türü Güncelleme*\n\n"
            f"• Mevcut Puan Türü: *{type_str}*\n\n"
            f"{KPSS_TYPE_GUIDE_TEXT}",
            reply_markup=get_kpss_type_keyboard(education_level=profile.education_level, show_cancel=True),
            parse_mode="Markdown",
        )
        return STATE_EDIT_KPSS_TYPE

    if field_key == "score":
        score_str = f"{curr_rec.kpss_score:.2f}" if curr_rec.kpss_score is not None else "Puansız"
        keyboard = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("⏭️ Puansız Kaydet / Kaldır", callback_data="skip:score")],
                [InlineKeyboardButton("❌ Vazgeç", callback_data="cancel:edit")],
            ]
        )
        await query.edit_message_text(
            f"📊 *KPSS Puanı Güncelleme*\n\n"
            f"Kayıt: *{curr_rec.kpss_year} {curr_rec.kpss_type or ''}* | Mevcut Puan: *{score_str}*\n"
            "Lütfen yeni puanınızı yazın (Örn: *82.54*):",
            reply_markup=keyboard,
            parse_mode="Markdown",
        )
        return STATE_EDIT_KPSS_SCORE

    return await cancel_edit(update, context)


async def edit_kpss_year_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle KPSS exam year text input in edit mode."""
    profile: Profile = context.user_data.get("current_profile")
    draft = context.user_data.setdefault("edit_draft", {})

    if update.callback_query:
        query = update.callback_query
        await query.answer()
        data = query.data or ""
        if data in ("clear:kpss_year", "clear:kpss"):
            profile.kpss_records = []
            UserRepository().clear_kpss_records(profile.user_id)
            return await finalize_edit(update, context, "KPSS kayıtları kaldırıldı.")
        if data == "keep:kpss_year" and draft.get("kpss_op") == "edit":
            idx = draft.get("editing_kpss_idx", 0)
            if profile and idx < len(profile.kpss_records):
                curr_rec = profile.kpss_records[idx]
                draft["kpss_input_year"] = curr_rec.kpss_year
                await query.edit_message_text(
                    f"✅ Sınav Yılı korundu: *{curr_rec.kpss_year}*\n\n"
                    f"{KPSS_TYPE_GUIDE_TEXT}",
                    reply_markup=get_kpss_type_keyboard(
                        education_level=profile.education_level,
                        keep_type=curr_rec.kpss_type,
                        show_cancel=True,
                    ),
                    parse_mode="Markdown",
                )
                return STATE_EDIT_KPSS_TYPE
        return await cancel_edit(update, context)

    raw = (update.message.text or "").strip()
    curr_year = get_max_kpss_year()
    try:
        year = int(raw)
    except ValueError:
        await update.message.reply_text(
            f"⚠️ Lütfen 4 haneli tam sayı bir yıl girin ({MIN_KPSS_YEAR} - {curr_year}):",
            reply_markup=get_cancel_keyboard(),
        )
        return STATE_EDIT_KPSS_YEAR

    if not validate_kpss_year(year):
        await update.message.reply_text(
            f"⚠️ Geçersiz KPSS yılı! {MIN_KPSS_YEAR} ile {curr_year} arasında olmalıdır. Tekrar deneyin:",
            reply_markup=get_cancel_keyboard(),
        )
        return STATE_EDIT_KPSS_YEAR

    # Single-field year update: save immediately without re-asking type & score!
    if draft.get("kpss_op") == "edit" and draft.get("kpss_edit_field") == "year":
        idx = draft.get("editing_kpss_idx", 0)
        if profile and idx < len(profile.kpss_records):
            profile.kpss_records[idx].kpss_year = year
            if idx == 0:
                profile.kpss_year = year
            UserRepository().save_profile(profile)
            return await finalize_edit(update, context, f"KPSS sınav yılı {year} olarak güncellendi.")

    draft["kpss_input_year"] = year

    keep_t = None
    if draft.get("kpss_op") == "edit":
        idx = draft.get("editing_kpss_idx", 0)
        if profile and idx < len(profile.kpss_records) and profile.kpss_records[idx].kpss_type:
            keep_t = profile.kpss_records[idx].kpss_type

    await update.message.reply_text(
        f"✅ Sınav Yılı: *{year}*\n\n"
        f"{KPSS_TYPE_GUIDE_TEXT}",
        reply_markup=get_kpss_type_keyboard(
            education_level=profile.education_level if profile else None,
            keep_type=keep_t,
            show_cancel=True,
        ),
        parse_mode="Markdown",
    )
    return STATE_EDIT_KPSS_TYPE


async def edit_kpss_type_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle KPSS score type input (via one-tap button or text) in edit mode."""
    profile: Profile = context.user_data.get("current_profile")
    draft = context.user_data.setdefault("edit_draft", {})
    raw: str | None = None

    if update.callback_query:
        query = update.callback_query
        await query.answer()
        data = query.data or ""
        if data == "keep:kpss_type" and draft.get("kpss_op") == "edit":
            idx = draft.get("editing_kpss_idx", 0)
            if profile and idx < len(profile.kpss_records) and profile.kpss_records[idx].kpss_type:
                curr_rec = profile.kpss_records[idx]
                draft["kpss_input_type"] = curr_rec.kpss_type
                year = draft.get("kpss_input_year", curr_rec.kpss_year)
                kb_rows = []
                if curr_rec.kpss_score is not None:
                    kb_rows.append(
                        [
                            InlineKeyboardButton(
                                f"⏭️ Mevcut Puanı Koru ({curr_rec.kpss_score:.2f})",
                                callback_data="keep:kpss_score",
                            )
                        ]
                    )
                kb_rows.append([InlineKeyboardButton("⏭️ Puansız Kaydet / Atla", callback_data="skip:score")])
                kb_rows.append([InlineKeyboardButton("❌ Vazgeç", callback_data="cancel:edit")])
                await query.edit_message_text(
                    f"✅ Puan Türü korundu: *{curr_rec.kpss_type}*\n\n"
                    f"📊 *KPSS Puanı*\n"
                    f"Lütfen *{year} {curr_rec.kpss_type}* puanınızı yazın (Örn: *82.5*):",
                    reply_markup=InlineKeyboardMarkup(kb_rows),
                    parse_mode="Markdown",
                )
                return STATE_EDIT_KPSS_SCORE
        if data.startswith("kpss_type_pick:"):
            raw = data.replace("kpss_type_pick:", "").strip().upper()
            send_fn = query.edit_message_text
        else:
            return await cancel_edit(update, context)
    else:
        raw = (update.message.text or "").strip().upper()
        send_fn = update.message.reply_text

    if not validate_kpss_type(raw):
        await send_fn(
            "⚠️ Geçersiz KPSS puan türü! Lütfen 'P' ve ardından rakam şeklinde girin veya aşağıdan seçin:\n\n"
            f"{KPSS_TYPE_GUIDE_TEXT}",
            reply_markup=get_kpss_type_keyboard(
                education_level=profile.education_level if profile else None,
                show_cancel=True,
            ),
            parse_mode="Markdown",
        )
        return STATE_EDIT_KPSS_TYPE

    # Single-field type update: save immediately without re-asking year & score!
    if draft.get("kpss_op") == "edit" and draft.get("kpss_edit_field") == "type":
        idx = draft.get("editing_kpss_idx", 0)
        if profile and idx < len(profile.kpss_records):
            profile.kpss_records[idx].kpss_type = raw
            UserRepository().save_profile(profile)
            return await finalize_edit(update, context, f"KPSS puan türü {raw} olarak güncellendi.")

    draft["kpss_input_type"] = raw
    year = draft.get("kpss_input_year")

    kb_rows = []
    if draft.get("kpss_op") == "edit":
        idx = draft.get("editing_kpss_idx", 0)
        if profile and idx < len(profile.kpss_records) and profile.kpss_records[idx].kpss_score is not None:
            cur_s = profile.kpss_records[idx].kpss_score
            kb_rows.append([InlineKeyboardButton(f"⏭️ Mevcut Puanı Koru ({cur_s:.2f})", callback_data="keep:kpss_score")])
    kb_rows.append([InlineKeyboardButton("⏭️ Puansız Kaydet / Atla", callback_data="skip:score")])
    kb_rows.append([InlineKeyboardButton("❌ Vazgeç", callback_data="cancel:edit")])

    await send_fn(
        f"✅ Puan Türü: *{raw}*\n\n"
        f"📊 *KPSS Puanı*\n"
        f"Lütfen *{year} {raw}* puanınızı yazın (Örn: *82.5* veya düğmeye tıklayarak atlayın):",
        reply_markup=InlineKeyboardMarkup(kb_rows),
        parse_mode="Markdown",
    )
    return STATE_EDIT_KPSS_SCORE


async def edit_kpss_score_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle KPSS score input in edit mode."""
    profile: Profile = context.user_data.get("current_profile")
    draft = context.user_data.setdefault("edit_draft", {})
    score: float | None = None

    if update.callback_query:
        query = update.callback_query
        await query.answer()
        data = query.data or ""
        if data == "cancel:edit":
            return await cancel_edit(update, context)
        elif data == "keep:kpss_score" and draft.get("kpss_op") == "edit":
            idx = draft.get("editing_kpss_idx", 0)
            if profile and idx < len(profile.kpss_records):
                score = profile.kpss_records[idx].kpss_score
        elif data in ("clear:kpss_score", "skip:score"):
            score = None
    else:
        raw = (update.message.text or "").strip().replace(",", ".")
        try:
            val = float(raw)
            if not (0.0 <= val <= 100.0):
                await update.message.reply_text(
                    "⚠️ KPSS puanı 0 ile 100 arasında olmalıdır:",
                    reply_markup=get_skip_keyboard(skip_data="skip:score", text="⏭️ Puansız Kaydet / Atla"),
                )
                return STATE_EDIT_KPSS_SCORE
            score = round(val, 2)
        except ValueError:
            await update.message.reply_text(
                "⚠️ Geçersiz puan formatı! Örnek: *85.5* veya düğmeye tıklayarak atlayabilirsiniz:",
                reply_markup=get_skip_keyboard(skip_data="skip:score", text="⏭️ Puansız Kaydet / Atla"),
                parse_mode="Markdown",
            )
            return STATE_EDIT_KPSS_SCORE

    if draft.get("kpss_op") == "edit":
        idx = draft.get("editing_kpss_idx", 0)
        if idx < len(profile.kpss_records):
            if draft.get("kpss_edit_field") == "score":
                profile.kpss_records[idx].kpss_score = score
                if idx == 0:
                    profile.kpss_score = score
                UserRepository().save_profile(profile)
                score_label = f"{score:.2f}" if score is not None else "Puansız"
                return await finalize_edit(update, context, f"KPSS puanınız {score_label} olarak güncellendi.")
            profile.kpss_records[idx].kpss_year = draft.get("kpss_input_year", profile.kpss_records[idx].kpss_year)
            profile.kpss_records[idx].kpss_type = draft.get("kpss_input_type", profile.kpss_records[idx].kpss_type)
            profile.kpss_records[idx].kpss_score = score
            if idx == 0:
                profile.kpss_year = profile.kpss_records[idx].kpss_year
                profile.kpss_score = score
            UserRepository().save_profile(profile)
            return await finalize_edit(update, context, "KPSS sınav kaydınız başarıyla güncellendi.")
    else:
        new_rec = UserKPSS(
            user_id=profile.user_id,
            kpss_year=draft["kpss_input_year"],
            kpss_type=draft["kpss_input_type"],
            kpss_score=score,
        )
        profile.kpss_records.append(new_rec)
        UserRepository().save_profile(profile)
        return await finalize_edit(update, context, "Yeni KPSS sınav kaydınız başarıyla eklendi.")

    return await cancel_edit(update, context)


# ---------------- Allow General Edit Handlers ----------------

async def edit_allow_gen_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle allow_general decision in edit mode."""
    query = update.callback_query
    await query.answer()
    data = query.data or ""

    if data == "cancel:edit":
        return await cancel_edit(update, context)

    profile: Profile = context.user_data.get("current_profile")
    allow_gen = data == "gen_edit:yes"
    profile.allow_general = allow_gen
    UserRepository().save_profile(profile)

    ans_str = "Evet (Genel ilanlar dahil)" if allow_gen else "Hayır (Yalnızca alana özel)"
    return await finalize_edit(update, context, f"Genel ilan izni '{ans_str}' olarak güncellendi.")


# ---------------- Cities Edit Handlers ----------------

async def edit_cities_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle quick city mode buttons (add/remove/all) without re-entering the full list."""
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    profile: Profile = context.user_data.get("current_profile")
    draft = context.user_data.setdefault("edit_draft", {})
    if not profile:
        return await cancel_edit(update, context)

    if data == "cities_quick:all":
        all_cities, _, _ = CityService().parse_and_validate("Tümü")
        profile.cities = [UserCity(user_id=profile.user_id, city_name=c, is_all=True) for c in all_cities]
        UserRepository().save_profile(profile)
        return await finalize_edit(update, context, "Şehir tercihleriniz Tümü (81 İl) olarak güncellendi.")

    if data == "cities_mode:add":
        draft["cities_mode"] = "add"
        curr = ", ".join(sorted(profile.city_names))
        await query.edit_message_text(
            f"➕ *Mevcut Şehirlere Ekle*\n\n"
            f"• Mevcut Şehirleriniz: *{curr}*\n\n"
            "Eklemek istediğiniz il veya illeri virgülle ayırarak yazın (Örn: *İzmir, Bursa*):",
            reply_markup=get_cancel_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_EDIT_CITIES_INPUT

    if data == "cities_mode:remove":
        draft["cities_mode"] = "remove"
        curr = ", ".join(sorted(profile.city_names))
        await query.edit_message_text(
            f"➖ *Mevcut Şehirlerden Çıkar*\n\n"
            f"• Mevcut Şehirleriniz: *{curr}*\n\n"
            "Çıkarmak istediğiniz il veya illeri virgülle ayırarak yazın:",
            reply_markup=get_cancel_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_EDIT_CITIES_INPUT

    return await cancel_edit(update, context)


async def edit_cities_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle city preferences text input in edit mode (replace, add, or remove)."""
    raw_text = (update.message.text or "").strip()
    if not raw_text:
        await update.message.reply_text("Lütfen en az bir şehir adı veya 'Tümü' yazın:")
        return STATE_EDIT_CITIES_INPUT

    city_service = CityService()
    valid_cities, invalid_tokens, is_all = city_service.parse_and_validate(raw_text)

    if invalid_tokens:
        inv_str = ", ".join(f"'{t}'" for t in invalid_tokens)
        await update.message.reply_text(
            f"⚠️ Şu şehir adları tanınamadı: {inv_str}\n\nLütfen tekrar yazın:",
            reply_markup=get_cancel_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_EDIT_CITIES_INPUT

    if not valid_cities and not is_all:
        await update.message.reply_text("Lütfen geçerli bir il adı yazın:")
        return STATE_EDIT_CITIES_INPUT

    draft = context.user_data.setdefault("edit_draft", {})
    profile: Profile | None = context.user_data.get("current_profile")
    mode = draft.get("cities_mode", "replace")

    if mode == "add" and profile and not profile.has_all_cities and not is_all:
        merged = sorted(set(profile.city_names) | set(valid_cities))
        valid_cities = merged
        is_all = len(merged) >= 81
    elif mode == "remove" and profile and not profile.has_all_cities and not is_all:
        remaining = sorted(set(profile.city_names) - set(valid_cities))
        if not remaining:
            await update.message.reply_text(
                "⚠️ En az 1 şehir tercihi kalmalıdır (veya *Tümü* yazabilirsiniz). Lütfen tekrar deneyin:",
                reply_markup=get_cancel_keyboard(),
                parse_mode="Markdown",
            )
            return STATE_EDIT_CITIES_INPUT
        valid_cities = remaining
        is_all = False

    draft["pending_cities"] = valid_cities
    draft["pending_is_all"] = is_all

    cities_summary = "*Tümü (81 İlin Tamamı)*" if is_all else ", ".join(valid_cities[:15]) + ("..." if len(valid_cities) > 15 else "")
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(text="✅ Onayla", callback_data="cf_city_edit:yes"),
                InlineKeyboardButton(text="❌ Yeniden Gir", callback_data="cf_city_edit:no"),
            ],
            [InlineKeyboardButton(text="🔙 Vazgeç", callback_data="cancel:edit")],
        ]
    )
    await update.message.reply_text(
        f"📍 *Yeni Şehir Tercihleri ({len(valid_cities)} İl):*\n{cities_summary}\n\nOnaylıyor musunuz?",
        reply_markup=keyboard,
        parse_mode="Markdown",
    )
    return STATE_EDIT_CITIES_CONFIRM


async def edit_cities_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle city preferences confirmation in edit mode."""
    query = update.callback_query
    await query.answer()
    data = query.data or ""

    if data == "cf_city_edit:no":
        await query.edit_message_text(
            "Lütfen şehir tercihlerinizi tekrar yazın (Örn: *Ankara, İzmir* veya *Tümü*):",
            reply_markup=get_cancel_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_EDIT_CITIES_INPUT

    if data == "cancel:edit":
        return await cancel_edit(update, context)

    user_id = update.effective_user.id
    draft = context.user_data.get("edit_draft", {})
    profile: Profile = context.user_data.get("current_profile")

    pending_cities = draft.get("pending_cities", [])
    is_all = draft.get("pending_is_all", False)
    profile.cities = [UserCity(user_id=user_id, city_name=c, is_all=is_all) for c in pending_cities]

    UserRepository().save_profile(profile)
    summary = "Tümü (81 İl)" if is_all else ", ".join(pending_cities[:5])
    return await finalize_edit(update, context, f"Şehir tercihleriniz güncellendi: {summary}")


# ---------------- Optional Extra Profile Fields (Age / YDS / Driver License) ----------------

_CERT_MENU_OPTIONS: list[tuple[str, str]] = [
    ("ozel_guvenlik_silahli", "🛡️ Silahlı Özel Güvenlik (5188)"),
    ("ozel_guvenlik_silahsiz", "🛡️ Silahsız Özel Güvenlik (5188)"),
    ("meb_bilgisayar", "💻 MEB Bilgisayar / Daktilo"),
    ("src", "🚛 SRC / Psikoteknik"),
    ("avukatlik_ruhsati", "⚖️ Avukatlık Ruhsatnamesi"),
]


async def show_extras_menu(query_or_msg, profile: Profile) -> int:
    """Display all 11 DB-backed optional extra profile attributes menu."""
    if profile.birth_year is not None:
        age = datetime.date.today().year - int(profile.birth_year)
        age_str = f"{profile.birth_year} ({age} yaş)"
    else:
        age_str = "Belirtilmedi"

    if profile.has_yds is None:
        yds_str = "Belirtilmedi"
    elif profile.has_yds is False:
        yds_str = "Yok"
    elif profile.yds_score is not None:
        yds_str = f"{profile.yds_score:.1f}"
    else:
        yds_str = "Var"

    if profile.driver_licenses is None:
        dl_str = "Belirtilmedi"
    elif len(profile.driver_licenses) == 0:
        dl_str = "Yok"
    else:
        dl_str = ", ".join(profile.driver_licenses)

    gender_str = "Belirtilmedi" if not profile.gender else ("Erkek" if profile.gender == "erkek" else "Kadın")
    exp_str = "Belirtilmedi" if profile.experience_years is None else f"{profile.experience_years} yıl"
    shift_str = "Belirtilmedi" if profile.accepts_shift is None else ("Kabul" if profile.accepts_shift else "İstemiyor")
    travel_str = "Belirtilmedi" if profile.accepts_travel is None else ("Kabul" if profile.accepts_travel else "İstemiyor")
    mil_map = {"yapildi_muaf": "Yapıldı / Muaf", "tecilli": "Tecilli", "yapilmadi": "Yapılmadı"}
    mil_str = mil_map.get(profile.military_status or "", "Belirtilmedi")
    stu_str = "Belirtilmedi" if profile.is_formal_student is None else ("Evet" if profile.is_formal_student else "Hayır")
    hw_str = (
        f"{profile.height_cm or '-'} cm / {profile.weight_kg or '-'} kg"
        if (profile.height_cm or profile.weight_kg)
        else "Belirtilmedi"
    )
    if profile.certificates is None:
        cert_str = "Belirtilmedi"
    elif len(profile.certificates) == 0:
        cert_str = "Yok"
    else:
        cert_str = f"{len(profile.certificates)} belge"

    disabled_str = "Evet" if getattr(profile, "is_disabled", False) else "Hayır (Varsayılan)"
    ex_convict_str = "Evet" if getattr(profile, "is_ex_convict", False) else "Hayır (Varsayılan)"

    msg = (
        "🪪 *İsteğe Bağlı Ek Profil Bilgileri*\n\n"
        f"• *Doğum Yılı / Yaş:* {age_str}\n"
        f"• *YDS / YÖKDİL:* {yds_str}\n"
        f"• *Ehliyet:* {dl_str}\n"
        f"• *Cinsiyet:* {gender_str}\n"
        f"• *Mesleki Deneyim:* {exp_str}\n"
        f"• *Vardiya / Nöbet:* {shift_str}  |  *Seyahat / Arazi:* {travel_str}\n"
        f"• *Askerlik:* {mil_str}  |  *Örgün Öğrenci:* {stu_str}\n"
        f"• *Boy / Kilo:* {hw_str}\n"
        f"• *Özel Belgeler / Sertifikalar:* {cert_str}\n"
        f"• *Engelli Statüsü:* {disabled_str}  |  *Eski Hükümlü / TMY:* {ex_convict_str}\n\n"
        "Doldurduğunuz alanlara uymayan ilanlar otomatik elenir ve *💡 Yakın (… olsaydı başvurabilirdin)* filtresine ayrılır:"
    )
    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton("🎂 Yaş / Doğum Yılı", callback_data="extra:age"),
                InlineKeyboardButton("🌐 YDS / YÖKDİL", callback_data="extra:yds"),
            ],
            [
                InlineKeyboardButton("🚗 Ehliyet", callback_data="extra:license"),
                InlineKeyboardButton("👤 Cinsiyet", callback_data="extra:gender"),
            ],
            [
                InlineKeyboardButton("💼 Deneyim (Yıl)", callback_data="extra:experience"),
                InlineKeyboardButton("📜 Özel Belgeler", callback_data="extra:certs"),
            ],
            [
                InlineKeyboardButton("🌙 Vardiya / Nöbet", callback_data="extra:shift"),
                InlineKeyboardButton("✈️ Seyahat / Arazi", callback_data="extra:travel"),
            ],
            [
                InlineKeyboardButton("🎖️ Askerlik", callback_data="extra:military"),
                InlineKeyboardButton("🎓 Örgün Öğrenci", callback_data="extra:student"),
            ],
            [
                InlineKeyboardButton("♿ Engelli Statüsü", callback_data="extra:disabled"),
                InlineKeyboardButton("⚖️ Eski Hükümlü / TMY", callback_data="extra:ex_convict"),
            ],
            [InlineKeyboardButton("📏 Boy & Kilo (Güvenlik İlanları)", callback_data="extra:hw")],
            [InlineKeyboardButton("⬅️ Geri", callback_data="cancel:edit")],
        ]
    )
    if hasattr(query_or_msg, "edit_message_text"):
        await query_or_msg.edit_message_text(msg, reply_markup=keyboard, parse_mode="Markdown")
    else:
        await query_or_msg.reply_text(msg, reply_markup=keyboard, parse_mode="Markdown")
    return STATE_EDIT_EXTRAS_MENU


async def edit_extras_menu_choice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Dispatch choice inside extra profile fields menu."""
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    profile: Profile = context.user_data.get("current_profile")
    if not profile or data == "cancel:edit":
        return await cancel_edit(update, context)

    if data == "extra:age":
        curr = str(profile.birth_year) if profile.birth_year else "Belirtilmedi"
        await query.edit_message_text(
            f"🎂 *Doğum Yılı*\n\n"
            f"• Mevcut: *{curr}*\n\n"
            "4 haneli doğum yılınızı yazın (Örn: *1996*):",
            reply_markup=get_clear_or_cancel_keyboard("extra_age:clear"),
            parse_mode="Markdown",
        )
        return STATE_EDIT_BIRTH_YEAR

    if data == "extra:yds":
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("❌ YDS / YÖKDİL Puanım Yok", callback_data="extra_yds:none")],
                [InlineKeyboardButton("✏️ YDS / YÖKDİL Puanı Gir", callback_data="extra_yds:score")],
                [InlineKeyboardButton("🗑️ Belirtmek İstemiyorum", callback_data="extra_yds:clear")],
                [InlineKeyboardButton("⬅️ Vazgeç", callback_data="cancel:edit")],
            ]
        )
        await query.edit_message_text(
            "🌐 *YDS / YÖKDİL Durumu*\n\n"
            "*YDS Puanım Yok* seçerseniz YDS/YÖKDİL şartı arayan ilanlar doğrudan elenir ve *💡 Yakın* filtresine ayrılır.",
            reply_markup=kb,
            parse_mode="Markdown",
        )
        return STATE_EDIT_YDS_MENU

    if data == "extra:license":
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("❌ Ehliyetim Yok", callback_data="extra_dl:none")],
                [
                    InlineKeyboardButton("🚗 B Sınıfı", callback_data="extra_dl:B"),
                    InlineKeyboardButton("🏍️ B + A2", callback_data="extra_dl:B,A2"),
                ],
                [
                    InlineKeyboardButton("🚛 B + C/CE", callback_data="extra_dl:B,C,CE"),
                    InlineKeyboardButton("🚌 B + D/E", callback_data="extra_dl:B,D,E"),
                ],
                [InlineKeyboardButton("✏️ Diğer Sınıfları Yaz", callback_data="extra_dl:custom")],
                [InlineKeyboardButton("🗑️ Belirtmek İstemiyorum", callback_data="extra_dl:clear")],
                [InlineKeyboardButton("⬅️ Vazgeç", callback_data="cancel:edit")],
            ]
        )
        await query.edit_message_text(
            "🚗 *Sürücü Belgesi (Ehliyet)*\n\n"
            "*Ehliyetim Yok* seçerseniz sürücü belgesi / şoför ilanları otomatik olarak elenir ve *💡 Yakın* filtresine ayrılır.",
            reply_markup=kb,
            parse_mode="Markdown",
        )
        return STATE_EDIT_LICENSE_MENU

    if data == "extra:gender":
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("👨 Erkek", callback_data="exval:gender:erkek"),
                    InlineKeyboardButton("👩 Kadın", callback_data="exval:gender:kadin"),
                ],
                [InlineKeyboardButton("🗑️ Belirtmek İstemiyorum", callback_data="exval:gender:clear")],
                [InlineKeyboardButton("⬅️ Vazgeç", callback_data="cancel:edit")],
            ]
        )
        await query.edit_message_text(
            "👤 *Cinsiyet Bilgisi*\n\nBazı Koruma/Güvenlik ve Destek Personeli ilanları yalnızca belirli cinsiyete açık olmaktadır:",
            reply_markup=kb,
            parse_mode="Markdown",
        )
        return STATE_EDIT_EXTRA_CHOICE

    if data == "extra:experience":
        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("0 Yıl (Yeni)", callback_data="exval:exp:0"),
                    InlineKeyboardButton("1 Yıl", callback_data="exval:exp:1"),
                    InlineKeyboardButton("2 Yıl", callback_data="exval:exp:2"),
                ],
                [
                    InlineKeyboardButton("3 Yıl", callback_data="exval:exp:3"),
                    InlineKeyboardButton("5 Yıl", callback_data="exval:exp:5"),
                    InlineKeyboardButton("✏️ Elle Yaz", callback_data="exval:exp:custom"),
                ],
                [InlineKeyboardButton("🗑️ Belirtmek İstemiyorum", callback_data="exval:exp:clear")],
                [InlineKeyboardButton("⬅️ Vazgeç", callback_data="cancel:edit")],
            ]
        )
        await query.edit_message_text(
            "💼 *Mesleki Deneyim Süresi*\n\nAlanınızda toplam kaç yıllık resmi (SGK) deneyiminiz var?",
            reply_markup=kb,
            parse_mode="Markdown",
        )
        return STATE_EDIT_EXTRA_CHOICE

    if data == "extra:shift":
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ Vardiyalı / Nöbetli Çalışabilirim", callback_data="exval:shift:yes")],
                [InlineKeyboardButton("❌ Vardiya / Nöbet İstemiyorum", callback_data="exval:shift:no")],
                [InlineKeyboardButton("🗑️ Belirtmek İstemiyorum", callback_data="exval:shift:clear")],
                [InlineKeyboardButton("⬅️ Vazgeç", callback_data="cancel:edit")],
            ]
        )
        await query.edit_message_text(
            "🌙 *Vardiyalı / Nöbetli Çalışma Tercihi*\n\n"
            "*İstemiyorum* seçerseniz vardiyalı/nöbetli ilanlar otomatik elenir:",
            reply_markup=kb,
            parse_mode="Markdown",
        )
        return STATE_EDIT_EXTRA_CHOICE

    if data == "extra:travel":
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ Seyahat / Arazi Çalışabilirim", callback_data="exval:travel:yes")],
                [InlineKeyboardButton("❌ Seyahat / Arazi İstemiyorum", callback_data="exval:travel:no")],
                [InlineKeyboardButton("🗑️ Belirtmek İstemiyorum", callback_data="exval:travel:clear")],
                [InlineKeyboardButton("⬅️ Vazgeç", callback_data="cancel:edit")],
            ]
        )
        await query.edit_message_text(
            "✈️ *Seyahat / Arazi Çalışması Tercihi*\n\n"
            "*İstemiyorum* seçerseniz seyahat veya arazi görevi isteyen ilanlar elenir:",
            reply_markup=kb,
            parse_mode="Markdown",
        )
        return STATE_EDIT_EXTRA_CHOICE

    if data == "extra:military":
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("✅ Yapıldı / Muaf", callback_data="exval:military:yapildi_muaf")],
                [InlineKeyboardButton("⏳ Tecilli", callback_data="exval:military:tecilli")],
                [InlineKeyboardButton("❌ Yapılmadı (İlişiği Var)", callback_data="exval:military:yapilmadi")],
                [InlineKeyboardButton("🗑️ Belirtmek İstemiyorum", callback_data="exval:military:clear")],
                [InlineKeyboardButton("⬅️ Vazgeç", callback_data="cancel:edit")],
            ]
        )
        await query.edit_message_text(
            "🎖️ *Askerlik Durumu*\n\n*Yapıldı/Muaf* veya *Tecilli* iseniz 'askerlik ile ilişiği bulunmamak' şartını sağlarsınız:",
            reply_markup=kb,
            parse_mode="Markdown",
        )
        return STATE_EDIT_EXTRA_CHOICE

    if data == "extra:student":
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("🎓 Evet, Örgün Öğrenciyim", callback_data="exval:student:yes")],
                [InlineKeyboardButton("❌ Hayır, Örgün Öğrenci Değilim", callback_data="exval:student:no")],
                [InlineKeyboardButton("🗑️ Belirtmek İstemiyorum", callback_data="exval:student:clear")],
                [InlineKeyboardButton("⬅️ Vazgeç", callback_data="cancel:edit")],
            ]
        )
        await query.edit_message_text(
            "🎓 *Örgün Öğrenci Durumu*\n\n"
            "Bazı üniversite ve kurum ilanları 'örgün öğretime devam eden öğrenci olmamak' şartı aramaktadır:",
            reply_markup=kb,
            parse_mode="Markdown",
        )
        return STATE_EDIT_EXTRA_CHOICE

    if data == "extra:hw":
        curr = (
            f"{profile.height_cm or '-'} cm / {profile.weight_kg or '-'} kg"
            if (profile.height_cm or profile.weight_kg)
            else "Belirtilmedi"
        )
        await query.edit_message_text(
            f"📏 *Boy & Kilo Bilgisi*\n\n"
            f"• Mevcut: *{curr}*\n\n"
            "Koruma ve Güvenlik ilanları için boy (cm) ve kilonuzu (kg) aralarında boşluk bırakarak yazın (Örn: *175 72*):",
            reply_markup=get_clear_or_cancel_keyboard("extra_hw:clear"),
            parse_mode="Markdown",
        )
        return STATE_EDIT_HEIGHT_WEIGHT

    if data == "extra:certs":
        draft = context.user_data.setdefault("edit_draft", {})
        draft["pending_certs"] = set(profile.certificates) if profile.certificates is not None else set()
        return await _render_certs_menu(query, draft["pending_certs"])

    if data == "extra:disabled":
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("❌ Hayır (Varsayılan)", callback_data="exval:disabled:no")],
                [InlineKeyboardButton("✅ Evet, Engelli Raporum Var (EKPSS)", callback_data="exval:disabled:yes")],
                [InlineKeyboardButton("⬅️ Vazgeç", callback_data="cancel:edit")],
            ]
        )
        await query.edit_message_text(
            "♿ *Engelli Statüsü (EKPSS / Engelli Kontenjanı)*\n\n"
            "Varsayılan olarak *Hayır* seçilidir ve yalnızca engelli kontenjanına açık ilanlar otomatik elenir:",
            reply_markup=kb,
            parse_mode="Markdown",
        )
        return STATE_EDIT_EXTRA_CHOICE

    if data == "extra:ex_convict":
        kb = InlineKeyboardMarkup(
            [
                [InlineKeyboardButton("❌ Hayır (Varsayılan)", callback_data="exval:ex_convict:no")],
                [InlineKeyboardButton("✅ Evet, Eski Hükümlü / TMY Belgem Var", callback_data="exval:ex_convict:yes")],
                [InlineKeyboardButton("⬅️ Vazgeç", callback_data="cancel:edit")],
            ]
        )
        await query.edit_message_text(
            "⚖️ *Eski Hükümlü / TMY Statüsü*\n\n"
            "Varsayılan olarak *Hayır* seçilidir ve yalnızca eski hükümlü / TMY kontenjanına açık ilanlar otomatik elenir:",
            reply_markup=kb,
            parse_mode="Markdown",
        )
        return STATE_EDIT_EXTRA_CHOICE

    return await cancel_edit(update, context)


async def _render_certs_menu(query, selected: set[str]) -> int:
    rows = []
    for key, label in _CERT_MENU_OPTIONS:
        prefix = "✅ " if key in selected else "⬜ "
        rows.append([InlineKeyboardButton(f"{prefix}{label}", callback_data=f"cert_tog:{key}")])
    rows.append([InlineKeyboardButton("💾 Seçilenleri Kaydet", callback_data="cert_act:save")])
    rows.append([InlineKeyboardButton("❌ Hiçbir Özel Belgem Yok", callback_data="cert_act:none")])
    rows.append([InlineKeyboardButton("🗑️ Belirtmek İstemiyorum", callback_data="cert_act:clear")])
    rows.append([InlineKeyboardButton("⬅️ Vazgeç", callback_data="cancel:edit")])
    await query.edit_message_text(
        "📜 *Özel Belge & Sertifikalar*\n\n"
        "Sahip olduğunuz belgeleri işaretleyip *💾 Seçilenleri Kaydet* düğmesine basın.\n"
        "*Hiçbir Özel Belgem Yok* seçerseniz Özel Güvenlik, Avukatlık Ruhsatı, SRC vb. isteyen ilanlar otomatik elenir:",
        reply_markup=InlineKeyboardMarkup(rows),
        parse_mode="Markdown",
    )
    return STATE_EDIT_CERTS_MENU


async def edit_extra_choice_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle one-tap extra choice callbacks (gender, experience, shift, travel, military, student)."""
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    profile: Profile = context.user_data.get("current_profile")
    if not profile or data == "cancel:edit":
        return await cancel_edit(update, context)

    parts = data.split(":")
    if len(parts) != 3 or parts[0] != "exval":
        return await cancel_edit(update, context)

    _, kind, val = parts
    if kind == "gender":
        profile.gender = None if val == "clear" else val
        UserRepository().save_profile(profile)
        lbl = "kaldırıldı" if val == "clear" else ("Erkek" if val == "erkek" else "Kadın") + " olarak kaydedildi"
        return await finalize_edit(update, context, f"Cinsiyet bilginiz {lbl}.")

    if kind == "exp":
        if val == "custom":
            await query.edit_message_text(
                "💼 Lütfen mesleki deneyim sürenizi yıl olarak tam sayı yazın (Örn: *4*):",
                reply_markup=get_cancel_keyboard(),
                parse_mode="Markdown",
            )
            return STATE_EDIT_EXPERIENCE_CUSTOM
        profile.experience_years = None if val == "clear" else int(val)
        UserRepository().save_profile(profile)
        lbl = "kaldırıldı" if val == "clear" else f"{val} yıl olarak kaydedildi"
        return await finalize_edit(update, context, f"Mesleki deneyim süreniz {lbl}.")

    if kind == "shift":
        profile.accepts_shift = None if val == "clear" else (val == "yes")
        UserRepository().save_profile(profile)
        lbl = "kaldırıldı" if val == "clear" else ("Kabul" if val == "yes" else "İstemiyor") + " olarak kaydedildi"
        return await finalize_edit(update, context, f"Vardiyalı / nöbetli çalışma tercihiniz {lbl}.")

    if kind == "travel":
        profile.accepts_travel = None if val == "clear" else (val == "yes")
        UserRepository().save_profile(profile)
        lbl = "kaldırıldı" if val == "clear" else ("Kabul" if val == "yes" else "İstemiyor") + " olarak kaydedildi"
        return await finalize_edit(update, context, f"Seyahat / arazi çalışması tercihiniz {lbl}.")

    if kind == "military":
        profile.military_status = None if val == "clear" else val
        UserRepository().save_profile(profile)
        mil_map = {"yapildi_muaf": "Yapıldı / Muaf", "tecilli": "Tecilli", "yapilmadi": "Yapılmadı"}
        lbl = "kaldırıldı" if val == "clear" else f"{mil_map.get(val, val)} olarak kaydedildi"
        return await finalize_edit(update, context, f"Askerlik durumunuz {lbl}.")

    if kind == "student":
        profile.is_formal_student = None if val == "clear" else (val == "yes")
        UserRepository().save_profile(profile)
        lbl = "kaldırıldı" if val == "clear" else ("Evet" if val == "yes" else "Hayır") + " olarak kaydedildi"
        return await finalize_edit(update, context, f"Örgün öğrenci durumunuz {lbl}.")

    if kind == "disabled":
        profile.is_disabled = (val == "yes")
        UserRepository().save_profile(profile)
        lbl = "Evet (Engelli kontenjanları gösterilecek)" if profile.is_disabled else "Hayır (Engelli ilanları gizlenecek)"
        return await finalize_edit(update, context, f"Engelli statünüz: {lbl}.")

    if kind == "ex_convict":
        profile.is_ex_convict = (val == "yes")
        UserRepository().save_profile(profile)
        lbl = "Evet (Eski hükümlü/TMY ilanları gösterilecek)" if profile.is_ex_convict else "Hayır (Eski hükümlü/TMY ilanları gizlenecek)"
        return await finalize_edit(update, context, f"Eski hükümlü / TMY statünüz: {lbl}.")

    return await cancel_edit(update, context)


async def edit_experience_custom_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle numeric experience years text input."""
    if update.callback_query:
        return await cancel_edit(update, context)
    profile: Profile = context.user_data.get("current_profile")
    raw = (update.message.text or "").strip()
    try:
        yrs = int(raw)
        if not (0 <= yrs <= 45):
            raise ValueError
    except ValueError:
        await update.message.reply_text(
            "⚠️ Lütfen 0 ile 45 arasında tam sayı bir deneyim yılı yazın (Örn: *3*):",
            reply_markup=get_cancel_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_EDIT_EXPERIENCE_CUSTOM
    profile.experience_years = yrs
    UserRepository().save_profile(profile)
    return await finalize_edit(update, context, f"Mesleki deneyim süreniz {yrs} yıl olarak kaydedildi.")


async def edit_height_weight_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle height (cm) and weight (kg) input like '175 72' or '175/72'."""
    profile: Profile = context.user_data.get("current_profile")
    if update.callback_query:
        query = update.callback_query
        await query.answer()
        if query.data == "extra_hw:clear" and profile:
            profile.height_cm = None
            profile.weight_kg = None
            UserRepository().save_profile(profile)
            return await finalize_edit(update, context, "Boy ve kilo bilginiz kaldırıldı.")
        return await cancel_edit(update, context)

    nums = re.findall(r"\d+", (update.message.text or ""))
    if len(nums) < 2:
        await update.message.reply_text(
            "⚠️ Lütfen boy (cm) ve kilonuzu (kg) iki sayı olarak yazın (Örn: *175 72*):",
            reply_markup=get_clear_or_cancel_keyboard("extra_hw:clear"),
            parse_mode="Markdown",
        )
        return STATE_EDIT_HEIGHT_WEIGHT

    h, w = int(nums[0]), int(nums[1])
    if not (130 <= h <= 230 and 35 <= w <= 200):
        await update.message.reply_text(
            "⚠️ Geçerli bir boy (130-230 cm) ve kilo (35-200 kg) girin (Örn: *175 72*):",
            reply_markup=get_clear_or_cancel_keyboard("extra_hw:clear"),
            parse_mode="Markdown",
        )
        return STATE_EDIT_HEIGHT_WEIGHT

    profile.height_cm = h
    profile.weight_kg = w
    UserRepository().save_profile(profile)
    return await finalize_edit(update, context, f"Boy ve kilo bilginiz ({h} cm / {w} kg) olarak kaydedildi.")


async def edit_certs_menu_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle multi-toggle certificate checklist callbacks."""
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    profile: Profile = context.user_data.get("current_profile")
    draft = context.user_data.setdefault("edit_draft", {})
    if not profile or data == "cancel:edit":
        return await cancel_edit(update, context)

    selected: set[str] = draft.setdefault("pending_certs", set())
    if data.startswith("cert_tog:"):
        key = data.replace("cert_tog:", "")
        if key in selected:
            selected.remove(key)
        else:
            selected.add(key)
        return await _render_certs_menu(query, selected)

    if data == "cert_act:save":
        profile.certificates = sorted(selected)
        UserRepository().save_profile(profile)
        lbl = f"{len(selected)} belge" if selected else "Yok"
        return await finalize_edit(update, context, f"Özel belge/sertifika bilginiz ({lbl}) kaydedildi.")

    if data == "cert_act:none":
        profile.certificates = []
        UserRepository().save_profile(profile)
        return await finalize_edit(update, context, "Özel belge/sertifika durumunuz 'Yok' olarak kaydedildi.")

    if data == "cert_act:clear":
        profile.certificates = None
        UserRepository().save_profile(profile)
        return await finalize_edit(update, context, "Özel belge/sertifika bilginiz kaldırıldı.")

    return await cancel_edit(update, context)


async def edit_birth_year_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle birth year input or clear callback."""
    profile: Profile = context.user_data.get("current_profile")
    if update.callback_query:
        query = update.callback_query
        await query.answer()
        if query.data == "extra_age:clear" and profile:
            profile.birth_year = None
            UserRepository().save_profile(profile)
            return await finalize_edit(update, context, "Doğum yılı bilginiz kaldırıldı.")
        return await cancel_edit(update, context)

    raw = (update.message.text or "").strip()
    curr_year = datetime.date.today().year
    try:
        yr = int(raw)
        if not (1950 <= yr <= curr_year - 16):
            raise ValueError
    except ValueError:
        await update.message.reply_text(
            f"⚠️ Lütfen geçerli 4 haneli bir doğum yılı girin (1950 - {curr_year - 16}):",
            reply_markup=get_clear_or_cancel_keyboard("extra_age:clear"),
        )
        return STATE_EDIT_BIRTH_YEAR

    profile.birth_year = yr
    UserRepository().save_profile(profile)
    age = curr_year - yr
    return await finalize_edit(update, context, f"Doğum yılınız {yr} ({age} yaş) olarak kaydedildi.")


async def edit_yds_menu_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle YDS choice callbacks."""
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    profile: Profile = context.user_data.get("current_profile")
    if not profile or data == "cancel:edit":
        return await cancel_edit(update, context)

    if data == "extra_yds:none":
        profile.has_yds = False
        profile.yds_score = None
        UserRepository().save_profile(profile)
        return await finalize_edit(update, context, "YDS/YÖKDİL durumu 'Yok' olarak kaydedildi.")

    if data == "extra_yds:clear":
        profile.has_yds = None
        profile.yds_score = None
        UserRepository().save_profile(profile)
        return await finalize_edit(update, context, "YDS/YÖKDİL bilginiz kaldırıldı.")

    if data == "extra_yds:score":
        await query.edit_message_text(
            "🌐 *YDS / YÖKDİL Puanı*\n\n"
            "Lütfen geçerli YDS/YÖKDİL puanınızı yazın (Örn: *72.5*):",
            reply_markup=get_cancel_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_EDIT_YDS_SCORE

    return await cancel_edit(update, context)


async def edit_yds_score_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle numeric YDS/YÖKDİL score input."""
    if update.callback_query:
        return await cancel_edit(update, context)
    profile: Profile = context.user_data.get("current_profile")
    raw = (update.message.text or "").strip().replace(",", ".")
    try:
        val = float(raw)
        if not (0.0 <= val <= 100.0):
            raise ValueError
    except ValueError:
        await update.message.reply_text(
            "⚠️ Lütfen 0 ile 100 arasında geçerli bir YDS/YÖKDİL puanı yazın (Örn: *75*):",
            reply_markup=get_cancel_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_EDIT_YDS_SCORE

    profile.has_yds = True
    profile.yds_score = round(val, 2)
    UserRepository().save_profile(profile)
    return await finalize_edit(update, context, f"YDS/YÖKDİL puanınız {profile.yds_score:.1f} olarak kaydedildi.")


async def edit_license_menu_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle driver's license menu callbacks."""
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    profile: Profile = context.user_data.get("current_profile")
    if not profile or data == "cancel:edit":
        return await cancel_edit(update, context)

    val = data.replace("extra_dl:", "")
    if val == "none":
        profile.driver_licenses = []
        UserRepository().save_profile(profile)
        return await finalize_edit(update, context, "Sürücü belgesi durumunuz 'Yok' olarak kaydedildi.")

    if val == "clear":
        profile.driver_licenses = None
        UserRepository().save_profile(profile)
        return await finalize_edit(update, context, "Sürücü belgesi bilginiz kaldırıldı.")

    if val == "custom":
        await query.edit_message_text(
            "🚗 *Sürücü Belgesi Sınıfları*\n\n"
            "Sahip olduğunuz sınıfları virgülle ayırarak yazın (Örn: *B, D1, A2*):",
            reply_markup=get_cancel_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_EDIT_LICENSE_CUSTOM

    classes = [c.strip().upper() for c in val.split(",") if c.strip()]
    profile.driver_licenses = classes
    UserRepository().save_profile(profile)
    return await finalize_edit(update, context, f"Sürücü belgeniz ({', '.join(classes)}) olarak kaydedildi.")


async def edit_license_custom_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle custom comma-separated driver's license classes."""
    if update.callback_query:
        return await cancel_edit(update, context)
    profile: Profile = context.user_data.get("current_profile")
    raw = (update.message.text or "").strip().upper()
    if raw in ("YOK", "HAYIR", "NONE", "-"):
        profile.driver_licenses = []
        UserRepository().save_profile(profile)
        return await finalize_edit(update, context, "Sürücü belgesi durumunuz 'Yok' olarak kaydedildi.")

    valid_set = {"A", "A1", "A2", "B", "BE", "C", "C1", "C1E", "CE", "D", "D1", "D1E", "DE", "E", "F", "G", "M"}
    tokens = [t.strip() for t in re.split(r"[,;\s/]+", raw) if t.strip()]
    classes = [t for t in tokens if t in valid_set]
    if not classes:
        await update.message.reply_text(
            "⚠️ Geçerli bir ehliyet sınıfı bulunamadı. Örn: *B*, *B, A2*, *D, E* veya *Yok* yazın:",
            reply_markup=get_cancel_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_EDIT_LICENSE_CUSTOM

    profile.driver_licenses = sorted(set(classes))
    UserRepository().save_profile(profile)
    return await finalize_edit(update, context, f"Sürücü belgeniz ({', '.join(profile.driver_licenses)}) olarak kaydedildi.")


# ---------------- Keyword Blacklist & Institution/Title Watchlist ----------------

async def show_keywords_menu(query_or_msg, user_id: int) -> int:
    """Show user's blacklist (exclude) and watchlist (prefer) keywords."""
    extras_repo = UserExtrasRepository()
    filters_map = extras_repo.get_keyword_filters(user_id)
    excl = ", ".join(filters_map["exclude"]) if filters_map["exclude"] else "Yok"
    pref = ", ".join(filters_map["prefer"]) if filters_map["prefer"] else "Yok"

    msg = (
        "🚫 *Kara Liste & 📌 Kurum / Unvan Takibi*\n\n"
        f"• *🚫 Kara Liste (Gizlenecekler):* {excl}\n"
        f"• *📌 Takip Listesi (Öne Çıkarılacaklar):* {pref}\n\n"
        "Kara listedeki kelimeler (Örn: _Şoför, Temizlik, Koruma_) içeren ilanlar listenizden ve otomatik bildirimlerden gizlenir.\n"
        "Takip listesindeki kurum/unvanlar (Örn: _GİB, Tarım, Tekniker_) listenizin en üstüne taşınır."
    )
    rows = [
        [InlineKeyboardButton("🚫 Kara Listeye Kelime Ekle", callback_data="kw:add:exclude")],
        [InlineKeyboardButton("📌 Takip Listesine Kelime Ekle", callback_data="kw:add:prefer")],
    ]
    clear_row = []
    if filters_map["exclude"]:
        clear_row.append(InlineKeyboardButton("🗑️ Kara Listeyi Temizle", callback_data="kw:clear:exclude"))
    if filters_map["prefer"]:
        clear_row.append(InlineKeyboardButton("🗑️ Takibi Temizle", callback_data="kw:clear:prefer"))
    if clear_row:
        rows.append(clear_row)
    rows.append([InlineKeyboardButton("⬅️ Geri", callback_data="cancel:edit")])

    kb = InlineKeyboardMarkup(rows)
    if hasattr(query_or_msg, "edit_message_text"):
        await query_or_msg.edit_message_text(msg, reply_markup=kb, parse_mode="Markdown")
    else:
        await query_or_msg.reply_text(msg, reply_markup=kb, parse_mode="Markdown")
    return STATE_EDIT_KEYWORDS_MENU


async def edit_keywords_menu_action(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle keyword filter menu callbacks."""
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    user = update.effective_user
    if not user or data == "cancel:edit":
        return await cancel_edit(update, context)

    parts = data.split(":")
    if len(parts) == 3 and parts[1] == "clear":
        kind = parts[2]
        UserExtrasRepository().clear_keyword_filters(user.id, kind=kind)
        label = "Kara listeniz" if kind == "exclude" else "Takip listeniz"
        return await finalize_edit(update, context, f"{label} temizlendi.")

    if len(parts) == 3 and parts[1] == "add":
        kind = parts[2]
        draft = context.user_data.setdefault("edit_draft", {})
        draft["kw_kind"] = kind
        if kind == "exclude":
            prompt = (
                "🚫 *Kara Listeye Ekle*\n\n"
                "Gizlemek istediğiniz unvan veya kurum kelimelerini virgülle ayırarak yazın (Örn: *Şoför, Temizlik, Koruma*):"
            )
        else:
            prompt = (
                "📌 *Takip Listesine Ekle*\n\n"
                "Öncelikli görmek istediğiniz kurum veya unvanları virgülle ayırarak yazın (Örn: *GİB, TÜBİTAK, Tekniker*):"
            )
        await query.edit_message_text(prompt, reply_markup=get_cancel_keyboard(), parse_mode="Markdown")
        return STATE_EDIT_KEYWORDS_INPUT

    return await cancel_edit(update, context)


async def edit_keywords_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Save comma-separated blacklist or watchlist keywords."""
    if update.callback_query:
        return await cancel_edit(update, context)
    user = update.effective_user
    draft = context.user_data.get("edit_draft", {})
    kind = draft.get("kw_kind", "exclude")
    raw = (update.message.text or "").strip()
    keywords = [k.strip() for k in raw.split(",") if k.strip()]
    if not keywords:
        await update.message.reply_text("Lütfen en az bir kelime yazın:", reply_markup=get_cancel_keyboard())
        return STATE_EDIT_KEYWORDS_INPUT

    repo = UserExtrasRepository()
    for kw in keywords:
        repo.add_keyword_filter(user.id, kind, kw)

    label = "Kara listeye" if kind == "exclude" else "Takip listesine"
    return await finalize_edit(update, context, f"{label} eklendi: {', '.join(keywords)}")


# ---------------- Finalization & Cancel Helpers ----------------

async def finalize_edit(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    notice_text: str,
) -> int:
    """Show success notification and fresh profile summary with edit buttons."""
    user = update.effective_user
    user_repo = UserRepository()
    profile = user_repo.get_profile(user.id)
    context.user_data.clear()

    summary = format_profile_summary(profile)
    text = (
        f"✅ *{notice_text}*\n\n"
        f"{summary}\n\n"
        "Başka bir alanı düzenlemek isterseniz aşağıdaki düğmeleri kullanabilirsiniz:"
    )
    keyboard = get_durum_keyboard()

    if update.callback_query:
        await update.callback_query.edit_message_text(text, reply_markup=keyboard, parse_mode="Markdown")
    elif update.message:
        await update.message.reply_text(text, reply_markup=keyboard, parse_mode="Markdown")

    return STATE_DURUM_MENU


async def cancel_edit(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Safely abort current field edit and return to /durum menu."""
    user = update.effective_user
    user_repo = UserRepository()
    profile = user_repo.get_profile(user.id)
    context.user_data.clear()

    if not profile:
        return ConversationHandler.END

    summary = format_profile_summary(profile)
    text = (
        "❌ *Alan düzenlemesi iptal edildi.* Profilinizde hiçbir değişiklik yapılmadı.\n\n"
        f"{summary}"
    )
    keyboard = get_durum_keyboard()

    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text(text, reply_markup=keyboard, parse_mode="Markdown")
    elif update.message:
        await update.message.reply_text(text, reply_markup=keyboard, parse_mode="Markdown")

    return STATE_DURUM_MENU


def get_durum_conversation_handler() -> ConversationHandler:
    """Build ConversationHandler for /durum and field edits."""
    return ConversationHandler(
        entry_points=[
            CommandHandler("durum", durum_entry),
            CallbackQueryHandler(durum_entry, pattern=r"^menu:durum$"),
        ],
        states={
            STATE_DURUM_MENU: [CallbackQueryHandler(handle_edit_menu_choice, pattern=r"^edit:")],
            STATE_EDIT_EDU_CONFIRM: [
                CallbackQueryHandler(edit_edu_confirm, pattern=r"^cf_educhg:"),
                CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
            ],
            STATE_EDIT_EDU_SELECT: [
                CallbackQueryHandler(edit_edu_selected, pattern=r"^edu:"),
                CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
            ],
            STATE_EDIT_HS_TYPE: [
                CallbackQueryHandler(edit_hs_type_selected, pattern=r"^hs:"),
                CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
            ],
            STATE_EDIT_MESLEK_INPUT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_meslek_input),
                CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
            ],
            STATE_EDIT_MESLEK_CONFIRM: [
                CallbackQueryHandler(edit_meslek_confirm, pattern=r"^cf_m_edit:"),
                CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
            ],
            STATE_EDIT_PROG_INPUT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_prog_input),
                CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
            ],
            STATE_EDIT_PROG_CONFIRM: [
                CallbackQueryHandler(edit_prog_confirm, pattern=r"^cf_p_edit:"),
                CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
            ],
            STATE_EDIT_PROG_SELECT_CODE: [
                CallbackQueryHandler(edit_prog_select_code, pattern=r"^(code_edit:|p_edit:)"),
                CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
            ],
            STATE_EDIT_PROG_SUGGESTION: [
                CallbackQueryHandler(edit_prog_suggestion, pattern=r"^(sug_edit:|p_edit:)"),
                CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
            ],
            STATE_EDIT_GRADUATE_INPUT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_graduate_input),
                CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
            ],
            STATE_EDIT_KPSS_MENU: [
                CallbackQueryHandler(edit_kpss_menu_action, pattern=r"^(kpss_action:|cancel:edit)"),
            ],
            STATE_EDIT_KPSS_SELECT_RECORD: [
                CallbackQueryHandler(edit_kpss_select_record, pattern=r"^(kpss_sel:|cancel:edit)"),
            ],
            STATE_EDIT_KPSS_FIELD_MENU: [
                CallbackQueryHandler(edit_kpss_field_choice, pattern=r"^(kpss_field:|cancel:edit)"),
            ],
            STATE_EDIT_KPSS_YEAR: [
                CallbackQueryHandler(edit_kpss_year_input, pattern=r"^(clear:kpss_year|clear:kpss|keep:kpss_year|cancel:edit)$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_kpss_year_input),
            ],
            STATE_EDIT_KPSS_TYPE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_kpss_type_input),
                CallbackQueryHandler(edit_kpss_type_input, pattern=r"^(kpss_type_pick:|keep:kpss_type|cancel:edit)"),
            ],
            STATE_EDIT_KPSS_SCORE: [
                CallbackQueryHandler(edit_kpss_score_input, pattern=r"^(clear:kpss_score|skip:score|keep:kpss_score|cancel:edit)$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_kpss_score_input),
            ],
            STATE_EDIT_ALLOW_GEN: [
                CallbackQueryHandler(edit_allow_gen_selected, pattern=r"^(gen_edit:|cancel:edit)"),
            ],
            STATE_EDIT_CITIES_INPUT: [
                CallbackQueryHandler(edit_cities_action, pattern=r"^(cities_mode:|cities_quick:)"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_cities_input),
                CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
            ],
            STATE_EDIT_CITIES_CONFIRM: [
                CallbackQueryHandler(edit_cities_confirm, pattern=r"^(cf_city_edit:|cancel:edit)"),
            ],
            STATE_EDIT_EXTRAS_MENU: [
                CallbackQueryHandler(edit_extras_menu_choice, pattern=r"^(extra:|cancel:edit)"),
            ],
            STATE_EDIT_BIRTH_YEAR: [
                CallbackQueryHandler(edit_birth_year_input, pattern=r"^(extra_age:clear|cancel:edit)$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_birth_year_input),
            ],
            STATE_EDIT_YDS_MENU: [
                CallbackQueryHandler(edit_yds_menu_action, pattern=r"^(extra_yds:|cancel:edit)"),
            ],
            STATE_EDIT_YDS_SCORE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_yds_score_input),
                CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
            ],
            STATE_EDIT_LICENSE_MENU: [
                CallbackQueryHandler(edit_license_menu_action, pattern=r"^(extra_dl:|cancel:edit)"),
            ],
            STATE_EDIT_LICENSE_CUSTOM: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_license_custom_input),
                CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
            ],
            STATE_EDIT_EXTRA_CHOICE: [
                CallbackQueryHandler(edit_extra_choice_action, pattern=r"^(exval:|cancel:edit)"),
            ],
            STATE_EDIT_EXPERIENCE_CUSTOM: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_experience_custom_input),
                CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
            ],
            STATE_EDIT_HEIGHT_WEIGHT: [
                CallbackQueryHandler(edit_height_weight_input, pattern=r"^(extra_hw:clear|cancel:edit)$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_height_weight_input),
            ],
            STATE_EDIT_CERTS_MENU: [
                CallbackQueryHandler(edit_certs_menu_action, pattern=r"^(cert_tog:|cert_act:|cancel:edit)"),
            ],
            STATE_EDIT_KEYWORDS_MENU: [
                CallbackQueryHandler(edit_keywords_menu_action, pattern=r"^(kw:|cancel:edit)"),
            ],
            STATE_EDIT_KEYWORDS_INPUT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_keywords_input),
                CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
            ],
        },
        fallbacks=[
            CommandHandler("iptal", cancel_command),
            CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
        ],
        allow_reentry=True,
        per_user=True,
        per_chat=True,
    )
