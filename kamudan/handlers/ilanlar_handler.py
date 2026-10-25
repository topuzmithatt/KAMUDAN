"""Handler for /ilanlar command and interactive job listing browser."""

from __future__ import annotations

import datetime
import html
import json
import logging
import math
from typing import Any

from telegram import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Update,
)
from telegram.ext import ContextTypes

from kamudan.config import KAMUDAN_DB
from kamudan.matching import MatchingEngine
from kamudan.models import (
    Job,
    JobPosition,
    MatchResult,
    MatchingStatus,
    Profile,
)
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.repositories.user_repository import UserRepository

logger = logging.getLogger(__name__)

PAGE_SIZE = 5
MAX_TELEGRAM_MSG_LEN = 4000


def split_telegram_message(text: str, max_length: int = MAX_TELEGRAM_MSG_LEN) -> list[str]:
    """Split a long markdown message into chunks that fit within Telegram limits."""
    if len(text) <= max_length:
        return [text]

    chunks: list[str] = []
    lines = text.split("\n")
    current_chunk: list[str] = []
    current_len = 0

    for line in lines:
        line_len = len(line) + 1  # newline
        if current_len + line_len > max_length:
            if current_chunk:
                chunks.append("\n".join(current_chunk))
                current_chunk = []
                current_len = 0
            # If a single line exceeds max_length
            if line_len > max_length:
                chunks.append(line[:max_length])
                line = line[max_length:]
        current_chunk.append(line)
        current_len += len(line) + 1

    if current_chunk:
        chunks.append("\n".join(current_chunk))

    return chunks


def _format_matched_fields(res: MatchResult) -> str:
    """Format matched fields in user-friendly Turkish."""
    if not res.matched_fields:
        return "Yok"

    mapping = {
        "education": "Öğrenim Koşulu",
        "kpss": "KPSS Yıl / Tür / Puan",
        "city": "Şehir Tercihi",
    }
    items = []
    for f in res.matched_fields:
        label = mapping.get(f, f)
        # If there is program match evidence, note it
        if f == "education":
            prog_note = next((n for n in res.evidence_notes if n.startswith("program adı eşleşti: ")), None)
            if prog_note:
                label += f" ({prog_note})"
        items.append(label)

    return ", ".join(items)


def _format_unverified_conflicted_fields(res: MatchResult) -> str:
    """Format uncertain and conflicted fields."""
    unv_conf = []
    mapping = {
        "education": "Öğrenim Şartı (Belirsiz / UNRESOLVED)",
        "education_level": "Eğitim Düzeyi Farkı",
        "education_code": "Eksik Nitelik Kodu",
        "kpss": "KPSS Yıl / Puan Türü Uyuşmuyor veya Eksik",
        "kpss_score": "KPSS Puanı Girilmemiş veya Yetersiz",
        "city": "Şehir Tercihi Uyuşmuyor veya Belirtilmemiş",
        "no_higher_education": "Yükseköğretim Mezunu Olmama Şartı",
    }
    for f in res.unverified_fields:
        if f == "kpss":
            if any("KPSS kaydınız yok" in n for n in res.evidence_notes):
                unv_conf.append("Belirsiz: KPSS kaydınız yok, /profil veya /durum ile ekleyin")
            elif any("KPSS puan türünüz kayıtlı değil" in n for n in res.evidence_notes):
                unv_conf.append("Belirsiz: KPSS puan türünüz kayıtlı değil, /durum ile ekleyin")
            else:
                unv_conf.append(f"Belirsiz: {mapping.get(f, f)}")
        else:
            unv_conf.append(f"Belirsiz: {mapping.get(f, f)}")

    for f in res.conflicted_fields:
        if f == "kpss":
            kpss_note = next((n for n in res.evidence_notes if "istiyor, kaydınız" in n), None)
            if kpss_note:
                unv_conf.append(f"Uyumsuz: {kpss_note.rstrip('.')}")
            else:
                unv_conf.append(f"Uyumsuz: {mapping.get(f, f)}")
        else:
            unv_conf.append(f"Uyumsuz: {mapping.get(f, f)}")

    return ", ".join(unv_conf) if unv_conf else "Yok"


