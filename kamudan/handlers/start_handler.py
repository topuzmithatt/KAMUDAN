"""Handler for the /start command."""

from __future__ import annotations

import asyncio
import contextlib
import datetime
import html
import io
import logging
import re
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from kamudan.config import EDUCATION_LEVELS
from kamudan.handlers.ilanlar_handler import (
    _pretty_institution,
    extract_job_links_and_meta,
    fetch_sbb_pdf_bytes,
)
from kamudan.keyboards.profile_keyboards import get_main_menu_keyboard
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.user_repository import UserRepository

logger = logging.getLogger(__name__)


def format_profile_summary(profile) -> str:
    """Format full user profile as a readable markdown text."""
    edu_name = EDUCATION_LEVELS.get(profile.education_level, profile.education_level)
    lines = [
        "📋 *Mevcut Profiliniz:*",
        f"• *Eğitim Düzeyi:* {edu_name}",
    ]
    if profile.high_school_type:
        hs_name = "Düz Lise" if profile.high_school_type == "duz" else "Meslek Lisesi"
        lines.append(f"• *Lise Türü:* {hs_name}")

    if profile.programs:
        progs_str = ", ".join(p.program_name for p in profile.programs)
        lines.append(f"• *Bölüm / Alan:* {progs_str}")

    if profile.qualification_codes:
        codes_str = ", ".join(sorted(profile.all_codes))
        lines.append(f"• *Nitelik Kodları:* {codes_str}")
    else:
        lines.append("• *Nitelik Kodları:* Tanımlı kod yok (Belirsiz eşleşir)")

    if profile.kpss_records:
        kpss_items = []
        for rec in profile.kpss_records:
            score_str = f"{rec.kpss_score:.2f}" if rec.kpss_score is not None else "Puansız"
            type_str = f" {rec.kpss_type}" if rec.kpss_type else " (Türü Belirtilmemiş)"
            kpss_items.append(f"{rec.kpss_year}{type_str} - {score_str}")
        lines.append(f"• *KPSS Kayıtları:* {', '.join(kpss_items)}")
    elif profile.kpss_year:
        kpss_score_str = f"{profile.kpss_score:.2f}" if profile.kpss_score is not None else "Belirtilmedi"
        lines.append(f"• *KPSS:* {profile.kpss_year} ({kpss_score_str})")
    else:
        lines.append("• *KPSS Kayıtları:* Kayıt yok")

    gen_str = "Evet (Tüm genel ilanlar)" if profile.allow_general else "Hayır (Yalnızca alana özel)"
    lines.append(f"• *Genel İlanlara İzin:* {gen_str}")

    if profile.has_all_cities:
        lines.append("• *Şehir Tercihi:* Tümü (81 İl)")
    elif profile.cities:
        c_names = ", ".join(sorted(profile.city_names))
        lines.append(f"• *Şehir Tercihi:* {c_names}")
    else:
        lines.append("• *Şehir Tercihi:* Belirtilmedi")

    if getattr(profile, "birth_year", None) is not None:
        age = datetime.date.today().year - int(profile.birth_year)
        lines.append(f"• *Doğum Yılı:* {profile.birth_year} ({age} yaş)")
    if getattr(profile, "has_yds", None) is not None:
        if profile.has_yds is False:
            lines.append("• *YDS / YÖKDİL:* Yok")
        elif profile.yds_score is not None:
            lines.append(f"• *YDS / YÖKDİL:* {profile.yds_score:.1f}")
        else:
            lines.append("• *YDS / YÖKDİL:* Var (Puan belirtilmedi)")
    if getattr(profile, "driver_licenses", None) is not None:
        if len(profile.driver_licenses) == 0:
            lines.append("• *Sürücü Belgesi (Ehliyet):* Yok")
        else:
            lines.append(f"• *Sürücü Belgesi (Ehliyet):* {', '.join(profile.driver_licenses)}")
    if getattr(profile, "gender", None):
        lines.append(f"• *Cinsiyet:* {'Erkek' if profile.gender == 'erkek' else 'Kadın'}")
    if getattr(profile, "experience_years", None) is not None:
        lines.append(f"• *Mesleki Deneyim:* {profile.experience_years} yıl")
    if getattr(profile, "accepts_shift", None) is not None:
        lines.append(f"• *Vardiyalı / Nöbetli Çalışma:* {'Kabul' if profile.accepts_shift else 'İstemiyor'}")
    if getattr(profile, "accepts_travel", None) is not None:
        lines.append(f"• *Seyahat / Arazi Çalışması:* {'Kabul' if profile.accepts_travel else 'İstemiyor'}")
    if getattr(profile, "military_status", None):
        mil_map = {"yapildi_muaf": "Yapıldı / Muaf", "tecilli": "Tecilli", "yapilmadi": "Yapılmadı"}
        lines.append(f"• *Askerlik:* {mil_map.get(profile.military_status, profile.military_status)}")
    if getattr(profile, "is_formal_student", None) is not None:
        lines.append(f"• *Örgün Öğrenci:* {'Evet' if profile.is_formal_student else 'Hayır'}")
    if getattr(profile, "height_cm", None) or getattr(profile, "weight_kg", None):
        h_s = f"{profile.height_cm} cm" if profile.height_cm else "-"
        w_s = f"{profile.weight_kg} kg" if profile.weight_kg else "-"
        lines.append(f"• *Boy / Kilo:* {h_s} / {w_s}")
    if getattr(profile, "certificates", None) is not None:
        cert_map = {
            "ozel_guvenlik_silahli": "Silahlı Özel Güvenlik",
            "ozel_guvenlik_silahsiz": "Silahsız Özel Güvenlik",
            "meb_bilgisayar": "MEB Bilgisayar/Daktilo",
            "src": "SRC/Psikoteknik",
            "avukatlik_ruhsati": "Avukatlık Ruhsatı",
        }
        if len(profile.certificates) == 0:
            lines.append("• *Özel Belgeler:* Yok")
        else:
            c_lbls = [cert_map.get(c, c) for c in profile.certificates]
            lines.append(f"• *Özel Belgeler:* {', '.join(c_lbls)}")

    return "\n".join(lines)


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /start command safely and idempotently (including deep links like /start pdf_<job_id>)."""
    user = update.effective_user
    if not user:
        return

    # Deep link: /start pdf_<job_id> -> delete the /start command message immediately and send official SBB PDF cleanly
    args = getattr(context, "args", None) or []
    if args and update.message:
        m_pdf = re.fullmatch(r"pdf_(\d+)", str(args[0]).strip())
        if m_pdf:
            # Remove the user's /start message from chat so it never clutters the conversation
            with contextlib.suppress(Exception):
                await update.message.delete()

            job_id_target = int(m_pdf.group(1))
            target_job = None
            for j in JobRepository().list_all_jobs(include_quarantined=False):
                if j.id == job_id_target:
                    target_job = j
                    break

            chat_id = update.effective_chat.id if update.effective_chat else user.id
            bot = getattr(context, "bot", None)

            if not target_job:
                if bot and hasattr(bot, "send_message"):
                    await bot.send_message(chat_id=chat_id, text="⚠️ İlgili ilan bulunamadı veya kaldırılmış.")
                else:
                    await update.message.reply_text("⚠️ İlgili ilan bulunamadı veya kaldırılmış.")
                return

            pdf_bytes, filename = await asyncio.to_thread(fetch_sbb_pdf_bytes, target_job)
            if pdf_bytes:
                _, basv_u, edev_u, _ = extract_job_links_and_meta(target_job)
                apply_u = edev_u or basv_u
                cap_lines = [
                    f"📄 <b>{html.escape(_pretty_institution(target_job.institution))}</b>",
                    html.escape(target_job.title or ""),
                ]
                if apply_u:
                    cap_lines.append(f'🔗 <a href="{html.escape(apply_u, quote=True)}">Başvuru</a>')
                close_markup = InlineKeyboardMarkup(
                    [[InlineKeyboardButton("✖️ Kapat", callback_data=f"ilan_del:{user.id}")]]
                )
                if bot and hasattr(bot, "send_document"):
                    await bot.send_document(
                        chat_id=chat_id,
                        document=io.BytesIO(pdf_bytes),
                        filename=filename,
                        caption="\n".join(cap_lines)[:1024],
                        parse_mode="HTML",
                        reply_markup=close_markup,
                    )
                else:
                    await update.message.reply_document(
                        document=io.BytesIO(pdf_bytes),
                        filename=filename,
                        caption="\n".join(cap_lines)[:1024],
                        parse_mode="HTML",
                        reply_markup=close_markup,
                    )
            else:
                err_txt = f"⚠️ <b>{html.escape(_pretty_institution(target_job.institution))}</b> ilanının PDF dosyasına şu an ulaşılamıyor."
                if bot and hasattr(bot, "send_message"):
                    await bot.send_message(chat_id=chat_id, text=err_txt, parse_mode="HTML")
                else:
                    await update.message.reply_text(err_txt, parse_mode="HTML")
            return

    user_repo = UserRepository()
    # Idempotently register/update user; NEVER deletes profile data on re-run
    db_user, is_new = user_repo.get_or_create_user(
        telegram_id=user.id,
        username=user.username,
        first_name=user.first_name,
        last_name=user.last_name,
    )
    logger.info("User accessed /start: %s (new: %s)", user.id, is_new)

    has_profile = user_repo.has_profile(user.id)

    if has_profile:
        profile = user_repo.get_profile(user.id)
        summary = format_profile_summary(profile)
        msg = (
            f"👋 Merhaba, {user.first_name}!\n\n"
            "KAMUDAN botuna tekrar hoş geldiniz. Kamu personeli alım ilanlarını profilinize göre takip edebilirsiniz.\n\n"
            f"{summary}\n\n"
            "Aşağıdaki menüden dilediğiniz işlemi seçebilirsiniz:"
        )
        keyboard = get_main_menu_keyboard(has_profile=True)
    else:
        msg = (
            f"👋 Merhaba, {user.first_name}!\n\n"
            "🏛️ *KAMUDAN Botuna Hoş Geldiniz!*\n"
            "Bu bot, Türkiye'deki kamu personeli alım ilanlarını takip eder, profilinizle (eğitim düzeyi, bölüm, nitelik kodları, KPSS puanı ve şehir) eşleştirerek size en uygun ilanları listeler.\n\n"
            "İlanları görüntüleyebilmek ve eşleştirme yapabilmek için öncelikle profilinizi oluşturmanız gerekmektedir.\n\n"
            "Başlamak için */profil* komutunu gönderebilir veya aşağıdaki düğmeye tıklayabilirsiniz:"
        )
        keyboard = get_main_menu_keyboard(has_profile=False)

    if update.callback_query:
        await update.callback_query.answer()
        await update.callback_query.edit_message_text(
            text=msg,
            reply_markup=keyboard,
            parse_mode="Markdown",
        )
    elif update.message:
        await update.message.reply_text(
            text=msg,
            reply_markup=keyboard,
            parse_mode="Markdown",
        )
