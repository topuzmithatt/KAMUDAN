"""Handler for /durum command and individual profile field editing."""

from __future__ import annotations

import logging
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
    get_cancel_keyboard,
    get_clear_or_cancel_keyboard,
    get_confirm_keyboard,
    get_durum_keyboard,
    get_durum_kpss_menu_keyboard,
    get_education_level_keyboard,
    get_high_school_type_keyboard,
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
    STATE_EDIT_ALLOW_GEN,
    STATE_EDIT_CITIES_INPUT,
    STATE_EDIT_CITIES_CONFIRM,
) = range(19)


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
        curr_cities = "Tümü (81 İl)" if profile.has_all_cities else ", ".join(sorted(profile.city_names))
        await query.edit_message_text(
            f"🗺️ *Şehir Tercihlerini Değiştir*\n\n"
            f"• Mevcut Tercih: *{curr_cities}*\n\n"
            "Lütfen tercih ettiğiniz il veya illeri virgülle ayırarak yazın (Örn: *Ankara, İzmir*).\n"
            "Tüm illeri seçmek için *Tümü* yazabilirsiniz:",
            reply_markup=get_cancel_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_EDIT_CITIES_INPUT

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
    else:  # edit
        draft["editing_kpss_idx"] = idx
        curr_year = get_max_kpss_year()
        curr_rec = profile.kpss_records[idx]
        await query.edit_message_text(
            f"📅 *KPSS Sınav Yılı Güncelleme*\n\n"
            f"Mevcut Yıl: *{curr_rec.kpss_year}*\n"
            f"Lütfen yeni 4 haneli sınav yılını yazın ({MIN_KPSS_YEAR} - {curr_year}):",
            reply_markup=get_cancel_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_EDIT_KPSS_YEAR


async def edit_kpss_year_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle KPSS exam year text input in edit mode."""
    if update.callback_query:
        query = update.callback_query
        await query.answer()
        data = query.data or ""
        if data in ("clear:kpss_year", "clear:kpss"):
            profile: Profile = context.user_data.get("current_profile")
            profile.kpss_records = []
            UserRepository().clear_kpss_records(profile.user_id)
            return await finalize_edit(update, context, "KPSS kayıtları kaldırıldı.")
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

    draft = context.user_data.setdefault("edit_draft", {})
    draft["kpss_input_year"] = year

    await update.message.reply_text(
        f"✅ Sınav Yılı: *{year}*\n\n"
        "🏷️ *KPSS Puan Türü*\n"
        "Lütfen puan türünüzü girin (Örn: *P3, P93, P94, P1, P10*):",
        reply_markup=get_cancel_keyboard(),
        parse_mode="Markdown",
    )
    return STATE_EDIT_KPSS_TYPE


async def edit_kpss_type_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle KPSS score type text input in edit mode."""
    if update.callback_query:
        return await cancel_edit(update, context)

    raw = (update.message.text or "").strip().upper()
    if not validate_kpss_type(raw):
        await update.message.reply_text(
            "⚠️ Geçersiz KPSS puan türü! Lütfen 'P' ve ardından rakam şeklinde girin (Örn: *P3, P93, P94*):",
            reply_markup=get_cancel_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_EDIT_KPSS_TYPE

    draft = context.user_data.setdefault("edit_draft", {})
    draft["kpss_input_type"] = raw
    year = draft.get("kpss_input_year")

    await update.message.reply_text(
        f"✅ Puan Türü: *{raw}*\n\n"
        f"📊 *KPSS Puanı*\n"
        f"Lütfen *{year} {raw}* puanınızı yazın (Örn: *82.5* veya düğmeye tıklayarak atlayın):",
        reply_markup=get_skip_keyboard(skip_data="skip:score", text="⏭️ Puansız Kaydet / Atla"),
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
            profile.kpss_records[idx].kpss_year = draft["kpss_input_year"]
            profile.kpss_records[idx].kpss_type = draft["kpss_input_type"]
            profile.kpss_records[idx].kpss_score = score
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

async def edit_cities_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle city preferences text input in edit mode."""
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
        f"📊 *Güncel Profiliniz:*\n\n"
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
        f"📊 *Mevcut Profiliniz:*\n\n"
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
            STATE_EDIT_KPSS_YEAR: [
                CallbackQueryHandler(edit_kpss_year_input, pattern=r"^(clear:kpss_year|clear:kpss|cancel:edit)$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_kpss_year_input),
            ],
            STATE_EDIT_KPSS_TYPE: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_kpss_type_input),
                CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
            ],
            STATE_EDIT_KPSS_SCORE: [
                CallbackQueryHandler(edit_kpss_score_input, pattern=r"^(clear:kpss_score|skip:score|cancel:edit)$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_kpss_score_input),
            ],
            STATE_EDIT_ALLOW_GEN: [
                CallbackQueryHandler(edit_allow_gen_selected, pattern=r"^(gen_edit:|cancel:edit)"),
            ],
            STATE_EDIT_CITIES_INPUT: [
                MessageHandler(filters.TEXT & ~filters.COMMAND, edit_cities_input),
                CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
            ],
            STATE_EDIT_CITIES_CONFIRM: [
                CallbackQueryHandler(edit_cities_confirm, pattern=r"^(cf_city_edit:|cancel:edit)"),
            ],
        },
        fallbacks=[
            CommandHandler("iptal", cancel_command),
            CallbackQueryHandler(cancel_edit, pattern=r"^cancel:edit$"),
        ],
        per_user=True,
        per_chat=True,
    )