def _format_uncontrolled_conditions(pos: JobPosition) -> str:
    """Format summary of unverified conditions (gender, health, certificates, etc.) with bullet points."""
    raw_list = pos.uncontrolled_conditions
    if not raw_list and pos.general_conditions:
        try:
            gc = json.loads(pos.general_conditions)
            if isinstance(gc, dict) and gc.get("uncontrolled_conditions"):
                raw_list = gc["uncontrolled_conditions"]
        except Exception:
            pass

    if not raw_list:
        return "ilan metninde tespit edilmedi"

    items: list[str] = []
    for cond in raw_list:
        if isinstance(cond, str):
            items.append(f"• {cond}")
        elif hasattr(cond, "raw_text") and cond.raw_text:
            items.append(f"• {cond.raw_text}")
        elif hasattr(cond, "type"):
            items.append(f"• {cond.type}")

    return "\n".join(items) if items else "ilan metninde tespit edilmedi"


def format_position_card(job: Job, pos: JobPosition, res: MatchResult, index_on_page: int) -> str:
    """Format an individual position into a clean, informative Telegram card using HTML."""
    matched_str = _format_matched_fields(res)
    unv_conf_str = _format_unverified_conflicted_fields(res)
    uncontrolled_str = _format_uncontrolled_conditions(pos)

    inst_str = job.institution if (job.institution and job.institution.strip()) else "belirtilmemiş"
    end_str = job.application_end if (job.application_end and job.application_end.strip()) else "belirtilmemiş"
    city_str = pos.city if (pos.city and pos.city.strip()) else "belirtilmemiş"
    quota_str = str(pos.quota) if pos.quota is not None else "belirtilmemiş"
    card_title = pos.advertisement_title or pos.title

    # Link formatting
    if job.link and job.link.strip():
        link_str = f'<a href="{html.escape(job.link, quote=True)}">İlana Git</a>'
    else:
        link_str = "belirtilmemiş"

    # KPSS line when not required
    if not getattr(pos, "kpss_required", True) or (pos.kpss_type is None and pos.kpss_year is None):
        kpss_line = "📊 <b>KPSS:</b> aranmıyor\n"
    else:
        kpss_line = ""

    # Status icon (simplified without nested parentheses)
    if res.status == MatchingStatus.ESLESIYOR:
        status_badge = "🟢 Eşleşen"
    elif res.status in (MatchingStatus.BELIRSIZ, MatchingStatus.INCELEME_GEREKLI):
        status_badge = "🟡 Doğrulanamayan"
    else:
        status_badge = "🔴 Uyumsuz"

    if uncontrolled_str.startswith("• "):
        uncontrolled_section = f"📋 <b>Kontrol Edilmeyen Şartlar:</b>\n{html.escape(uncontrolled_str)}\n"
    else:
        uncontrolled_section = f"📋 <b>Kontrol Edilmeyen Şartlar:</b> {html.escape(uncontrolled_str)}\n"

    card = (
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"<b>{index_on_page}. {html.escape(card_title)}</b> ({status_badge})\n"
        f"🏢 <b>Kurum:</b> {html.escape(inst_str)}\n"
        f"📅 <b>Son Başvuru:</b> {html.escape(end_str)}\n"
        f"📍 <b>İl:</b> {html.escape(city_str)}\n"
        f"👥 <b>Kontenjan:</b> {html.escape(quota_str)}\n"
        f"{kpss_line}"
        f"🔗 <b>Kaynak Linki:</b> {link_str}\n"
        f"✅ <b>Eşleşen Alanlar:</b> {html.escape(matched_str)}\n"
        f"⚠️ <b>Belirsiz/Çelişen Alanlar:</b> {html.escape(unv_conf_str)}\n"
        f"{uncontrolled_section}"
        f"💬 <b>Açıklama:</b> {html.escape(res.explanation)}\n"
    )
    return card


