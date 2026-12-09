"""Profile creation and editing conversation handler."""

from __future__ import annotations

import datetime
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
    KPSS_TYPE_GUIDE_TEXT,
    get_allow_general_keyboard,
    get_confirm_keyboard,
    get_education_level_keyboard,
    get_high_school_type_keyboard,
    get_kpss_more_keyboard,
    get_kpss_type_keyboard,
    get_main_menu_keyboard,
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

# Conversation States
(
    STATE_EDU_LEVEL,
    STATE_HIGH_SCHOOL_TYPE,
    STATE_MESLEK_INPUT,
    STATE_MESLEK_CONFIRM,
    STATE_PROGRAM_INPUT,
    STATE_PROGRAM_CONFIRM,
    STATE_PROGRAM_SELECT_CODE,
    STATE_PROGRAM_SUGGESTION,
    STATE_GRADUATE_INPUT,
    STATE_KPSS_YEAR,
    STATE_KPSS_TYPE,
    STATE_KPSS_SCORE,
    STATE_KPSS_MORE,
    STATE_ALLOW_GENERAL,
    STATE_CITIES_INPUT,
    STATE_CITIES_CONFIRM,
) = range(16)


async def profile_entry(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Entry point for /profil flow."""
    user = update.effective_user
    if not user:
        return ConversationHandler.END

    # Initialize draft state in user_data
    context.user_data["profile_draft"] = {
        "user_id": user.id,
        "programs": [],
        "qualification_codes": [],
        "cities": [],
    }

    text = (
        "🎓 *Profil Belirleme (Adım 1/5)*\n\n"
        "Lütfen en son tamamladığınız eğitim düzeyinizi seçin:"
    )
    keyboard = get_education_level_keyboard()

    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.message.reply_text(text, reply_markup=keyboard, parse_mode="Markdown")
    elif update.message:
        await update.message.reply_text(text, reply_markup=keyboard, parse_mode="Markdown")

    return STATE_EDU_LEVEL


async def edu_level_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle education level button click."""
    query = update.callback_query
    await query.answer()

    data = query.data or ""
    level_key = data.replace("edu:", "")
    draft = context.user_data.setdefault("profile_draft", {})
    draft["education_level"] = level_key

    edu_name = EDUCATION_LEVELS.get(level_key, level_key)

    if level_key == "ortaogretim":
        await query.edit_message_text(
            f"✅ *Eğitim Düzeyi:* {edu_name}\n\n"
            "🏫 *Lise Türü Seçimi:*\n"
            "Lütfen mezun olduğunuz lise türünü seçin:",
            reply_markup=get_high_school_type_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_HIGH_SCHOOL_TYPE

    elif level_key in ("onlisans", "lisans"):
        await query.edit_message_text(
            f"✅ *Eğitim Düzeyi:* {edu_name}\n\n"
            f"📚 *{edu_name} Bölüm / Program Adı:*\n"
            "Lütfen mezun olduğunuz bölüm adını yazın (Örn: *Bilgisayar Programcılığı* veya *İktisat*):\n"
            "*(Birden fazla bölümden mezunsanız virgülle ayırarak yazabilirsiniz)*",
            parse_mode="Markdown",
        )
        return STATE_PROGRAM_INPUT

    else:  # yuksek_lisans or doktora
        await query.edit_message_text(
            f"✅ *Eğitim Düzeyi:* {edu_name}\n\n"
            f"🎓 *{edu_name} Program / Alan Adı:*\n"
            "Lütfen tamamladığınız yüksek lisans / doktora programının adını yazın:\n"
            "*(Not: Yüksek lisans ve doktora kadroları kılavuzda nitelik kodlarına bağlı olmadığından eşleştirmede 'belirsiz' olarak değerlendirilir.)*",
            parse_mode="Markdown",
        )
        return STATE_GRADUATE_INPUT


async def high_school_type_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle high school type selection."""
    query = update.callback_query
    await query.answer()

    data = query.data or ""
    hs_type = data.replace("hs:", "")
    draft = context.user_data.setdefault("profile_draft", {})
    draft["high_school_type"] = hs_type
    user_id = update.effective_user.id

    if hs_type == "duz":
        # Düz lise: Bölüm sorulmaz, doğrudan 2001 kodu verilir
        draft["programs"] = [UserProgram(user_id=user_id, program_name="Düz Lise")]
        draft["qualification_codes"] = [
            UserQualificationCode(user_id=user_id, code="2001", source_type="general_2001_3001_4001")
        ]
        curr_year = get_max_kpss_year()
        await query.edit_message_text(
            "✅ *Düz Lise* seçildi. Yalnızca 2001 nitelik kodlu genel ortaöğretim kadrolarıyla eşleştirileceksiniz.\n\n"
            f"📅 *KPSS Yılı (Adım 2/5)*\n"
            f"Lütfen KPSS sınav yılınızı 4 haneli olarak yazın (Örn: {curr_year}, Geçerli aralık: {MIN_KPSS_YEAR} - {curr_year}):",
            parse_mode="Markdown",
        )
        return STATE_KPSS_YEAR
    else:
        await query.edit_message_text(
            "🛠️ *Meslek Lisesi Alan / Dal Adı*\n\n"
            "Lütfen mezun olduğunuz alan veya dal adını yazın (Örn: *Bilişim Teknolojileri, Elektrik-Elektronik, Muhasebe*):\n"
            "*(Resmî kılavuzdaki alan ve dal listesinde aranacaktır)*",
            parse_mode="Markdown",
        )
        return STATE_MESLEK_INPUT


async def meslek_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle vocational field text input for meslek lisesi."""
    term = (update.message.text or "").strip()
    if not term:
        await update.message.reply_text("Lütfen geçerli bir alan veya dal adı yazın:")
        return STATE_MESLEK_INPUT

    q_repo = QualificationRepository()
    matches = q_repo.search_vocational_field(term)
    draft = context.user_data.setdefault("profile_draft", {})

    if not matches:
        await update.message.reply_text(
            f"❌ Resmî kılavuzda *'{term}'* ile eşleşen bir alan veya dal bulunamadı.\n\n"
            "Lütfen alan adını tekrar yazın (Örn: *Bilişim Teknolojileri*, *Elektrik*, *Çocuk Gelişimi*):",
            parse_mode="Markdown",
        )
        return STATE_MESLEK_INPUT

    matched_codes = sorted({q.code for q in matches})
    draft["pending_meslek_codes"] = matched_codes
    draft["pending_meslek_term"] = term

    codes_preview = ", ".join(f"`{c}`" for c in matched_codes)
    await update.message.reply_text(
        f"🔍 *'{term}'* için aşağıdaki nitelik kodları bulundu:\n"
        f"• Nitelik Kodları: {codes_preview}\n\n"
        "Bu nitelik kodlarını profilinize eklemeyi onaylıyor musunuz?",
        reply_markup=get_confirm_keyboard(confirm_data="cf_meslek:yes", reject_data="cf_meslek:no"),
        parse_mode="Markdown",
    )
    return STATE_MESLEK_CONFIRM


async def meslek_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle vocational field confirmation."""
    query = update.callback_query
    await query.answer()

    data = query.data or ""
    draft = context.user_data.setdefault("profile_draft", {})
    user_id = update.effective_user.id

    if data == "cf_meslek:yes":
        term = draft.get("pending_meslek_term", "Meslek Lisesi")
        codes = draft.get("pending_meslek_codes", [])
        draft["programs"] = [UserProgram(user_id=user_id, program_name=term)]
        q_codes = [
            UserQualificationCode(user_id=user_id, code=c, source_type="high_school")
            for c in codes
        ]
        # Meslek lisesi mezunları da genel 2001 kadrolarına başvurabilir
        q_codes.append(
            UserQualificationCode(user_id=user_id, code="2001", source_type="general_2001_3001_4001")
        )
        draft["qualification_codes"] = q_codes

        curr_year = get_max_kpss_year()
        await query.edit_message_text(
            f"✅ Alan kodları onaylandı: {', '.join(codes)}\n\n"
            f"📅 *KPSS Yılı (Adım 2/5)*\n"
            f"Lütfen KPSS sınav yılınızı 4 haneli olarak yazın (Örn: {curr_year}, Geçerli aralık: {MIN_KPSS_YEAR} - {curr_year}):",
            parse_mode="Markdown",
        )
        return STATE_KPSS_YEAR
    else:
        await query.edit_message_text(
            "Önceki girdi kaydedilmedi. Lütfen alan veya dal adınızı tekrar yazın:",
        )
        return STATE_MESLEK_INPUT


async def program_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle degree program name input for onlisans and lisans."""
    raw_text = (update.message.text or "").strip()
    if not raw_text:
        await update.message.reply_text("Lütfen geçerli bir bölüm adı yazın:")
        return STATE_PROGRAM_INPUT

    draft = context.user_data.setdefault("profile_draft", {})
    level = draft.get("education_level", "lisans")
    q_repo = QualificationRepository()

    # Parse potential multiple programs separated by comma or semicolon
    raw_tokens = [t.strip() for t in raw_text.replace(";", ",").split(",") if t.strip()]

    # If single program entered
    if len(raw_tokens) == 1:
        prog_term = raw_tokens[0]
        results = q_repo.search_programs(level, prog_term)

        if not results:
            # Suggest similar program names
            suggestions = q_repo.suggest_similar_programs(level, prog_term, limit=4)
            draft["pending_prog_term"] = prog_term
            if suggestions:
                options = [(s, f"sug:{i}") for i, s in enumerate(suggestions)]
                context.user_data["cached_suggestions"] = suggestions
                extra = [
                    ("🔄 Tekrar Yaz", "prog:retry"),
                    ("⏭️ Kodu Bilmiyorum, Boş Geç", "prog:skip"),
                ]
                await update.message.reply_text(
                    f"❌ *'{prog_term}'* adıyla birebir eşleşen program bulunamadı.\n\n"
                    "Benzer programlar aşağıdadır, dilerseniz birini seçebilir veya boş geçebilirsiniz:",
                    reply_markup=get_selection_keyboard(options, extra_buttons=extra),
                    parse_mode="Markdown",
                )
            else:
                extra = [
                    ("🔄 Tekrar Yaz", "prog:retry"),
                    ("⏭️ Kodu Bilmiyorum, Boş Geç", "prog:skip"),
                ]
                await update.message.reply_text(
                    f"❌ *'{prog_term}'* adıyla resmî tabloda eşleşen program bulunamadı.",
                    reply_markup=get_selection_keyboard([], extra_buttons=extra),
                    parse_mode="Markdown",
                )
            return STATE_PROGRAM_SUGGESTION

        # Distinct codes found
        code_map: dict[str, list[str]] = {}
        for matched_p, c, _ in results:
            code_map.setdefault(c, []).append(matched_p)

        if len(code_map) == 1:
            code = list(code_map.keys())[0]
            matched_name = code_map[code][0]
            draft["pending_program_entry"] = (matched_name, code)
            await update.message.reply_text(
                f"✅ *{matched_name}* programı *{code}* nitelik koduna sahiptir.\n\n"
                "Onaylıyor musunuz?",
                reply_markup=get_confirm_keyboard(confirm_data="cf_prog:yes", reject_data="cf_prog:no"),
                parse_mode="Markdown",
            )
            return STATE_PROGRAM_CONFIRM
        else:
            # Multiple codes for this program: do not guess, list all for user selection
            draft["pending_prog_term"] = prog_term
            options = [
                (f"Kod: {c} ({', '.join(names[:2])})", f"code:{c}")
                for c, names in list(code_map.items())[:8]
            ]
            extra = [
                ("🔄 Tekrar Yaz", "prog:retry"),
                ("⏭️ Kodu Bilmiyorum, Boş Geç", "prog:skip"),
            ]
            context.user_data["code_choice_map"] = {c: names[0] for c, names in code_map.items()}
            await update.message.reply_text(
                f"⚠️ *'{prog_term}'* birden fazla nitelik koduna karşılık gelmektedir.\n\n"
                "Lütfen size uygun olan nitelik kodunu seçin:",
                reply_markup=get_selection_keyboard(options, extra_buttons=extra),
                parse_mode="Markdown",
            )
            return STATE_PROGRAM_SELECT_CODE

    else:
        # Multiple programs entered simultaneously
        resolved_items: list[tuple[str, str]] = []
        unresolved_items: list[str] = []

        for token in raw_tokens:
            res = q_repo.search_programs(level, token)
            if res:
                matched_p, c, _ = res[0]
                resolved_items.append((matched_p, c))
            else:
                unresolved_items.append(token)

        summary_lines = []
        for p_name, c in resolved_items:
            summary_lines.append(f"• *{p_name}* ➔ `{c}` koduna sahip")
        for u in unresolved_items:
            summary_lines.append(f"• *{u}* ➔ Kod bulunamadı (boş geçilecek)")

        draft["pending_multi_programs"] = resolved_items
        draft["pending_multi_unresolved"] = unresolved_items

        await update.message.reply_text(
            "🔍 *Girilen Bölümlerin Eşleşme Özeti:*\n\n"
            + "\n".join(summary_lines)
            + "\n\nOnaylıyor musunuz?",
            reply_markup=get_confirm_keyboard(confirm_data="cf_prog:yes", reject_data="cf_prog:no"),
            parse_mode="Markdown",
        )
        return STATE_PROGRAM_CONFIRM


async def program_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle program confirmation."""
    query = update.callback_query
    await query.answer()

    data = query.data or ""
    draft = context.user_data.setdefault("profile_draft", {})
    user_id = update.effective_user.id
    level = draft.get("education_level", "lisans")

    if data == "cf_prog:yes":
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

        # Automatically assign general qualification code (3001 for onlisans, 4001 for lisans)
        gen_code = "3001" if level == "onlisans" else "4001"
        codes.append(UserQualificationCode(user_id=user_id, code=gen_code, source_type="general_2001_3001_4001"))

        draft["programs"] = programs
        draft["qualification_codes"] = codes

        curr_year = get_max_kpss_year()
        await query.edit_message_text(
            f"✅ Bölüm ve kodlar onaylandı.\n\n"
            f"📅 *KPSS Yılı (Adım 2/5)*\n"
            f"Lütfen KPSS sınav yılınızı 4 haneli olarak yazın (Örn: {curr_year}, Geçerli aralık: {MIN_KPSS_YEAR} - {curr_year}):",
            parse_mode="Markdown",
        )
        return STATE_KPSS_YEAR
    else:
        await query.edit_message_text(
            "Önceki girdi kaydedilmedi. Lütfen bölüm adınızı tekrar yazın:",
        )
        return STATE_PROGRAM_INPUT


async def program_select_code(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle specific code selection from disambiguation menu."""
    query = update.callback_query
    await query.answer()

    data = query.data or ""
    draft = context.user_data.setdefault("profile_draft", {})
    user_id = update.effective_user.id
    level = draft.get("education_level", "lisans")

    if data.startswith("code:"):
        code = data.replace("code:", "")
        choice_map = context.user_data.get("code_choice_map", {})
        prog_name = choice_map.get(code, draft.get("pending_prog_term", "Bölüm"))

        programs = [UserProgram(user_id=user_id, program_name=prog_name, status="confirmed")]
        codes = [UserQualificationCode(user_id=user_id, code=code, source_type="program")]
        gen_code = "3001" if level == "onlisans" else "4001"
        codes.append(UserQualificationCode(user_id=user_id, code=gen_code, source_type="general_2001_3001_4001"))

        draft["programs"] = programs
        draft["qualification_codes"] = codes

        curr_year = get_max_kpss_year()
        await query.edit_message_text(
            f"✅ *{code}* kodu seçildi ({prog_name}).\n\n"
            f"📅 *KPSS Yılı (Adım 2/5)*\n"
            f"Lütfen KPSS sınav yılınızı 4 haneli olarak yazın (Örn: {curr_year}, Geçerli aralık: {MIN_KPSS_YEAR} - {curr_year}):",
            parse_mode="Markdown",
        )
        return STATE_KPSS_YEAR

    elif data == "prog:skip":
        prog_name = draft.get("pending_prog_term", "Bölüm")
        draft["programs"] = [UserProgram(user_id=user_id, program_name=prog_name, status="unresolved")]
        gen_code = "3001" if level == "onlisans" else "4001"
        draft["qualification_codes"] = [
            UserQualificationCode(user_id=user_id, code=gen_code, source_type="general_2001_3001_4001")
        ]

        curr_year = get_max_kpss_year()
        await query.edit_message_text(
            "⚠️ Program kodsuz kaydedildi. İlan eşleştirmelerinde bölüm şartı 'belirsiz' sayılacaktır.\n\n"
            f"📅 *KPSS Yılı (Adım 2/5)*\n"
            f"Lütfen KPSS sınav yılınızı 4 haneli olarak yazın (Örn: {curr_year}, Geçerli aralık: {MIN_KPSS_YEAR} - {curr_year}):",
            parse_mode="Markdown",
        )
        return STATE_KPSS_YEAR

    else:  # prog:retry
        await query.edit_message_text("Lütfen bölüm adınızı tekrar yazın:")
        return STATE_PROGRAM_INPUT


async def program_suggestion(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle program suggestion choice or skip."""
    query = update.callback_query
    await query.answer()

    data = query.data or ""
    draft = context.user_data.setdefault("profile_draft", {})
    user_id = update.effective_user.id
    level = draft.get("education_level", "lisans")

    if data.startswith("sug:"):
        idx = int(data.replace("sug:", ""))
        suggestions = context.user_data.get("cached_suggestions", [])
        chosen_prog = suggestions[idx] if idx < len(suggestions) else draft.get("pending_prog_term", "")

        q_repo = QualificationRepository()
        results = q_repo.search_programs(level, chosen_prog)
        if results:
            matched_name, code, _ = results[0]
            draft["pending_program_entry"] = (matched_name, code)
            await query.edit_message_text(
                f"✅ *{matched_name}* programı *{code}* nitelik koduna sahiptir.\n\nOnaylıyor musunuz?",
                reply_markup=get_confirm_keyboard(confirm_data="cf_prog:yes", reject_data="cf_prog:no"),
                parse_mode="Markdown",
            )
            return STATE_PROGRAM_CONFIRM
        else:
            draft["programs"] = [UserProgram(user_id=user_id, program_name=chosen_prog, status="unresolved")]
            gen_code = "3001" if level == "onlisans" else "4001"
            draft["qualification_codes"] = [
                UserQualificationCode(user_id=user_id, code=gen_code, source_type="general_2001_3001_4001")
            ]
            curr_year = get_max_kpss_year()
            await query.edit_message_text(
                f"📅 *KPSS Yılı (Adım 2/5)*\nLütfen KPSS sınav yılınızı 4 haneli olarak yazın (Örn: {curr_year}, Geçerli aralık: {MIN_KPSS_YEAR} - {curr_year}):",
                parse_mode="Markdown",
            )
            return STATE_KPSS_YEAR

    elif data == "prog:skip":
        prog_name = draft.get("pending_prog_term", "Bölüm")
        draft["programs"] = [UserProgram(user_id=user_id, program_name=prog_name, status="unresolved")]
        gen_code = "3001" if level == "onlisans" else "4001"
        draft["qualification_codes"] = [
            UserQualificationCode(user_id=user_id, code=gen_code, source_type="general_2001_3001_4001")
        ]
        curr_year = get_max_kpss_year()
        await query.edit_message_text(
            "⚠️ Program kodsuz kaydedildi. İlan eşleştirmelerinde bölüm şartı 'belirsiz' sayılacaktır.\n\n"
            f"📅 *KPSS Yılı (Adım 2/5)*\n"
            f"Lütfen KPSS sınav yılınızı 4 haneli olarak yazın (Örn: {curr_year}, Geçerli aralık: {MIN_KPSS_YEAR} - {curr_year}):",
            parse_mode="Markdown",
        )
        return STATE_KPSS_YEAR

    else:
        await query.edit_message_text("Lütfen bölüm adınızı tekrar yazın:")
        return STATE_PROGRAM_INPUT


async def graduate_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle graduate degree department text input."""
    term = (update.message.text or "").strip()
    if not term:
        await update.message.reply_text("Lütfen geçerli bir program adı yazın:")
        return STATE_GRADUATE_INPUT

    draft = context.user_data.setdefault("profile_draft", {})
    user_id = update.effective_user.id
    draft["programs"] = [UserProgram(user_id=user_id, program_name=term, status="unresolved")]
    draft["qualification_codes"] = []  # Graduate degrees have no standard qualification code

    curr_year = get_max_kpss_year()
    await update.message.reply_text(
        f"✅ Program kaydedildi: *{term}*\n\n"
        f"📅 *KPSS Yılı (Adım 2/5)*\n"
        f"Lütfen KPSS sınav yılınızı 4 haneli olarak yazın (Örn: {curr_year}, Geçerli aralık: {MIN_KPSS_YEAR} - {curr_year}):",
        parse_mode="Markdown",
    )
    return STATE_KPSS_YEAR


async def kpss_year_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Validate and store KPSS exam year or handle skip."""
    draft = context.user_data.setdefault("profile_draft", {})

    if update.callback_query:
        query = update.callback_query
        await query.answer()
        # Skipped KPSS
        draft["kpss_records"] = []
        await query.edit_message_text(
            "🌐 *Genel İlanlara İzin (Adım 4/5)*\n\n"
            "Bölüm şartı aramayan genel nitelikli ilanların (2001, 3001, 4001 kodlu kadrolar) eşleştirmede gösterilmesini istiyor musunuz?",
            reply_markup=get_allow_general_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_ALLOW_GENERAL

    raw = (update.message.text or "").strip()
    curr_year = get_max_kpss_year()

    try:
        year = int(raw)
    except ValueError:
        await update.message.reply_text(
            f"⚠️ Lütfen yalnızca 4 haneli tam sayı bir yıl yazın (Örn: {curr_year}, Geçerli aralık: {MIN_KPSS_YEAR} - {curr_year}):",
            reply_markup=get_skip_keyboard(skip_data="skip:kpss", text="⏭️ KPSS Kaydım Yok / Atla"),
        )
        return STATE_KPSS_YEAR

    if not validate_kpss_year(year):
        await update.message.reply_text(
            f"⚠️ Geçersiz KPSS yılı! Yıl {MIN_KPSS_YEAR} ile {curr_year} arasında olmalıdır. Tekrar deneyin:",
            reply_markup=get_skip_keyboard(skip_data="skip:kpss", text="⏭️ KPSS Kaydım Yok / Atla"),
        )
        return STATE_KPSS_YEAR

    draft["pending_kpss_year"] = year
    edu_lvl = draft.get("education_level")

    await update.message.reply_text(
        f"✅ KPSS Yılı: *{year}*\n\n"
        f"{KPSS_TYPE_GUIDE_TEXT}",
        reply_markup=get_kpss_type_keyboard(education_level=edu_lvl, show_cancel=False),
        parse_mode="Markdown",
    )
    return STATE_KPSS_TYPE


async def kpss_type_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Validate and store KPSS score type (via one-tap button or text)."""
    draft = context.user_data.setdefault("profile_draft", {})
    edu_lvl = draft.get("education_level")

    if update.callback_query:
        query = update.callback_query
        await query.answer()
        raw = (query.data or "").replace("kpss_type_pick:", "").strip().upper()
        send_fn = query.edit_message_text
    else:
        raw = (update.message.text or "").strip().upper()
        send_fn = update.message.reply_text

    if not validate_kpss_type(raw):
        await send_fn(
            "⚠️ Geçersiz KPSS puan türü! Lütfen 'P' ve ardından rakam şeklinde girin veya aşağıdan seçin:\n\n"
            f"{KPSS_TYPE_GUIDE_TEXT}",
            reply_markup=get_kpss_type_keyboard(education_level=edu_lvl, show_cancel=False),
            parse_mode="Markdown",
        )
        return STATE_KPSS_TYPE

    draft["pending_kpss_type"] = raw
    year = draft.get("pending_kpss_year", get_max_kpss_year())

    await send_fn(
        f"✅ Puan Türü: *{raw}*\n\n"
        f"📊 *KPSS Puanı (Adım 3/5)*\n"
        f"Lütfen *{year} {raw}* puanınızı yazın (Örn: *82.5* veya *76,40*).\n"
        "Puan belirtmek istemiyorsanız aşağıdaki düğmeyle atlayabilirsiniz:",
        reply_markup=get_skip_keyboard(skip_data="skip:score", text="⏭️ Puan Belirtmek İstemiyorum / Atla"),
        parse_mode="Markdown",
    )
    return STATE_KPSS_SCORE


async def kpss_score_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Store KPSS score or handle skip button and ask if user wants to add another KPSS record."""
    draft = context.user_data.setdefault("profile_draft", {})
    user_id = update.effective_user.id
    score: float | None = None

    if update.callback_query:
        query = update.callback_query
        await query.answer()
        score = None
        send_fn = query.edit_message_text
    else:
        raw = (update.message.text or "").strip().replace(",", ".")
        try:
            val = float(raw)
            if not (0.0 <= val <= 100.0):
                await update.message.reply_text("⚠️ KPSS puanı 0 ile 100 arasında olmalıdır. Lütfen tekrar girin:")
                return STATE_KPSS_SCORE
            score = round(val, 2)
        except ValueError:
            await update.message.reply_text(
                "⚠️ Geçersiz puan formatı! Örnek: *85.5* veya düğmeye tıklayarak atlayabilirsiniz.",
                reply_markup=get_skip_keyboard(skip_data="skip:score", text="⏭️ Puan Belirtmek İstemiyorum / Atla"),
                parse_mode="Markdown",
            )
            return STATE_KPSS_SCORE
        send_fn = update.message.reply_text

    records = draft.setdefault("kpss_records", [])
    rec = UserKPSS(
        user_id=user_id,
        kpss_year=draft.get("pending_kpss_year", 2024),
        kpss_type=draft.get("pending_kpss_type"),
        kpss_score=score,
    )
    records.append(rec)

    score_str = f"{score:.2f}" if score is not None else "Puansız"
    await send_fn(
        f"✅ KPSS Sınav Kaydı Eklendi:\n• *{rec.kpss_year} {rec.kpss_type}* (Puan: {score_str})\n\n"
        "Farklı bir yıl veya puan türünde başka bir KPSS kaydı eklemek istiyor musunuz?",
        reply_markup=get_kpss_more_keyboard(),
        parse_mode="Markdown",
    )
    return STATE_KPSS_MORE


async def kpss_more_choice(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle adding another KPSS record or continuing."""
    query = update.callback_query
    await query.answer()
    data = query.data or ""
    curr_year = get_max_kpss_year()

    if data == "kpss:add_more":
        await query.edit_message_text(
            f"📅 *Yeni KPSS Sınav Yılı*\n\n"
            f"Lütfen diğer KPSS sınav yılınızı 4 haneli olarak yazın (Örn: 2022, Geçerli aralık: {MIN_KPSS_YEAR} - {curr_year}):",
            parse_mode="Markdown",
        )
        return STATE_KPSS_YEAR
    else:  # kpss:continue
        await query.edit_message_text(
            "🌐 *Genel İlanlara İzin (Adım 4/5)*\n\n"
            "Bölüm şartı aramayan genel nitelikli ilanların (2001, 3001, 4001 kodlu kadrolar) eşleştirmede gösterilmesini istiyor musunuz?",
            reply_markup=get_allow_general_keyboard(),
            parse_mode="Markdown",
        )
        return STATE_ALLOW_GENERAL


async def allow_general_selected(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Handle allow_general decision."""
    query = update.callback_query
    await query.answer()

    data = query.data or ""
    allow_gen = data == "gen:yes"
    draft = context.user_data.setdefault("profile_draft", {})
    draft["allow_general"] = allow_gen

    ans_str = "Evet (Genel ilanlar dahil)" if allow_gen else "Hayır (Yalnızca alana özel)"
    await query.edit_message_text(
        f"✅ Genel ilan izni: *{ans_str}*\n\n"
        "🗺️ *Şehir Tercihleri (Adım 5/5)*\n\n"
        "Lütfen çalışmak istediğiniz il veya illeri virgülle ayırarak yazın (Örn: *Ankara, İstanbul, İzmir*).\n"
        "Tüm illeri tek seferde seçmek için *Tümü* yazabilirsiniz:",
        parse_mode="Markdown",
    )
    return STATE_CITIES_INPUT


async def cities_input(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Validate and summarize user city selections."""
    raw_text = (update.message.text or "").strip()
    if not raw_text:
        await update.message.reply_text("Lütfen en az bir şehir adı veya 'Tümü' yazın:")
        return STATE_CITIES_INPUT

    city_service = CityService()
    valid_cities, invalid_tokens, is_all = city_service.parse_and_validate(raw_text)

    if invalid_tokens:
        inv_str = ", ".join(f"'{t}'" for t in invalid_tokens)
        await update.message.reply_text(
            f"⚠️ Şu şehir adları tanınamadı: {inv_str}\n\n"
            "Lütfen il adlarını kontrol ederek tekrar yazın (Örn: *Ankara, Eskişehir* veya *Tümü*):",
            parse_mode="Markdown",
        )
        return STATE_CITIES_INPUT

    if not valid_cities and not is_all:
        await update.message.reply_text("Lütfen geçerli bir il adı veya 'Tümü' yazın:")
        return STATE_CITIES_INPUT

    draft = context.user_data.setdefault("profile_draft", {})
    draft["pending_cities"] = valid_cities
    draft["pending_is_all"] = is_all

    if is_all:
        cities_summary = "*Tümü (81 İlin Tamamı)*"
    else:
        cities_summary = ", ".join(valid_cities[:15]) + ("..." if len(valid_cities) > 15 else "")

    await update.message.reply_text(
        f"📍 *Seçilen İller ({len(valid_cities)} İl):*\n{cities_summary}\n\n"
        "Şehir tercihlerinizi onaylıyor musunuz?",
        reply_markup=get_confirm_keyboard(confirm_data="cf_city:yes", reject_data="cf_city:no"),
        parse_mode="Markdown",
    )
    return STATE_CITIES_CONFIRM


async def cities_confirm(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    """Finalize and atomically persist the complete profile."""
    query = update.callback_query
    await query.answer()

    data = query.data or ""
    draft = context.user_data.get("profile_draft", {})
    user_id = update.effective_user.id

    if data == "cf_city:no":
        await query.edit_message_text(
            "Lütfen şehir tercihlerinizi tekrar yazın (Örn: *Ankara, İzmir* veya *Tümü*):",
        )
        return STATE_CITIES_INPUT

    # Build relational models
    pending_cities = draft.get("pending_cities", [])
    is_all = draft.get("pending_is_all", False)
    cities = [UserCity(user_id=user_id, city_name=c, is_all=is_all) for c in pending_cities]

    profile = Profile(
        user_id=user_id,
        education_level=draft["education_level"],
        high_school_type=draft.get("high_school_type"),
        allow_general=draft.get("allow_general", True),
        programs=draft.get("programs", []),
        cities=cities,
        qualification_codes=draft.get("qualification_codes", []),
        kpss_records=draft.get("kpss_records", []),
    )

    # Atomic write to SQLite
    user_repo = UserRepository()
    user_repo.save_profile(profile)
    logger.info("Profile atomically saved for user %s", user_id)

    # Clear memory draft
    context.user_data.clear()

    summary_text = format_profile_summary(profile)
    success_msg = (
        "🎉 *Tebrikler! Profiliniz Başarıyla Kaydedildi.*\n\n"
        f"{summary_text}\n\n"
        "İlanları görüntülemek için */ilanlar* komutunu çalıştırabilirsiniz."
    )
    await query.edit_message_text(
        success_msg,
        reply_markup=get_main_menu_keyboard(has_profile=True),
        parse_mode="Markdown",
    )
    return ConversationHandler.END


def get_profile_conversation_handler() -> ConversationHandler:
    """Build the ConversationHandler for profile setup and modifications."""
    return ConversationHandler(
        entry_points=[
            CommandHandler("profil", profile_entry),
            CallbackQueryHandler(profile_entry, pattern=r"^menu:profile$"),
        ],
        states={
            STATE_EDU_LEVEL: [CallbackQueryHandler(edu_level_selected, pattern=r"^edu:")],
            STATE_HIGH_SCHOOL_TYPE: [CallbackQueryHandler(high_school_type_selected, pattern=r"^hs:")],
            STATE_MESLEK_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, meslek_input)],
            STATE_MESLEK_CONFIRM: [CallbackQueryHandler(meslek_confirm, pattern=r"^cf_meslek:")],
            STATE_PROGRAM_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, program_input)],
            STATE_PROGRAM_CONFIRM: [CallbackQueryHandler(program_confirm, pattern=r"^cf_prog:")],
            STATE_PROGRAM_SELECT_CODE: [CallbackQueryHandler(program_select_code, pattern=r"^(code:|prog:)")],
            STATE_PROGRAM_SUGGESTION: [CallbackQueryHandler(program_suggestion, pattern=r"^(sug:|prog:)")],
            STATE_GRADUATE_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, graduate_input)],
            STATE_KPSS_YEAR: [
                CallbackQueryHandler(kpss_year_input, pattern=r"^skip:kpss$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, kpss_year_input),
            ],
            STATE_KPSS_TYPE: [
                CallbackQueryHandler(kpss_type_input, pattern=r"^kpss_type_pick:"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, kpss_type_input),
            ],
            STATE_KPSS_SCORE: [
                CallbackQueryHandler(kpss_score_input, pattern=r"^skip:score$"),
                MessageHandler(filters.TEXT & ~filters.COMMAND, kpss_score_input),
            ],
            STATE_KPSS_MORE: [CallbackQueryHandler(kpss_more_choice, pattern=r"^kpss:")],
            STATE_ALLOW_GENERAL: [CallbackQueryHandler(allow_general_selected, pattern=r"^gen:")],
            STATE_CITIES_INPUT: [MessageHandler(filters.TEXT & ~filters.COMMAND, cities_input)],
            STATE_CITIES_CONFIRM: [CallbackQueryHandler(cities_confirm, pattern=r"^cf_city:")],
        },
        fallbacks=[
            CommandHandler("iptal", cancel_command),
            CallbackQueryHandler(cancel_command, pattern=r"^menu:cancel$"),
        ],
        allow_reentry=True,
        per_user=True,
        per_chat=True,
    )