def format_position_detail(job: Job, pos: JobPosition) -> str:
    """Format detailed view showing raw condition lines and full uncontrolled condition list in HTML."""
    inst_str = job.institution if (job.institution and job.institution.strip()) else "belirtilmemiş"
    end_str = job.application_end if (job.application_end and job.application_end.strip()) else "belirtilmemiş"
    city_str = pos.city if (pos.city and pos.city.strip()) else "belirtilmemiş"
    quota_str = str(pos.quota) if pos.quota is not None else "belirtilmemiş"

    # Extract raw condition lines
    raw_lines: list[str] = []
    if pos.general_conditions:
        try:
            gc = json.loads(pos.general_conditions)
            if isinstance(gc, dict) and gc.get("raw_cleaned_text"):
                raw_lines = [line.strip() for line in gc["raw_cleaned_text"].split("\n") if line.strip()]
        except Exception:
            pass

    if not raw_lines and pos.source_evidences:
        for ev in pos.source_evidences:
            if ev.raw_quote:
                raw_lines.append(ev.raw_quote)

    raw_text_display = "\n".join(f"• {line}" for line in raw_lines[:15]) if raw_lines else "Ham koşul metni bulunamadı."
    if len(raw_lines) > 15:
        raw_text_display += f"\n• ... (+{len(raw_lines) - 15} satır daha)"

    # Full uncontrolled conditions list
    uncontrolled_display: list[str] = []
    raw_uncontrolled = pos.uncontrolled_conditions
    if not raw_uncontrolled and pos.general_conditions:
        try:
            gc = json.loads(pos.general_conditions)
            if isinstance(gc, dict) and gc.get("uncontrolled_conditions"):
                raw_uncontrolled = gc["uncontrolled_conditions"]
        except Exception:
            pass

    if raw_uncontrolled:
        for c in raw_uncontrolled:
            if isinstance(c, str):
                uncontrolled_display.append(f"• {c}")
            elif hasattr(c, "raw_text") and c.raw_text:
                uncontrolled_display.append(f"• {c.raw_text}")
    uncontrolled_str = "\n".join(uncontrolled_display) if uncontrolled_display else "ilan metninde tespit edilmedi."

    card_title = pos.advertisement_title or pos.title

    detail_msg = (
        "🔍 <b>POZİSYON DETAYI</b>\n\n"
        f"📌 <b>Başlık:</b> {html.escape(card_title)}\n"
        f"💼 <b>Unvan:</b> {html.escape(pos.title)}\n"
        f"🏢 <b>Kurum:</b> {html.escape(inst_str)}\n"
        f"📅 <b>Son Başvuru:</b> {html.escape(end_str)}\n"
        f"📍 <b>İl:</b> {html.escape(city_str)} | 👥 <b>Kontenjan:</b> {html.escape(quota_str)}\n\n"
        "📄 <b>İlanın Ham Koşul Satırları:</b>\n"
        f"{html.escape(raw_text_display)}\n\n"
        "📋 <b>Kontrol Edilmeyen Şartların Tam Listesi:</b>\n"
        f"{html.escape(uncontrolled_str)}\n\n"
        "⚠️ <b>Önemli Hatırlatma:</b> Bu şartlar bot tarafından otomatik denetlenememektedir; başvuru yapmadan önce resmî ilan metnini mutlaka kendiniz inceleyiniz."
    )
    return detail_msg


def is_job_expired(application_end: str | None) -> bool:
    """Check if application deadline has passed."""
    if not application_end or not application_end.strip() or application_end == "belirtilmemiş":
        return False

    try:
        now_date = datetime.datetime.now(datetime.timezone.utc).date()
        # Handle ISO format or YYYY-MM-DD
        end_clean = application_end.strip()[:10]
        end_date = datetime.date.fromisoformat(end_clean)
        return end_date < now_date
    except Exception:
        return False


def get_job_sort_key(job: Job) -> tuple[int, str]:
    """Sort positions: nearest deadline first, dateless positions last."""
    if not job.application_end or not job.application_end.strip() or job.application_end == "belirtilmemiş":
        return (1, "9999-99-99")
    return (0, job.application_end.strip())


class IlanlarService:
    """Service to evaluate, filter, and paginate job postings for a given user profile."""

    def __init__(self, db_path: str | None = None) -> None:
        from kamudan import config
        self.db_path = db_path or config.KAMUDAN_DB
        self.user_repo = UserRepository(self.db_path)
        self.job_repo = JobRepository(self.db_path)
        self.qual_repo = QualificationRepository(self.db_path)
        self.matching_engine = MatchingEngine()

    def get_user_profile(self, user_id: int) -> Profile | None:
        return self.user_repo.get_profile(user_id)

    def evaluate_all_jobs(
        self, profile: Profile
    ) -> tuple[list[tuple[Job, JobPosition, MatchResult]], list[tuple[Job, JobPosition, MatchResult]], list[tuple[Job, JobPosition, MatchResult]], int, int]:
        """
        Evaluate all non-quarantined jobs against profile.
        Returns:
            (matched_items, unverified_items, incompatible_items, hidden_general_count, expired_count)
        """
        jobs = self.job_repo.list_all_jobs(include_quarantined=False)

        # Sort jobs by nearest deadline first, dateless at end
        jobs.sort(key=get_job_sort_key)

        matched_items: list[tuple[Job, JobPosition, MatchResult]] = []
        unverified_items: list[tuple[Job, JobPosition, MatchResult]] = []
        incompatible_items: list[tuple[Job, JobPosition, MatchResult]] = []
        hidden_general_count = 0
        expired_count = 0

        general_codes = {"2001", "3001", "4001"}

        for job in jobs:
            # Check expired
            if is_job_expired(job.application_end):
                expired_count += len(job.positions)
                continue

            for pos in job.positions:
                # If allow_general is False, hide positions requiring 2001, 3001, 4001
                if not profile.allow_general:
                    if any(c in general_codes for c in pos.qualification_codes):
                        hidden_general_count += 1
                        continue

                res = self.matching_engine.match(profile, pos)
                if res.status == MatchingStatus.ESLESIYOR:
                    matched_items.append((job, pos, res))
                elif res.status in (MatchingStatus.BELIRSIZ, MatchingStatus.INCELEME_GEREKLI):
                    unverified_items.append((job, pos, res))
                else:
                    incompatible_items.append((job, pos, res))

        return matched_items, unverified_items, incompatible_items, hidden_general_count, expired_count


async def ilanlar_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle /ilanlar command."""
    user = update.effective_user
    if not user:
        return

    user_id = user.id
    service = IlanlarService()
    profile = service.get_user_profile(user_id)

    if profile is None:
        msg = (
            "⚠️ <b>Profil Bulunamadı</b>\n\n"
            "İlanları eşleştirebilmek için lütfen önce profilinizi oluşturun. "
            "Profilinizi oluşturmak için /profil komutunu kullanabilirsiniz."
        )
        keyboard = InlineKeyboardMarkup(
            [[InlineKeyboardButton("📝 Profil Oluştur", callback_data="start_profil")]]
        )
        if update.message:
            await update.message.reply_text(msg, reply_markup=keyboard, parse_mode="HTML")
        elif update.callback_query:
            await update.callback_query.message.reply_text(msg, reply_markup=keyboard, parse_mode="HTML")
        return

    await render_ilanlar_page(
        update=update,
        context=context,
        user_id=user_id,
        page=1,
        show_incompatible=False,
        is_edit=False,
    )


async def render_ilanlar_page(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    page: int,
    show_incompatible: bool,
    is_edit: bool = False,
) -> None:
    """Render a paginated page of job listings in HTML."""
    service = IlanlarService()
    profile = service.get_user_profile(user_id)
    if profile is None:
        return

    matched, unverified, incompatible, hidden_general, expired_count = service.evaluate_all_jobs(profile)

    # Determine items to display
    # Section order: Eşleşenler, Doğrulanamayanlar, (and Uyumsuzlar if show_incompatible)
    display_items: list[tuple[str, Job, JobPosition, MatchResult]] = []
    for item in matched:
        display_items.append(("Eşleşenler", item[0], item[1], item[2]))
    for item in unverified:
        display_items.append(("Doğrulanamayanlar", item[0], item[1], item[2]))
    if show_incompatible:
        for item in incompatible:
            display_items.append(("Uyumsuzlar", item[0], item[1], item[2]))

    total_items = len(display_items)
    total_pages = max(1, math.ceil(total_items / PAGE_SIZE))
    page = max(1, min(page, total_pages))

    # Build header text
    header_parts = ["📋 <b>KAMU PERSONELİ ALIM İLANLARI</b>\n"]

    # Warning if user has any KPSS record with empty type
    has_empty_kpss_type = any(
        r.kpss_type is None or not str(r.kpss_type).strip()
        for r in profile.kpss_records
    )
    if has_empty_kpss_type:
        header_parts.append(
            "⚠️ <i>Profilinizde puan türü belirtilmemiş KPSS kaydı bulunmaktadır. İlanların doğru değerlendirilmesi için lütfen /durum menüsünden puan türünüzü ekleyin.</i>\n"
        )

    if hidden_general > 0:
        header_parts.append(f"ℹ️ <i>{hidden_general} genel kodlu (2001/3001/4001) ilan tercihiniz doğrultusunda gizlendi.</i>")
    if expired_count > 0:
        header_parts.append(f"ℹ️ <i>{expired_count} süresi dolmuş ilan gizlendi.</i>")

    header_parts.append(
        f"\nÖzet: <b>{len(matched)} Eşleşen</b>, <b>{len(unverified)} Doğrulanamayan</b>"
        + (f", <b>{len(incompatible)} Uyumsuz</b>" if show_incompatible else f" (ve {len(incompatible)} gizli uyumsuz)")
        + f" | <b>Sayfa {page}/{total_pages}</b>\n"
    )
    header_text = "\n".join(header_parts)

    if total_items == 0:
        body_text = "\n<i>Profilinize uygun ilan bulunamadı.</i>\n"
        page_items = []
    else:
        start_idx = (page - 1) * PAGE_SIZE
        end_idx = start_idx + PAGE_SIZE
        page_items = display_items[start_idx:end_idx]

        body_cards = []
        current_section = None
        for i, (sec_name, job, pos, res) in enumerate(page_items, start=start_idx + 1):
            if sec_name != current_section:
                current_section = sec_name
                if sec_name == "Eşleşenler":
                    body_cards.append(f"\n<b>🟢 Eşleşenler ({len(matched)})</b>\n")
                elif sec_name == "Doğrulanamayanlar":
                    body_cards.append(f"\n<b>🟡 Doğrulanamayanlar ({len(unverified)})</b>\n")
                elif sec_name == "Uyumsuzlar":
                    body_cards.append(f"\n<b>🔴 Uyumsuz İlanlar ({len(incompatible)})</b>\n")

            card = format_position_card(job, pos, res, index_on_page=i)
            body_cards.append(card)

        body_text = "\n".join(body_cards)

    full_message = header_text + body_text

    # Build inline keyboard
    keyboard_rows: list[list[InlineKeyboardButton]] = []

    # Row 1: Detail buttons for items on this page (up to 5 buttons, 2-3 per row)
    if page_items:
        detail_buttons = []
        show_inc_int = 1 if show_incompatible else 0
        for i, (_, _, pos, _) in enumerate(page_items, start=(page - 1) * PAGE_SIZE + 1):
            btn_text = f"🔍 {i}. Detay"
            btn_cb = f"ilan_dt:{user_id}:{pos.id}:{page}:{show_inc_int}"
            detail_buttons.append(InlineKeyboardButton(btn_text, callback_data=btn_cb))

        # Split detail buttons into chunks of 3
        for idx in range(0, len(detail_buttons), 3):
            keyboard_rows.append(detail_buttons[idx : idx + 3])

    # Row 2: Pagination buttons
    nav_row: list[InlineKeyboardButton] = []
    show_inc_int = 1 if show_incompatible else 0
    if page > 1:
        nav_row.append(InlineKeyboardButton("◀️ Önceki", callback_data=f"ilan_pg:{user_id}:{page-1}:{show_inc_int}"))

    nav_row.append(InlineKeyboardButton(f"Sayfa {page}/{total_pages}", callback_data=f"ilan_noop:{user_id}"))

    if page < total_pages:
        nav_row.append(InlineKeyboardButton("Sonraki ▶️", callback_data=f"ilan_pg:{user_id}:{page+1}:{show_inc_int}"))

    keyboard_rows.append(nav_row)

    # Row 3: Incompatible toggle button
    if len(incompatible) > 0:
        if not show_incompatible:
            toggle_btn = InlineKeyboardButton(
                f"❌ Uyumsuzları da göster ({len(incompatible)})",
                callback_data=f"ilan_pg:{user_id}:1:1",
            )
        else:
            toggle_btn = InlineKeyboardButton(
                "🙈 Uyumsuzları gizle",
                callback_data=f"ilan_pg:{user_id}:1:0",
            )
        keyboard_rows.append([toggle_btn])

    reply_markup = InlineKeyboardMarkup(keyboard_rows)

    # Respect Telegram 4096 character limit
    chunks = split_telegram_message(full_message, max_length=MAX_TELEGRAM_MSG_LEN)

    if is_edit and update.callback_query and update.callback_query.message:
        try:
            if len(chunks) == 1:
                await update.callback_query.edit_message_text(
                    chunks[0],
                    reply_markup=reply_markup,
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )
            else:
                # If message split required, edit first chunk and send remaining as new messages
                await update.callback_query.edit_message_text(
                    chunks[0],
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )
                for chunk in chunks[1:-1]:
                    await update.callback_query.message.reply_text(
                        chunk, parse_mode="HTML", disable_web_page_preview=True
                    )
                await update.callback_query.message.reply_text(
                    chunks[-1],
                    reply_markup=reply_markup,
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )
        except Exception as exc:
            logger.warning("Failed to edit message in ilanlar page: %s", exc)
            # Fallback to new message
            for chunk in chunks[:-1]:
                await update.callback_query.message.reply_text(
                    chunk, parse_mode="HTML", disable_web_page_preview=True
                )
            await update.callback_query.message.reply_text(
                chunks[-1],
                reply_markup=reply_markup,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
    else:
        target_msg = update.message or (update.callback_query.message if update.callback_query else None)
        if target_msg:
            for chunk in chunks[:-1]:
                await target_msg.reply_text(
                    chunk, parse_mode="HTML", disable_web_page_preview=True
                )
            await target_msg.reply_text(
                chunks[-1],
                reply_markup=reply_markup,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )

async def ilanlar_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """
    Handle pagination, detail view, and toggle callbacks.
    Ensures callback queries are authenticated to the caller user.
    """
    query = update.callback_query
    if not query or not query.data:
        return

    data = query.data
    parts = data.split(":")
    prefix = parts[0]

    # Stale button check
    if len(parts) < 2:
        await query.answer("Bu menü zaman aşımına uğramış olabilir. Yeniden /ilanlar yazabilirsiniz.")
        return

    try:
        target_user_id = int(parts[1])
    except ValueError:
        await query.answer("Geçersiz işlem verisi.")
        return

    # User authorization check: user only sees their own results
    if update.effective_user and update.effective_user.id != target_user_id:
        await query.answer(
            "Bu sonuçlar başka bir kullanıcıya aittir. Kendi ilanlarınızı görmek için /ilanlar yazabilirsiniz.",
            show_alert=True,
        )
        return

    await query.answer()

    if prefix == "ilan_noop":
        return

    if prefix == "ilan_pg":
        # Format: ilan_pg:user_id:page:show_incompatible
        page = int(parts[2]) if len(parts) > 2 else 1
        show_inc = bool(int(parts[3])) if len(parts) > 3 else False
        await render_ilanlar_page(
            update=update,
            context=context,
            user_id=target_user_id,
            page=page,
            show_incompatible=show_inc,
            is_edit=True,
        )
    elif prefix == "ilan_dt":
        # Format: ilan_dt:user_id:pos_id:page:show_incompatible
        if len(parts) < 5:
            await query.answer("Pozisyon bilgisi eksik.")
            return

        try:
            pos_id = int(parts[2])
            page = int(parts[3])
            show_inc = bool(int(parts[4]))
        except ValueError:
            await query.answer("Pozisyon verisi okunamadı.")
            return

        # Fetch position and job details
        service = IlanlarService()
        job, pos = None, None
        jobs = service.job_repo.list_all_jobs(include_quarantined=False)
        for j in jobs:
            for p in j.positions:
                if p.id == pos_id:
                    job, pos = j, p
                    break
            if job:
                break

        if not job or not pos:
            await query.answer("Pozisyon bulunamadı veya silinmiş.")
            return

        detail_text = format_position_detail(job, pos)
        back_btn = InlineKeyboardButton(
            "🔙 İlan Listesine Dön",
            callback_data=f"ilan_pg:{target_user_id}:{page}:{1 if show_inc else 0}",
        )
        reply_markup = InlineKeyboardMarkup([[back_btn]])

        chunks = split_telegram_message(detail_text, max_length=MAX_TELEGRAM_MSG_LEN)
        try:
            if len(chunks) == 1:
                await query.edit_message_text(
                    chunks[0],
                    reply_markup=reply_markup,
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )
            else:
                await query.edit_message_text(
                    chunks[0], parse_mode="HTML", disable_web_page_preview=True
                )
                for chunk in chunks[1:-1]:
                    await query.message.reply_text(
                        chunk, parse_mode="HTML", disable_web_page_preview=True
                    )
                await query.message.reply_text(
                    chunks[-1],
                    reply_markup=reply_markup,
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )
        except Exception as exc:
            logger.warning("Error rendering detail view: %s", exc)


async def start_profil_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Callback triggered from 'Profil Oluştur' button on /ilanlar when no profile exists."""
    query = update.callback_query
    if not query:
        return
    await query.answer()
    msg = (
        "Profilinizi oluşturmak için lütfen <b>/profil</b> komutunu yazıp gönderin.\n\n"
        "Profil oluşturulduktan sonra <b>/ilanlar</b> komutu ile ilanları listeleyebilirsiniz."
    )
    if query.message:
        await query.message.reply_text(msg, parse_mode="HTML")
