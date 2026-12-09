"""Handler for /ilanlar command and interactive job listing browser."""

from __future__ import annotations

import asyncio
import datetime
import html
import io
import json
import logging
import math
import re
from pathlib import Path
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
from kamudan.repositories.position_action_repository import (
    PositionActionRepository,
    position_action_key,
)
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.repositories.user_extras_repository import UserExtrasRepository
from kamudan.repositories.user_repository import UserRepository

logger = logging.getLogger(__name__)

PAGE_SIZE = 5
MAX_TELEGRAM_MSG_LEN = 4096

FILTER_ALL = "all"
FILTER_MATCH = "match"
FILTER_UNVERIFIED = "unverified"
FILTER_SAVED = "saved"
FILTER_APPLIED = "applied"
FILTER_NEW = "new"
FILTER_NOKPSS = "nokpss"
FILTER_HIDDEN = "hidden"
FILTER_NEAR_MISS = "near"

VALID_FILTERS = frozenset({
    FILTER_ALL,
    FILTER_MATCH,
    FILTER_UNVERIFIED,
    FILTER_SAVED,
    FILTER_APPLIED,
    FILTER_NEW,
    FILTER_NOKPSS,
    FILTER_HIDDEN,
    FILTER_NEAR_MISS,
})

_ACTION_CODE_MAP = {
    "s": "saved",
    "a": "applied",
    "h": "hidden",
}

_TR_FOLD_TABLE = str.maketrans({
    "İ": "i",
    "I": "i",
    "ı": "i",
    "ğ": "g",
    "Ğ": "g",
    "ü": "u",
    "Ü": "u",
    "ş": "s",
    "Ş": "s",
    "ö": "o",
    "Ö": "o",
    "ç": "c",
    "Ç": "c",
})


def _fold_turkish(text: str) -> str:
    return text.translate(_TR_FOLD_TABLE).lower().strip()


def _is_job_recent(
    job: Job,
    now: datetime.datetime | datetime.date | str | None = None,
    days: int = 3,
) -> bool:
    """Return True if job.application_start or job.created_at is within `days` of now."""
    if now is None:
        ref = datetime.datetime.now()
    elif isinstance(now, datetime.datetime):
        ref = now.replace(tzinfo=None)
    elif isinstance(now, datetime.date):
        ref = datetime.datetime(now.year, now.month, now.day, 23, 59, 59)
    else:
        try:
            ref = datetime.datetime.fromisoformat(str(now).replace("Z", "+00:00")).replace(tzinfo=None)
        except ValueError:
            ref = datetime.datetime.now()

    for raw_dt in (job.application_start, job.created_at):
        if not raw_dt or not str(raw_dt).strip():
            continue
        s = str(raw_dt).strip()
        try:
            if len(s) == 10 and s[4] == "-" and s[7] == "-":
                dt = datetime.datetime.fromisoformat(f"{s}T00:00:00")
            else:
                dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
            delta_days = (ref - dt).total_seconds() / 86400.0
            if -1.0 <= delta_days <= float(days):
                return True
        except ValueError:
            continue
    return False


def _is_position_nokpss(pos: JobPosition) -> bool:
    """Return True if a position does not require KPSS (matching card display logic)."""
    return (not getattr(pos, "kpss_required", True)) or (pos.kpss_type is None and pos.kpss_year is None)


def matches_any_keyword(job: Job, pos: JobPosition, keywords: list[str]) -> bool:
    """Return True if any user blacklist/watchlist keyword appears in job institution/title/city."""
    if not keywords:
        return False
    _, _, _, iln_no = extract_job_links_and_meta(job)
    haystack = _fold_turkish(
        " ".join(
            str(x)
            for x in (
                job.institution or "",
                job.title or "",
                pos.title or "",
                pos.advertisement_title or "",
                pos.city or "",
                iln_no or "",
            )
            if x
        )
    )
    for kw in keywords:
        folded_kw = _fold_turkish(kw)
        if folded_kw and folded_kw in haystack:
            return True
    return False


def _matches_search_query(job: Job, pos: JobPosition, query: str) -> bool:
    """Case/diacritic-insensitive token search across institution, title, city, and ilan_no."""
    tokens = [t for t in _fold_turkish(query).split() if t]
    if not tokens:
        return True
    _, _, _, iln_no = extract_job_links_and_meta(job)
    haystack = _fold_turkish(
        " ".join(
            str(x)
            for x in (
                job.institution or "",
                job.title or "",
                pos.title or "",
                pos.advertisement_title or "",
                pos.city or "",
                iln_no or "",
            )
            if x
        )
    )
    return all(tok in haystack for tok in tokens)


def build_position_action_buttons(
    user_id: int,
    pos_id: int | str,
    active_actions: set[str],
    origin: str,
) -> list[InlineKeyboardButton]:
    """Build compact Save / Applied / Hide toggle buttons for detail or notification cards."""
    save_lbl = "⭐ Kaydedildi" if "saved" in active_actions else "⭐ Kaydet"
    applied_lbl = "✅ Başvuruldu" if "applied" in active_actions else "✅ Başvurdum"
    hide_lbl = "👁️ Göster" if "hidden" in active_actions else "🙈 Gizle"
    pid = str(pos_id)[:20]
    return [
        InlineKeyboardButton(save_lbl, callback_data=f"ilan_act:{user_id}:{pid}:s:{origin}"),
        InlineKeyboardButton(applied_lbl, callback_data=f"ilan_act:{user_id}:{pid}:a:{origin}"),
        InlineKeyboardButton(hide_lbl, callback_data=f"ilan_act:{user_id}:{pid}:h:{origin}"),
    ]


_CARD_SEP = "━━━━━━━━━━━━━━━━━━━━━"
_BARE_UNPARSED_HEADING_RE = re.compile(
    r"^(?:sınav\s+başvuru\s+şartları|başvuru\s+şartları|genel\s+şartlar|özel\s+şartlar|"
    r"aranan\s+nitelikler|genel\s+ve\s+özel\s+şartlar|sınava\s+katılma\s+(?:koşulları|şartları)|"
    r"diğer\s+şartlar|istenen\s+belgeler)[\s:;\.]*$",
    re.IGNORECASE,
)


def _split_lines_fallback(text: str, max_length: int) -> list[str]:
    """Fallback line-by-line splitter when a single block exceeds max_length."""
    chunks: list[str] = []
    lines = text.split("\n")
    current_chunk: list[str] = []
    current_len = 0

    for line in lines:
        line_len = len(line) + 1
        if current_len + line_len > max_length:
            if current_chunk:
                chunks.append("\n".join(current_chunk))
                current_chunk = []
                current_len = 0
            while len(line) > max_length:
                chunks.append(line[:max_length])
                line = line[max_length:]
        current_chunk.append(line)
        current_len += len(line) + 1

    if current_chunk:
        chunks.append("\n".join(current_chunk))
    return chunks


def split_telegram_message(text: str, max_length: int = MAX_TELEGRAM_MSG_LEN) -> list[str]:
    """Split a long Telegram message on card boundaries so individual cards are never cut in half."""
    if len(text) <= max_length:
        return [text]

    if _CARD_SEP not in text:
        return _split_lines_fallback(text, max_length)

    # Split into logical blocks around card separators, keeping section headers with the following card
    raw_parts = text.split(_CARD_SEP)
    blocks: list[str] = [raw_parts[0].rstrip("\n")]
    for part in raw_parts[1:]:
        card_block = f"{_CARD_SEP}{part}".rstrip("\n")
        # Move trailing section header (e.g. "<b>🟡 Doğrulanamayanlar (2)</b>") from previous block onto this card
        prev_lines = blocks[-1].split("\n")
        trailing_headers: list[str] = []
        while prev_lines and (
            not prev_lines[-1].strip()
            or prev_lines[-1].strip().startswith(("<b>🟢", "<b>🟡", "<b>🔴"))
        ):
            line = prev_lines.pop()
            if line.strip():
                trailing_headers.insert(0, line)
        if trailing_headers:
            blocks[-1] = "\n".join(prev_lines).rstrip("\n")
            card_block = "\n".join(trailing_headers) + "\n" + card_block
        blocks.append(card_block)

    blocks = [b for b in blocks if b.strip()]
    chunks: list[str] = []
    current = ""
    for block in blocks:
        candidate = f"{current}\n{block}" if current else block
        if len(candidate) <= max_length:
            current = candidate
        else:
            if current:
                chunks.append(current)
                current = ""
            if len(block) <= max_length:
                current = block
            else:
                sub_chunks = _split_lines_fallback(block, max_length)
                chunks.extend(sub_chunks[:-1])
                current = sub_chunks[-1]

    if current:
        chunks.append(current)
    return chunks


def is_ranking_only_position(pos: JobPosition | None) -> bool:
    """Check if a position uses KPSS solely for ranking without elimination threshold."""
    if pos is None:
        return False
    if getattr(pos, "kpss_is_ranking_only", False):
        return True
    if pos.general_conditions:
        try:
            gc = json.loads(pos.general_conditions)
            if isinstance(gc, dict) and gc.get("kpss_is_ranking_only"):
                return True
        except (json.JSONDecodeError, TypeError):
            pass
    raw_list = pos.uncontrolled_conditions or []
    for item in raw_list:
        txt = item if isinstance(item, str) else getattr(item, "raw_text", str(item))
        if "sıralama puanı" in txt.lower() or "kpss yoksa 70" in txt.lower():
            return True
    return False


def _format_matched_fields(res: MatchResult, pos: JobPosition | None = None) -> str:
    """Format matched fields in user-friendly Turkish."""
    if not res.matched_fields:
        return "Yok"

    is_ranking = is_ranking_only_position(pos)

    mapping = {
        "education": "Öğrenim Koşulu",
        "kpss": "Sıralama puanı (eleme ölçütü değil)" if is_ranking else "KPSS Yıl / Tür / Puan",
        "city": "Şehir Tercihi",
        "age": "Yaş Şartı",
        "yds": "YDS / YÖKDİL",
        "driver_license": "Sürücü Belgesi (Ehliyet)",
        "gender": "Cinsiyet Şartı",
        "experience": "Mesleki Deneyim",
        "military": "Askerlik Şartı",
        "formal_student": "Örgün Öğrenci Şartı",
        "height_weight": "Boy / Kilo Şartı",
        "certificates": "Özel Belge / Sertifika",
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


TURKISH_MONTHS: dict[int, str] = {
    1: "Ocak",
    2: "Şubat",
    3: "Mart",
    4: "Nisan",
    5: "Mayıs",
    6: "Haziran",
    7: "Temmuz",
    8: "Ağustos",
    9: "Eylül",
    10: "Ekim",
    11: "Kasım",
    12: "Aralık",
}

SHORT_TR_MONTHS: dict[int, str] = {
    1: "Oca",
    2: "Şub",
    3: "Mar",
    4: "Nis",
    5: "May",
    6: "Haz",
    7: "Tem",
    8: "Ağu",
    9: "Eyl",
    10: "Eki",
    11: "Kas",
    12: "Ara",
}

_PRESERVE_ACRONYMS = frozenset({
    "T.C.", "TÜBA", "TCDD", "HSK", "İSKİ", "ASKİ", "İZSU", "BUSKİ", "SGK", "MEB",
    "TÜBİTAK", "AFAD", "DSİ", "OGM", "KGM", "EGM", "YÖKAK", "GİB", "BTK", "RTÜK",
    "EPDK", "SPK", "BDDK", "DHMİ", "TPAO", "MKE", "MSB", "TTK", "TKİ", "TRT",
    "İTÜ", "ODTÜ", "MARKA", "OKA", "İKA", "DİKA", "BAKA", "MEVKA", "TİKA", "YTB",
    "TÜİK", "ÖSYM", "YÖK", "KİT", "TBMM", "İBB", "ABB", "BÜ", "YTÜ",
})
_TR_LOWER_CONJ = frozenset({"ve", "veya", "ile", "da", "de"})


def _tr_lower(s: str) -> str:
    return s.replace("İ", "i").replace("I", "ı").lower()


def _tr_cap(word: str) -> str:
    if not word:
        return ""
    low = _tr_lower(word)
    first = "İ" if low[0] == "i" else ("I" if low[0] == "ı" else low[0].upper())
    return first + low[1:]


def _pretty_institution(name: str | None) -> str:
    """Convert shouting ALL-CAPS Turkish institution names into clean Title Case while preserving acronyms."""
    raw = (name or "").strip()
    if not raw:
        return "Kurum belirtilmemiş"
    # If already mixed case, keep as-is
    letters = [ch for ch in raw if ch.isalpha()]
    if letters and not all(ch.isupper() for ch in letters):
        return raw
    tokens = raw.split()
    out: list[str] = []
    for idx, tok in enumerate(tokens):
        clean_core = tok.strip("()[].,;:-/")
        if clean_core in _PRESERVE_ACRONYMS or (len(clean_core) <= 4 and clean_core.isupper() and "." in clean_core):
            out.append(tok)
            continue
        low_tok = _tr_lower(tok)
        if idx > 0 and low_tok in _TR_LOWER_CONJ:
            out.append(low_tok)
            continue
        # Handle parenthesized words like (TÜBA) or (MERKEZ)
        if tok.startswith("(") and tok.endswith(")") and len(tok) > 2:
            inner = tok[1:-1]
            out.append(f"({inner if inner in _PRESERVE_ACRONYMS else _tr_cap(inner)})")
        elif "-" in tok:
            out.append("-".join(p if p in _PRESERVE_ACRONYMS else _tr_cap(p) for p in tok.split("-")))
        else:
            out.append(_tr_cap(tok))
    return " ".join(out)


def get_upcoming_start_info(
    application_start: str | None,
    now: datetime.datetime | datetime.date | str | None = None,
) -> dict[str, Any] | None:
    """Return structured upcoming-start metadata if application_start is strictly after today's date, else None."""
    if not application_start or not str(application_start).strip() or str(application_start).strip() == "belirtilmemiş":
        return None
    s = str(application_start).strip()
    dt: datetime.datetime | None = None
    try:
        iso_cand = s.replace(" ", "T")
        if "T" in iso_cand:
            dt = datetime.datetime.fromisoformat(iso_cand.replace("Z", "+00:00")).replace(tzinfo=None)
        elif len(s) == 10 and s.count("-") == 2:
            dt = datetime.datetime.fromisoformat(s)
        elif "." in s:
            parts = s.split(".")
            if len(parts) == 3:
                dt = datetime.datetime(int(parts[2]), int(parts[1]), int(parts[0]))
    except (ValueError, TypeError, IndexError):
        dt = None

    if dt is None:
        return None

    if now is None:
        ref_date = datetime.date.today()
    elif isinstance(now, datetime.datetime):
        ref_date = now.date()
    elif isinstance(now, datetime.date):
        ref_date = now
    else:
        try:
            ref_date = datetime.date.fromisoformat(str(now).strip()[:10])
        except ValueError:
            ref_date = datetime.date.today()

    days_until = (dt.date() - ref_date).days
    if days_until <= 0:
        return None

    short_date = f"{dt.day} {SHORT_TR_MONTHS.get(dt.month, str(dt.month))}"
    formatted = format_turkish_date(s)
    countdown = "Yarın başlıyor" if days_until == 1 else f"{days_until} gün sonra başlıyor"
    return {
        "days_until": days_until,
        "short_date": short_date,
        "formatted": formatted,
        "countdown": countdown,
        "badge_text": f"Başlangıç: {short_date}",
        "detail_text": f"{formatted} ({countdown})",
    }


def _format_short_deadline(
    raw_date: str | None,
    now: datetime.datetime | datetime.date | str | None = None,
) -> str:
    """Format deadline compactly with remaining-days hint: '11 Ara (2 gün)' / '11 Ara (Bugün!)'."""
    if not raw_date or not raw_date.strip() or raw_date.strip() == "belirtilmemiş":
        return "Tarih yok"
    s = raw_date.strip()
    dt = None
    try:
        iso_cand = s.replace(" ", "T")
        if "T" in iso_cand:
            dt = datetime.datetime.fromisoformat(iso_cand.replace("Z", "+00:00")).replace(tzinfo=None)
        elif len(s) == 10 and s.count("-") == 2:
            dt = datetime.datetime.fromisoformat(s)
        elif "." in s:
            parts = s.split(".")
            if len(parts) == 3:
                dt = datetime.datetime(int(parts[2]), int(parts[1]), int(parts[0]))
    except (ValueError, TypeError, IndexError):
        dt = None

    if dt is None:
        return s

    base = f"{dt.day} {SHORT_TR_MONTHS.get(dt.month, str(dt.month))}"
    if now is None:
        ref_date = datetime.date.today()
    elif isinstance(now, datetime.datetime):
        ref_date = now.date()
    elif isinstance(now, datetime.date):
        ref_date = now
    else:
        try:
            ref_date = datetime.date.fromisoformat(str(now).strip()[:10])
        except ValueError:
            ref_date = datetime.date.today()

    delta = (dt.date() - ref_date).days
    if delta == 0:
        return f"{base} (Bugün!)"
    if delta == 1:
        return f"{base} (Yarın!)"
    if 2 <= delta <= 30:
        return f"{base} ({delta} gün)"
    return base


def _compact_city(city: str | None) -> str:
    """Shorten long multi-city strings so metadata fits cleanly on one line."""
    raw = (city or "").strip()
    if not raw or raw.lower() == "belirtilmemiş":
        return ""
    if "türkiye geneli" in _tr_lower(raw):
        return "Türkiye Geneli"
    parts = [p.strip() for p in raw.split(",") if p.strip()]
    if len(parts) <= 2:
        return ", ".join(parts)
    return f"{parts[0]}, {parts[1]} (+{len(parts) - 2} il)"


def _compact_critical_warnings(pos: JobPosition) -> list[str]:
    """Return ONLY actionable critical uncontrolled categories (no internal 'Ayrıştırılamayan maddeler' jargon)."""
    raw_list = pos.uncontrolled_conditions
    if not raw_list and pos.general_conditions:
        try:
            gc = json.loads(pos.general_conditions)
            if isinstance(gc, dict) and gc.get("uncontrolled_conditions"):
                raw_list = gc["uncontrolled_conditions"]
        except (json.JSONDecodeError, TypeError):
            raw_list = []
    if not raw_list:
        return []
    seen: set[str] = set()
    for item in raw_list:
        txt = item if isinstance(item, str) else getattr(item, "raw_text", str(item))
        cat, _ = categorize_uncontrolled_item(txt)
        seen.add(cat)
    return [c for c in CRITICAL_CATEGORIES if c in seen]


def _compact_reason(res: MatchResult) -> str:
    """Single crisp, non-repetitive reason line for unverified/incompatible cards."""
    if res.status in (MatchingStatus.BELIRSIZ, MatchingStatus.INCELEME_GEREKLI):
        for f in res.unverified_fields:
            if f == "education":
                c_note = next((n for n in res.evidence_notes if "(c) bendi" in n), None)
                if c_note:
                    return "(c) bendi kapsamı (2 kat tavan) — ilanı okuyun"
                return "Öğrenim şartı program listesiyle netleştirilemedi"
            if f == "kpss":
                if any("KPSS kaydınız yok" in n for n in res.evidence_notes):
                    return "KPSS kaydınız yok (/durum ile ekleyin)"
                if any("KPSS puan türünüz kayıtlı değil" in n for n in res.evidence_notes):
                    return "KPSS puan türü eksik (/durum ile ekleyin)"
                return "KPSS şartı doğrulanamadı"
            if f == "city":
                return "İl bilgisi netleştirilemedi"
            if f == "education_level":
                return "Eğitim düzeyi doğrulanamadı"
        return "Şartlar otomatik doğrulanamadı — ilanı inceleyin"

    if res.status == MatchingStatus.UYUMSUZ:
        near = getattr(res, "near_miss_reasons", None) or []
        if near:
            return "; ".join(near)
        for f in res.conflicted_fields:
            if f in ("education", "education_code"):
                return "Bölüm / nitelik kodu uyuşmuyor"
            if f == "education_level":
                return "Eğitim düzeyi uyuşmuyor"
            if f == "kpss":
                return "KPSS yılı / puan türü uyuşmuyor"
            if f == "kpss_score":
                return "KPSS puanı taban puanın altında"
            if f == "city":
                return "Şehir tercihiniz dışında"
            if f == "age":
                return "Yaş şartı uyuşmuyor"
            if f == "yds":
                return "YDS / YÖKDİL şartı uyuşmuyor"
            if f == "driver_license":
                return "Ehliyet şartı uyuşmuyor"
            if f == "gender":
                return "Cinsiyet şartı uyuşmuyor"
        return "Profil şartlarıyla uyuşmuyor"
    return ""


def format_turkish_date(raw_date: str | None) -> str:
    """Format an ISO or date string to Turkish format: '28 Ekim 2026, 16:00'.

    If time is 00:00, only the date is shown ('28 Ekim 2026').
    """
    if not raw_date or not raw_date.strip() or raw_date.strip() == "belirtilmemiş":
        return "belirtilmemiş"

    s = raw_date.strip()
    dt = None
    try:
        iso_candidate = s.replace(" ", "T")
        if "T" in iso_candidate:
            dt = datetime.datetime.fromisoformat(iso_candidate)
        elif len(s) == 10 and s.count("-") == 2:
            dt = datetime.datetime.fromisoformat(s)
        elif "." in s:
            parts = s.split(".")
            if len(parts) == 3:
                day, month, year = int(parts[0]), int(parts[1]), int(parts[2])
                dt = datetime.datetime(year, month, day)
    except (ValueError, TypeError, IndexError):
        # Bilinçli: Tanınmayan veya geçersiz tarih formatında None döner ve ham string gösterilir
        dt = None

    if dt is not None:
        month_name = TURKISH_MONTHS.get(dt.month, str(dt.month))
        if dt.hour == 0 and dt.minute == 0:
            return f"{dt.day} {month_name} {dt.year}"
        else:
            return f"{dt.day} {month_name} {dt.year}, {dt.hour:02d}:{dt.minute:02d}"

    return s


def extract_job_links_and_meta(job: Job) -> tuple[str, str | None, str | None, str | None]:
    """
    Extract (ilan_sayfasi_url, basvuru_linki, edevlet_url, iln_no) from Job.
    ilan_sayfasi_url is ALWAYS populated using config.ILAN_URL_TEMPLATE.
    """
    from kamudan import config

    guid = (job.source_job_id or "").strip()
    if job.link and (
        guid.startswith("sbb:")
        or job.source == "sbb_kamuilan"
        or str(job.link).strip().lower().startswith("https://kamuilan.sbb.gov.tr")
    ):
        ilan_sayfasi_url = str(job.link).strip()
    else:
        template = getattr(config, "ILAN_URL_TEMPLATE", "https://kariyerkapisi.gov.tr/Ilanlar/UyeIlanDetay?i={guid}")
        if "{guid}" in template:
            ilan_sayfasi_url = template.format(guid=guid)
        else:
            ilan_sayfasi_url = template

    # Primary source: typed fields stored on Job from database
    iln_no = str(job.ilan_no).strip() if job.ilan_no and str(job.ilan_no).strip() else None
    edevlet_url = str(job.edevlet_url).strip() if job.edevlet_url and str(job.edevlet_url).strip() else None
    basvuru_linki = str(job.apply_url).strip() if job.apply_url and str(job.apply_url).strip() else None

    # Fallback to parsing raw_data if not found on Job
    if (not iln_no or not edevlet_url or not basvuru_linki) and job.raw_data:
        try:
            raw_meta = json.loads(job.raw_data)
            if isinstance(raw_meta, dict):
                if not iln_no:
                    raw_no = raw_meta.get("ilN_NO") or raw_meta.get("preview", {}).get("ilN_NO")
                    if raw_no:
                        iln_no = str(raw_no).strip() or None
                list_item = raw_meta.get("list_item") or {}
                if not basvuru_linki:
                    b_link = list_item.get("basvuruLinki") or raw_meta.get("basvuruLinki")
                    if b_link and str(b_link).strip():
                        basvuru_linki = str(b_link).strip()
                prev = raw_meta.get("preview") or {}
                if not edevlet_url:
                    ed_url = prev.get("eDevletServisURL") or prev.get("edevlet_url") or raw_meta.get("edevlet_url")
                    if ed_url and str(ed_url).strip():
                        edevlet_url = str(ed_url).strip()
        except (json.JSONDecodeError, TypeError, AttributeError) as exc:
            logger.warning("Job raw_data ayrıştırılamadı: %s", type(exc).__name__)

    if job.link and job.link.strip():
        l_str = job.link.strip()
        low_l = l_str.lower()
        is_kk_detail = (
            "kariyerkapisi.gov.tr/ilandetay" in low_l
            or "kariyerkapisi.gov.tr/ilanlar/uyeilandetay" in low_l
        )
        if l_str != ilan_sayfasi_url and l_str != edevlet_url and not basvuru_linki and not is_kk_detail:
            if "edevlet" in low_l or "turkiye.gov.tr" in low_l:
                edevlet_url = l_str
            else:
                basvuru_linki = l_str

    return ilan_sayfasi_url, basvuru_linki, edevlet_url, iln_no


SBB_PORTAL_HOME = "https://kamuilan.sbb.gov.tr/"
_BOT_USERNAME: str | None = None
_PDF_BASE_URL: str | None = None


def set_bot_username(username: str | None) -> None:
    """Cache the running Telegram bot username for fallback SBB PDF deep links."""
    global _BOT_USERNAME
    cleaned = (username or "").strip().lstrip("@")
    _BOT_USERNAME = cleaned or None


def get_bot_username() -> str | None:
    """Return the cached Telegram bot username if known."""
    return _BOT_USERNAME


def set_pdf_base_url(base_url: str | None) -> None:
    """Set runtime base URL of the built-in SBB PDF WebView server (e.g. https://pdf.domain.com or http://127.0.0.1:8765)."""
    global _PDF_BASE_URL
    cleaned = (base_url or "").strip().rstrip("/")
    _PDF_BASE_URL = cleaned or None


def get_pdf_base_url() -> str | None:
    """Return active SBB PDF WebView base URL (runtime override or config.SBB_PDF_BASE_URL)."""
    if _PDF_BASE_URL:
        return _PDF_BASE_URL
    from kamudan import config

    env_val = str(getattr(config, "SBB_PDF_BASE_URL", "") or "").strip().rstrip("/")
    return env_val or None


def is_sbb_job(job: Job) -> bool:
    """Return True if this Job originates from SBB Kamu İlan portal."""
    guid = (job.source_job_id or "").strip()
    return bool(
        guid.startswith("sbb:")
        or getattr(job, "source", None) == "sbb_kamuilan"
        or (job.link and str(job.link).strip().lower().startswith("https://kamuilan.sbb.gov.tr"))
    )


def browser_safe_ilan_link(
    job: Job,
    ilan_sayfasi_url: str,
    short_label: bool = False,
    bot_username: str | None = None,
) -> tuple[str | None, str]:
    """Return a browser-safe (url, label) pair for Telegram HTML links.

    - Kariyer Kapısı: points directly to the official UyeIlanDetay page ('İlan' / 'İlan Sayfası').
    - SBB Kamu İlan:
      1. Primary: points directly to `{SBB_PDF_BASE_URL}/view/{job.id}` so clicking 'İlan'
         opens the official PDF inline in the browser / Telegram WebView with ZERO chat messages.
      2. Fallback (when PDF server is disabled): `https://t.me/<bot>?start=pdf_<job.id>`.
    """
    if is_sbb_job(job):
        pdf_base = get_pdf_base_url()
        if pdf_base and job.id is not None:
            return f"{pdf_base}/view/{job.id}", "İlan"
        uname = (bot_username or _BOT_USERNAME or "").strip().lstrip("@")
        if uname and job.id is not None:
            return f"https://t.me/{uname}?start=pdf_{job.id}", "İlan"
        return None, "İlan"
    return ilan_sayfasi_url, ("İlan" if short_label else "İlan Sayfası")


def _safe_pdf_filename(job: Job) -> str:
    """Build a clean ASCII filename for Telegram PDF delivery."""
    raw = f"{job.institution or 'SBB'}_{job.title or 'Ilan'}"
    folded = _fold_turkish(raw)
    slug = re.sub(r"[^a-z0-9]+", "_", folded).strip("_")[:64]
    return f"{slug or 'sbb_ilan'}.pdf"


def fetch_sbb_pdf_bytes(job: Job, cache_root: Path | None = None) -> tuple[bytes | None, str]:
    """Retrieve official SBB PDF bytes for in-chat Telegram delivery.

    Checks local offline cache first (0 ms, no network), then falls back to fetching
    `job.link` with the required `Referer: https://kamuilan.sbb.gov.tr/` header.
    """
    from kamudan.config import DATA_DIR

    filename = _safe_pdf_filename(job)
    root = cache_root or (DATA_DIR / "raw_cache")

    sbb_kod = ""
    if (job.source_job_id or "").startswith("sbb:"):
        sbb_kod = job.source_job_id[4:]
    if not sbb_kod and job.raw_data:
        try:
            rm = json.loads(job.raw_data)
            if isinstance(rm, dict) and rm.get("sbb_kod"):
                sbb_kod = str(rm["sbb_kod"])
        except Exception:
            pass

    target_inst = _fold_turkish(job.institution or "")
    target_title = _fold_turkish(job.title or "")

    # 1. Local cache lookup (newest cache folder first)
    if root.exists():
        for folder in sorted(root.glob("sbb_*"), reverse=True):
            manifest_path = folder / "manifest.json"
            if not manifest_path.exists():
                continue
            try:
                manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            except Exception:
                continue
            entries = manifest.get("unique_downloaded") or manifest.get("downloaded") or []
            for entry in entries:
                pdf_name = entry.get("pdf_file")
                if not pdf_name:
                    continue
                kod_match = bool(sbb_kod and str(entry.get("kod") or "") == sbb_kod)
                sem_match = bool(
                    target_inst
                    and _fold_turkish(str(entry.get("institution") or "")) == target_inst
                    and _fold_turkish(str(entry.get("title") or "")) == target_title
                )
                if kod_match or sem_match:
                    pdf_path = folder / pdf_name
                    if pdf_path.exists():
                        data = pdf_path.read_bytes()
                        if data[:4] == b"%PDF":
                            return data, filename

    # 2. Live fetch with mandatory Referer header (bypasses SBB's direct-browser 404 anti-hotlink)
    url = (job.link or "").strip()
    if url.lower().startswith("https://kamuilan.sbb.gov.tr/"):
        try:
            import httpx

            resp = httpx.get(
                url,
                headers={
                    "Referer": SBB_PORTAL_HOME,
                    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36",
                    "Accept": "application/pdf,*/*;q=0.8",
                },
                timeout=20.0,
                follow_redirects=True,
            )
            ctype = (resp.headers.get("content-type") or "").lower()
            if resp.status_code == 200 and (resp.content[:4] == b"%PDF" or "pdf" in ctype) and len(resp.content) > 500:
                return resp.content, filename
        except Exception as exc:
            logger.warning("SBB PDF indirilemedi (%s): %s", job.source_job_id, type(exc).__name__)

    return None, filename


def _format_unverified_conflicted_fields(res: MatchResult) -> str:
    """Format uncertain and conflicted fields without any internal jargon."""
    unv_conf = []

    for f in res.unverified_fields:
        if f == "education":
            c_note = next((n for n in res.evidence_notes if "İlanın (c) bendi kapsamında olabilir" in n), None)
            if c_note:
                unv_conf.append(f"Belirsiz: {c_note.rstrip('.')}")
            else:
                unv_conf.append("Belirsiz: Öğrenim şartı ilandaki program listesiyle doğrulanamadı")
        elif f == "education_level":
            unv_conf.append("Belirsiz: Eğitim Düzeyi Farkı")
        elif f == "education_code":
            unv_conf.append("Belirsiz: Eksik Nitelik Kodu")
        elif f == "kpss":
            if any("KPSS kaydınız yok" in n for n in res.evidence_notes):
                unv_conf.append("Belirsiz: KPSS kaydınız yok, /profil veya /durum ile ekleyin")
            elif any("KPSS puan türünüz kayıtlı değil" in n for n in res.evidence_notes):
                unv_conf.append("Belirsiz: KPSS puan türünüz kayıtlı değil, /durum ile ekleyin")
            else:
                unv_conf.append("Belirsiz: KPSS Yıl / Puan Türü Uyuşmuyor veya Eksik")
        elif f == "kpss_score":
            unv_conf.append("Belirsiz: KPSS Puanı Girilmemiş")
        elif f == "city":
            unv_conf.append("Belirsiz: Şehir Tercihi Uyuşmuyor veya Belirtilmemiş")
        elif f == "no_higher_education":
            unv_conf.append("Belirsiz: Yükseköğretim Mezunu Olmama Şartı")
        else:
            unv_conf.append(f"Belirsiz: {f}")

    for f in res.conflicted_fields:
        if f == "education":
            b_note = next((n for n in res.evidence_notes if "yalnızca (b) bendindeki" in n), None)
            if b_note:
                unv_conf.append(f"Uyumsuz: {b_note.rstrip('.')}")
            else:
                unv_conf.append("Uyumsuz: Öğrenim Şartı (nitelik/program uyuşmuyor)")
        elif f == "education_level":
            unv_conf.append("Uyumsuz: Eğitim Düzeyiniz İlanın Altında")
        elif f == "education_code":
            unv_conf.append("Uyumsuz: Öğrenim Şartı (nitelik/program uyuşmuyor)")
        elif f == "no_higher_education":
            unv_conf.append("Uyumsuz: Yükseköğretim Mezunu Olmama Şartı")
        elif f == "kpss":
            kpss_note = next((n for n in res.evidence_notes if "istiyor, kaydınız" in n), None)
            if kpss_note:
                unv_conf.append(f"Uyumsuz: {kpss_note.rstrip('.')}")
            else:
                unv_conf.append("Uyumsuz: KPSS Yıl / Puan Türü Uyuşmuyor")
        elif f == "kpss_score":
            unv_conf.append("Uyumsuz: KPSS Puanı Yetersiz")
        elif f == "city":
            unv_conf.append("Uyumsuz: Şehir Tercihi Uyuşmuyor")
        elif f == "age":
            unv_conf.append("Uyumsuz: Yaş Şartı")
        elif f == "yds":
            unv_conf.append("Uyumsuz: YDS / YÖKDİL Şartı")
        elif f == "driver_license":
            unv_conf.append("Uyumsuz: Sürücü Belgesi (Ehliyet) Şartı")
        elif f == "gender":
            unv_conf.append("Uyumsuz: Cinsiyet Şartı")
        elif f == "experience":
            unv_conf.append("Uyumsuz: Mesleki Deneyim Yetersiz")
        elif f == "shift":
            unv_conf.append("Uyumsuz: Vardiyalı / Nöbetli Çalışma")
        elif f == "travel":
            unv_conf.append("Uyumsuz: Seyahat / Arazi Çalışması")
        elif f == "military":
            unv_conf.append("Uyumsuz: Askerlik Şartı")
        elif f == "formal_student":
            unv_conf.append("Uyumsuz: Örgün Öğrenci Olmama Şartı")
        elif f == "height_weight":
            unv_conf.append("Uyumsuz: Boy / Kilo Şartı")
        elif f == "certificates":
            unv_conf.append("Uyumsuz: Özel Belge / Sertifika Eksik")
        else:
            unv_conf.append(f"Uyumsuz: {f}")

    return ", ".join(unv_conf) if unv_conf else "Yok"


def _format_uncontrolled_conditions(pos: JobPosition) -> str:
    """Format summary of unverified conditions with bullet points (helper/legacy format)."""
    raw_list = pos.uncontrolled_conditions
    if not raw_list and pos.general_conditions:
        try:
            gc = json.loads(pos.general_conditions)
            if isinstance(gc, dict) and gc.get("uncontrolled_conditions"):
                raw_list = gc["uncontrolled_conditions"]
        except (json.JSONDecodeError, TypeError) as exc:
            logger.warning("pos.general_conditions ayrıştırılamadı: %s", type(exc).__name__)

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


MAX_CARD_NOTE_CHARS = 220

CRITICAL_CATEGORIES = [
    "Cinsiyet",
    "Yaş",
    "Boy-Kilo",
    "Belge/Sertifika",
    "Özel Güvenlik 5188",
    "Askerlik",
    "Dövme",
    "Deneyim",
    "Yabancı Dil",
    "ALES",
]


def categorize_uncontrolled_item(item_text: str) -> tuple[str, str]:
    """Return (category_label, clean_text) for an uncontrolled condition."""
    low = item_text.lower()
    if "sıralama" in low or "siralama" in low:
        return "Sıralama Puanı", item_text
    if "cinsiyet" in low:
        return "Cinsiyet", item_text
    if "yaş" in low or "yas" in low:
        return "Yaş", item_text
    if "boy-kilo" in low or ("boy" in low and "kilo" in low):
        return "Boy-Kilo", item_text
    if "5188" in low or "özel güvenlik" in low:
        return "Özel Güvenlik 5188", item_text
    if "askerlik" in low:
        return "Askerlik", item_text
    if "dövme" in low or "dovme" in low:
        return "Dövme", item_text
    if "deneyim" in low or "tecrübe" in low or "tecrube" in low:
        clean = re.sub(r"^deneyim\s*:\s*", "", item_text, flags=re.I).strip()
        return "Deneyim", clean
    if "yabancı dil" in low or "yabanci dil" in low or "yds" in low or "e-yds" in low or "dil puanı" in low:
        clean = re.sub(r"^yabancı\s+dil\s*:\s*", "", item_text, flags=re.I).strip()
        return "Yabancı Dil", clean
    if "ales" in low:
        clean = re.sub(r"^ales\s*:\s*", "", item_text, flags=re.I).strip()
        return "ALES", clean
    if "güvenlik soruşturması" in low or "guvenlik sorusturmasi" in low or "arşiv araştırması" in low or "arsiv arastirmasi" in low:
        clean = re.sub(r"^güvenlik\s+soruşturması\s*:\s*", "", item_text, flags=re.I).strip()
        return "Güvenlik Soruşturması", clean
    if any(k in low for k in ["sertifika", "belge", "ehliyet", "sürücü"]):
        clean = re.sub(r"^belge/sertifika\s*:\s*", "", item_text, flags=re.I).strip()
        return "Belge/Sertifika", clean
    if "örgün" in low or "orgun" in low:
        return "Örgün Öğrenci", item_text
    if any(k in low for k in ["sağlık", "saglik", "vardiya", "engelleri", "akıl hastalığı"]):
        return "Sağlık", item_text
    if "diğer şartlar" in low or "ayrıştırılamadı" in low:
        clean = re.sub(r"^diğer\s+şartlar\s*\(ayrıştırılamadı\)\s*:\s*", "", item_text, flags=re.I).strip()
        return "Ayrıştırılamayan maddeler", clean
    return "Diğer", item_text


def clean_display_title(title: str | None) -> str:
    """Strip leading announcement number (e.g., '20260308 - ') from display title."""
    if not title:
        return ""
    return re.sub(r"^\d+\s*[-–]\s*", "", title)


def format_card_uncontrolled_summary(pos: JobPosition) -> str:
    """Format single-line summary of uncontrolled categories and critical warning line."""
    raw_list = pos.uncontrolled_conditions
    if not raw_list and pos.general_conditions:
        try:
            gc = json.loads(pos.general_conditions)
            if isinstance(gc, dict) and gc.get("uncontrolled_conditions"):
                raw_list = gc["uncontrolled_conditions"]
        except (json.JSONDecodeError, TypeError) as exc:
            logger.warning("pos.general_conditions ayrıştırılamadı: %s", type(exc).__name__)
            raw_list = []

    if not raw_list:
        return ""

    labels: list[str] = []
    seen = set()
    for item in raw_list:
        txt = item if isinstance(item, str) else getattr(item, "raw_text", str(item))
        cat, _ = categorize_uncontrolled_item(txt)
        if cat not in seen:
            seen.add(cat)
            labels.append(cat)

    if not labels:
        return ""

    prefix_plain = "📋 Kontrol edilmeyen: "
    items_to_show = []
    for idx, label in enumerate(labels):
        cand = items_to_show + [label]
        joined = " · ".join(cand)
        rem = len(labels) - len(cand)
        suffix = f" (+{rem} şart daha)" if rem > 0 else ""
        test_line = f"{prefix_plain}{joined}{suffix}"
        if len(test_line) <= MAX_CARD_NOTE_CHARS:
            items_to_show.append(label)
        else:
            break

    rem = len(labels) - len(items_to_show)
    if not items_to_show:
        items_to_show = [labels[0]]
        rem = len(labels) - 1

    suffix = f" (+{rem} şart daha)" if rem > 0 else ""
    line1 = f"📋 <b>Kontrol edilmeyen:</b> {html.escape(' · '.join(items_to_show))}{html.escape(suffix)}\n"

    crit_labels = [c for c in CRITICAL_CATEGORIES if c in seen]
    line2 = ""
    if crit_labels:
        line2 = f"⚠️ <b>Başvurmadan önce kendiniz kontrol edin:</b> {html.escape(' · '.join(crit_labels))}\n"

    return line1 + line2


def format_position_card(
    job: Job,
    pos: JobPosition,
    res: MatchResult,
    index_on_page: int,
    user_actions: set[str] | None = None,
    user_note: str | None = None,
    is_preferred: bool = False,
    compact: bool = False,
    now: datetime.datetime | datetime.date | str | None = None,
    bot_username: str | None = None,
) -> str:
    """Format an individual position into a clean, informative Telegram card using HTML.

    When `compact=True` (used in live /ilanlar pages), renders a scannable 3-5 line card
    without boilerplate repetition so an entire page fits comfortably on one screen.
    """
    ilan_sayfasi_url, basvuru_linki, edevlet_url, iln_no = extract_job_links_and_meta(job)
    card_title = clean_display_title(pos.advertisement_title or pos.title)
    is_nokpss = (not getattr(pos, "kpss_required", True)) or (pos.kpss_type is None and pos.kpss_year is None)

    tags: list[str] = []
    if is_preferred:
        tags.append("📌 Takip")
    if user_actions:
        if "saved" in user_actions:
            tags.append("⭐")
        if "applied" in user_actions:
            tags.append("✅")
        if "hidden" in user_actions:
            tags.append("🙈")
    tag_suffix = (" " + "".join(tags)) if tags else ""

    if compact:
        inst_pretty = _pretty_institution(job.institution)
        short_end = _format_short_deadline(job.application_end, now=now)
        short_city = _compact_city(pos.city)

        # Compact inline links: unified 'İlan · Başvuru' (Kariyer Kapısı -> web page, SBB -> PDF deep-link; never SBB homepage)
        safe_url, safe_lbl = browser_safe_ilan_link(
            job, ilan_sayfasi_url, short_label=True, bot_username=bot_username
        )
        apply_target = edevlet_url or basvuru_linki
        link_parts: list[str] = []
        if safe_url:
            link_parts.append(f'<a href="{html.escape(safe_url, quote=True)}">{html.escape(safe_lbl)}</a>')
        if apply_target:
            link_parts.append(f'<a href="{html.escape(apply_target, quote=True)}">Başvuru</a>')
        links_inline = " · ".join(link_parts)

        meta_bits: list[str] = []
        if short_city:
            meta_bits.append(f"📍 {html.escape(short_city)}")
        if pos.quota is not None:
            meta_bits.append(f"👥 {pos.quota}")
        upcoming = get_upcoming_start_info(job.application_start, now=now)
        if upcoming:
            meta_bits.append(f"⏳ {html.escape(upcoming['badge_text'])}")
        meta_bits.append(f"📅 {html.escape(short_end)}")
        if is_nokpss:
            meta_bits.append("KPSS'siz")

        note_line = f"📝 {html.escape(user_note[:100])}\n" if user_note else ""

        # Ultra-compact 3-line layout for 🟡 Doğrulanamayan & 🔴 Uyumsuz / 💡 Yakın
        if res.status != MatchingStatus.ESLESIYOR:
            icon = "🟡" if res.status in (MatchingStatus.BELIRSIZ, MatchingStatus.INCELEME_GEREKLI) else ("💡" if getattr(res, "near_miss_reasons", None) else "🔴")
            reason_txt = _compact_reason(res)
            meta_row = f"🏢 {html.escape(inst_pretty)}" + (f" · {' · '.join(meta_bits)}" if meta_bits else "")
            link_seg = f" · 🔗 {links_inline}" if links_inline else ""
            return (
                f"{_CARD_SEP}\n"
                f"<b>{index_on_page}. {icon} {html.escape(card_title)}</b>{tag_suffix}\n"
                f"{meta_row}\n"
                f"💬 {html.escape(reason_txt)}{link_seg}\n"
                f"{note_line}"
            )

        # Clean 4-5 line layout for 🟢 Eşleşen
        inst_row = f"🏢 {html.escape(inst_pretty)}" + (f" · <code>{html.escape(iln_no)}</code>" if iln_no else "")
        extra_bits: list[str] = []
        prog_note = next((n for n in res.evidence_notes if n.startswith("program adı eşleşti: ")), None)
        if prog_note:
            extra_bits.append(f"✅ {prog_note.replace('program adı eşleşti: ', '')}")
        if is_ranking_only_position(pos):
            extra_bits.append("📊 Sıralama puanı")
        crit_warns = _compact_critical_warnings(pos)
        warn_line = ""
        if extra_bits or crit_warns:
            parts_w: list[str] = []
            if extra_bits:
                parts_w.append(html.escape(" · ".join(extra_bits)))
            if crit_warns:
                parts_w.append(f"⚠️ Kontrol: {html.escape(' · '.join(crit_warns))}")
            warn_line = " | ".join(parts_w) + "\n"

        links_row = f"🔗 {links_inline}\n" if links_inline else ""
        return (
            f"{_CARD_SEP}\n"
            f"<b>{index_on_page}. 🟢 {html.escape(card_title)}</b>{tag_suffix}\n"
            f"{inst_row}\n"
            f"{' · '.join(meta_bits)}\n"
            f"{warn_line}"
            f"{note_line}"
            f"{links_row}"
        )

    matched_str = _format_matched_fields(res, pos)
    unv_conf_str = _format_unverified_conflicted_fields(res)
    uncontrolled_section = format_card_uncontrolled_summary(pos)

    inst_str = job.institution if (job.institution and job.institution.strip()) else "belirtilmemiş"
    end_str = format_turkish_date(job.application_end)
    city_str = pos.city if (pos.city and pos.city.strip()) else "belirtilmemiş"
    quota_str = str(pos.quota) if pos.quota is not None else "belirtilmemiş"

    # İlan No line (shown only if available)
    ilan_no_line = f"🆔 <b>İlan No:</b> {html.escape(iln_no)}\n" if iln_no else ""

    # Link lines: İlan Sayfası is ALWAYS shown
    links_lines = [
        f'🔗 <b>İlan Sayfası:</b> <a href="{html.escape(ilan_sayfasi_url, quote=True)}">İlan Sayfası</a>'
    ]
    if basvuru_linki:
        links_lines.append(
            f'🔗 <b>Başvuru Bağlantısı:</b> <a href="{html.escape(basvuru_linki, quote=True)}">Başvuru Bağlantısı</a>'
        )
    if edevlet_url:
        links_lines.append(
            f'🔗 <b>e-Devlet Başvurusu:</b> <a href="{html.escape(edevlet_url, quote=True)}">e-Devlet Başvurusu</a>'
        )
    links_section = "\n".join(links_lines) + "\n"

    # KPSS line when not required
    if is_nokpss:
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

    action_badges = ""
    legacy_tags = []
    if is_preferred:
        legacy_tags.append("📌 Takip")
    if user_actions:
        if "saved" in user_actions:
            legacy_tags.append("⭐")
        if "applied" in user_actions:
            legacy_tags.append("✅ Başvuruldu")
        if "hidden" in user_actions:
            legacy_tags.append("🙈 Gizli")
    if legacy_tags:
        action_badges = " · " + " ".join(legacy_tags)

    near_miss_line = ""
    near_reasons = getattr(res, "near_miss_reasons", None) or []
    if near_reasons:
        near_miss_line = f"💡 <b>Yakın Eşleşme:</b> {html.escape('; '.join(near_reasons))}\n"

    note_line = f"📝 <b>Notunuz:</b> {html.escape(user_note[:160])}\n" if user_note else ""

    card = (
        "━━━━━━━━━━━━━━━━━━━━━\n"
        f"<b>{index_on_page}. {html.escape(card_title)}</b> ({status_badge}{action_badges})\n"
        f"{ilan_no_line}"
        f"🏢 <b>Kurum:</b> {html.escape(inst_str)}\n"
        f"📅 <b>Son Başvuru:</b> {html.escape(end_str)}\n"
        f"📍 <b>İl:</b> {html.escape(city_str)}\n"
        f"👥 <b>Kontenjan:</b> {html.escape(quota_str)}\n"
        f"{kpss_line}"
        f"{links_section}"
        f"✅ <b>Eşleşen Alanlar:</b> {html.escape(matched_str)}\n"
        f"⚠️ <b>Belirsiz/Çelişen Alanlar:</b> {html.escape(unv_conf_str)}\n"
        f"{near_miss_line}"
        f"{uncontrolled_section}"
        f"{note_line}"
        f"💬 <b>Açıklama:</b> {html.escape(res.explanation)}\n"
    )
    return card


def format_position_detail(
    job: Job,
    pos: JobPosition,
    res: MatchResult | None = None,
    bot_username: str | None = None,
) -> str:
    """Format detailed view showing match breakdown, raw condition lines, and full uncontrolled conditions in HTML."""
    inst_str = _pretty_institution(job.institution)
    end_str = format_turkish_date(job.application_end)
    city_str = pos.city if (pos.city and pos.city.strip()) else "belirtilmemiş"
    quota_str = str(pos.quota) if pos.quota is not None else "belirtilmemiş"

    ilan_sayfasi_url, basvuru_linki, edevlet_url, iln_no = extract_job_links_and_meta(job)
    ilan_no_line = f"🆔 <b>İlan No:</b> <code>{html.escape(iln_no)}</code>\n" if iln_no else ""

    safe_detail_url, safe_detail_lbl = browser_safe_ilan_link(
        job, ilan_sayfasi_url, short_label=False, bot_username=bot_username
    )
    apply_target = edevlet_url or basvuru_linki
    links_parts: list[str] = []
    if safe_detail_url:
        links_parts.append(f'<a href="{html.escape(safe_detail_url, quote=True)}">{html.escape(safe_detail_lbl)}</a>')
    if apply_target:
        links_parts.append(f'<a href="{html.escape(apply_target, quote=True)}">Başvuru</a>')
    links_section = ("🔗 " + " · ".join(links_parts)) if links_parts else ""

    match_section = ""
    if res is not None:
        m_str = _format_matched_fields(res, pos)
        u_str = _format_unverified_conflicted_fields(res)
        status_lbl = (
            "🟢 Eşleşen"
            if res.status == MatchingStatus.ESLESIYOR
            else ("🟡 Doğrulanamayan" if res.status in (MatchingStatus.BELIRSIZ, MatchingStatus.INCELEME_GEREKLI) else "🔴 Uyumsuz")
        )
        m_lines = [f"<b>Durum:</b> {status_lbl}"]
        if m_str != "Yok":
            m_lines.append(f"✅ <b>Eşleşen:</b> {html.escape(m_str)}")
        if u_str != "Yok":
            m_lines.append(f"⚠️ <b>Dikkat:</b> {html.escape(u_str)}")
        match_section = "\n".join(m_lines) + "\n\n"

    # Extract raw condition lines
    raw_lines: list[str] = []
    if pos.general_conditions:
        try:
            gc = json.loads(pos.general_conditions)
            if isinstance(gc, dict) and gc.get("raw_cleaned_text"):
                raw_lines = [line.strip() for line in gc["raw_cleaned_text"].split("\n") if line.strip()]
        except (json.JSONDecodeError, TypeError) as exc:
            logger.warning("pos.general_conditions ayrıştırılamadı: %s", type(exc).__name__)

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
        except (json.JSONDecodeError, TypeError) as exc:
            logger.warning("pos.general_conditions ayrıştırılamadı: %s", type(exc).__name__)

    grouped_uncontrolled: dict[str, list[str]] = {}
    if raw_uncontrolled:
        for c in raw_uncontrolled:
            txt = c if isinstance(c, str) else getattr(c, "raw_text", str(c))
            cat, clean_txt = categorize_uncontrolled_item(txt)
            grouped_uncontrolled.setdefault(cat, []).append(clean_txt)

    if grouped_uncontrolled:
        sections = []
        for cat, items in grouped_uncontrolled.items():
            items_str = "\n".join(f"  • {html.escape(it)}" for it in items)
            sections.append(f"🔸 <b>{html.escape(cat)}:</b>\n{items_str}")
        uncontrolled_str = "\n\n".join(sections)
    else:
        uncontrolled_str = "ilan metninde tespit edilmedi."

    card_title = clean_display_title(pos.advertisement_title or pos.title)
    upcoming = get_upcoming_start_info(job.application_start)
    start_line = (
        f"⏳ <b>Başlangıç:</b> {html.escape(upcoming['detail_text'])} (Henüz başlamadı)\n"
        if upcoming
        else ""
    )

    detail_msg = (
        "🔍 <b>POZİSYON DETAYI</b>\n\n"
        f"📌 <b>{html.escape(card_title)}</b>\n"
        f"{ilan_no_line}"
        f"🏢 <b>Kurum:</b> {html.escape(inst_str)}\n"
        f"{start_line}"
        f"📅 <b>Son Başvuru:</b> {html.escape(end_str)}\n"
        f"📍 <b>İl:</b> {html.escape(city_str)} · 👥 <b>Kontenjan:</b> {html.escape(quota_str)}\n"
        f"{links_section}\n\n"
        f"{match_section}"
        "📄 <b>İlanın Ham Koşul Satırları:</b>\n"
        f"{html.escape(raw_text_display)}\n\n"
        "📋 <b>Kontrol Edilmeyen Şartların Tam Listesi:</b>\n"
        f"{uncontrolled_str}\n\n"
        "⚠️ <b>Önemli Hatırlatma:</b> Başvuru yapmadan önce resmî ilan metnini mutlaka inceleyiniz."
    )
    return detail_msg


def is_job_expired(
    application_end: str | None,
    now: datetime.datetime | datetime.date | str | None = None,
) -> bool:
    """Check if application deadline has passed."""
    if not application_end or not application_end.strip() or application_end == "belirtilmemiş":
        return False

    try:
        if now is None:
            now_date = datetime.datetime.now(datetime.timezone.utc).date()
        elif isinstance(now, datetime.datetime):
            now_date = now.date()
        elif isinstance(now, datetime.date):
            now_date = now
        elif isinstance(now, str):
            now_date = datetime.date.fromisoformat(now.strip()[:10])
        else:
            now_date = now

        # Handle ISO format or YYYY-MM-DD
        end_clean = application_end.strip()[:10]
        end_date = datetime.date.fromisoformat(end_clean)
        return end_date < now_date
    except (ValueError, TypeError):
        # Bilinçli: Tanınmayan veya hatalı tarih formatında süresi dolmamış kabul edilir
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
        self,
        profile: Profile,
        now: datetime.datetime | datetime.date | str | None = None,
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
            # Check explicit inactive flag (e.g. archived SBB jobs) or expired deadline
            if job.raw_data:
                try:
                    raw_meta = json.loads(job.raw_data)
                    if isinstance(raw_meta, dict) and raw_meta.get("is_active") is False:
                        expired_count += len(job.positions)
                        continue
                except (json.JSONDecodeError, TypeError):
                    pass
            if is_job_expired(job.application_end, now=now):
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


async def ilanlar_command(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    service: IlanlarService | None = None,
    now: datetime.datetime | datetime.date | str | None = None,
) -> None:
    """Handle /ilanlar command."""
    user = update.effective_user
    if not user:
        return

    user_id = user.id
    service = service or IlanlarService()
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

    search_query: str | None = None
    if getattr(context, "args", None):
        search_query = " ".join(str(a) for a in context.args).strip() or None
    if hasattr(context, "user_data") and isinstance(context.user_data, dict):
        if search_query:
            context.user_data["ilanlar_query"] = search_query
        else:
            context.user_data.pop("ilanlar_query", None)

    if update.callback_query:
        await update.callback_query.answer()

    await render_ilanlar_page(
        update=update,
        context=context,
        user_id=user_id,
        page=1,
        show_incompatible=False,
        is_edit=False,
        service=service,
        now=now,
        filter_mode=FILTER_ALL if search_query else None,
        search_query=search_query,
    )


async def render_ilanlar_page(
    update: Update,
    context: ContextTypes.DEFAULT_TYPE,
    user_id: int,
    page: int,
    show_incompatible: bool,
    is_edit: bool = False,
    service: IlanlarService | None = None,
    now: datetime.datetime | datetime.date | str | None = None,
    filter_mode: str | None = FILTER_ALL,
    search_query: str | None = None,
) -> None:
    """Render a compact, tab-based paginated page of job listings in HTML."""
    service = service or IlanlarService()
    profile = service.get_user_profile(user_id)
    if profile is None:
        return

    if filter_mode is not None and filter_mode not in VALID_FILTERS:
        filter_mode = FILTER_ALL

    if search_query is None and hasattr(context, "user_data") and isinstance(context.user_data, dict):
        search_query = context.user_data.get("ilanlar_query") or None

    matched, unverified, incompatible, hidden_general, _expired_count = service.evaluate_all_jobs(profile, now=now)

    action_repo = PositionActionRepository(service.db_path)
    extras_repo = UserExtrasRepository(service.db_path)
    try:
        actions_map = action_repo.get_user_actions(user_id)
    except Exception:
        actions_map = {"saved": set(), "hidden": set(), "applied": set()}
    try:
        kw_filters = extras_repo.get_keyword_filters(user_id)
        notes_map = extras_repo.get_all_notes(user_id)
    except Exception:
        kw_filters = {"exclude": [], "prefer": []}
        notes_map = {}

    saved_keys = actions_map["saved"]
    hidden_keys = actions_map["hidden"]
    applied_keys = actions_map["applied"]
    exclude_kws = kw_filters["exclude"]
    prefer_kws = kw_filters["prefer"]

    def _pos_actions(job: Job, pos: JobPosition) -> set[str]:
        k = position_action_key(job, pos)
        acts: set[str] = set()
        if k in saved_keys:
            acts.add("saved")
        if k in applied_keys:
            acts.add("applied")
        if k in hidden_keys:
            acts.add("hidden")
        return acts

    # Visible (non-hidden, non-blacklisted) buckets for accurate tab counts & smart default tab
    visible_matched = [
        (j, p, r)
        for j, p, r in matched
        if position_action_key(j, p) not in hidden_keys and not matches_any_keyword(j, p, exclude_kws)
    ]
    visible_unverified = [
        (j, p, r)
        for j, p, r in unverified
        if position_action_key(j, p) not in hidden_keys and not matches_any_keyword(j, p, exclude_kws)
    ]

    # Smart default when /ilanlar is invoked without explicit filter:
    # show ONLY 🟢 Eşleşenler when matched items exist so 🟡 Doğrulanamayanlar never clutter the feed!
    auto_fallback_note = ""
    if filter_mode is None:
        if visible_matched:
            filter_mode = FILTER_MATCH
        elif visible_unverified:
            filter_mode = FILTER_UNVERIFIED
            auto_fallback_note = "ℹ️ <i>Kesin eşleşen ilan yok; doğrulanamayan aday ilanlar gösteriliyor.</i>"
        else:
            filter_mode = FILTER_ALL

    # Count hidden & blacklisted among matched+unverified for header note
    user_hidden_visible_count = sum(
        1 for j, p, _ in (matched + unverified) if position_action_key(j, p) in hidden_keys
    )
    blacklisted_visible_count = sum(
        1
        for j, p, _ in (matched + unverified)
        if position_action_key(j, p) not in hidden_keys and matches_any_keyword(j, p, exclude_kws)
    )

    near_miss_items = [
        (j, p, r)
        for j, p, r in incompatible
        if getattr(r, "near_miss_reasons", None)
        and position_action_key(j, p) not in hidden_keys
        and not matches_any_keyword(j, p, exclude_kws)
    ]

    # Determine items to display according to filter_mode
    display_items: list[tuple[str, Job, JobPosition, MatchResult]] = []

    if filter_mode == FILTER_SAVED:
        for sec, bucket in (("Eşleşenler", matched), ("Doğrulanamayanlar", unverified), ("Uyumsuzlar", incompatible)):
            for j, p, r in bucket:
                if position_action_key(j, p) in saved_keys:
                    display_items.append((sec, j, p, r))
    elif filter_mode == FILTER_APPLIED:
        for sec, bucket in (("Eşleşenler", matched), ("Doğrulanamayanlar", unverified), ("Uyumsuzlar", incompatible)):
            for j, p, r in bucket:
                if position_action_key(j, p) in applied_keys:
                    display_items.append((sec, j, p, r))
    elif filter_mode == FILTER_HIDDEN:
        for sec, bucket in (("Eşleşenler", matched), ("Doğrulanamayanlar", unverified), ("Uyumsuzlar", incompatible)):
            for j, p, r in bucket:
                if position_action_key(j, p) in hidden_keys:
                    display_items.append((sec, j, p, r))
    elif filter_mode == FILTER_NEAR_MISS:
        for j, p, r in near_miss_items:
            display_items.append(("Yakın İlanlar", j, p, r))
    elif filter_mode == FILTER_UNVERIFIED:
        for j, p, r in visible_unverified:
            display_items.append(("Doğrulanamayanlar", j, p, r))
    else:
        for j, p, r in visible_matched:
            if filter_mode == FILTER_NEW and not _is_job_recent(j, now=now):
                continue
            if filter_mode == FILTER_NOKPSS and not _is_position_nokpss(p):
                continue
            display_items.append(("Eşleşenler", j, p, r))

        if filter_mode != FILTER_MATCH:
            for j, p, r in visible_unverified:
                if filter_mode == FILTER_NEW and not _is_job_recent(j, now=now):
                    continue
                if filter_mode == FILTER_NOKPSS and not _is_position_nokpss(p):
                    continue
                display_items.append(("Doğrulanamayanlar", j, p, r))

        if show_incompatible and filter_mode == FILTER_ALL:
            for j, p, r in incompatible:
                if position_action_key(j, p) in hidden_keys:
                    continue
                display_items.append(("Uyumsuzlar", j, p, r))

    # Boost preferred watchlist items to top within each section (preserving deadline order)
    if prefer_kws and display_items:
        sec_order = {"Eşleşenler": 0, "Doğrulanamayanlar": 1, "Yakın İlanlar": 2, "Uyumsuzlar": 3}
        display_items.sort(
            key=lambda it: (
                sec_order.get(it[0], 9),
                0 if matches_any_keyword(it[1], it[2], prefer_kws) else 1,
            )
        )

    if search_query:
        display_items = [
            item for item in display_items if _matches_search_query(item[1], item[2], search_query)
        ]

    # Recount active saved/applied/hidden among current active jobs for filter button badges
    all_active_keys = {position_action_key(j, p) for j, p, _ in (matched + unverified + incompatible)}
    active_saved_cnt = len(saved_keys & all_active_keys)
    active_applied_cnt = len(applied_keys & all_active_keys)
    active_hidden_cnt = len(hidden_keys & all_active_keys)
    active_near_cnt = len(near_miss_items)

    total_items = len(display_items)
    total_pages = max(1, math.ceil(total_items / PAGE_SIZE))
    page = max(1, min(page, total_pages))

    filter_titles = {
        FILTER_ALL: "Tümü",
        FILTER_MATCH: "🟢 Eşleşenler",
        FILTER_UNVERIFIED: "🟡 Doğrulanamayanlar",
        FILTER_SAVED: "⭐ Kayıtlılar",
        FILTER_APPLIED: "✅ Başvurduklarım",
        FILTER_NEW: "🆕 Son 3 Gün",
        FILTER_NOKPSS: "KPSS'siz",
        FILTER_HIDDEN: "🙈 Gizlenenler",
        FILTER_NEAR_MISS: "💡 Yakın İlanlar",
    }
    tab_title = filter_titles.get(filter_mode, "İlanlar")

    # Compact 2-line header
    header_parts = [
        f"📋 <b>KAMU İLANLARI</b> · {tab_title}",
        f"🟢 <b>{len(visible_matched)}</b> Eşleşen · 🟡 <b>{len(visible_unverified)}</b> Doğrulanamayan"
        + (f" · 🔴 <b>{len(incompatible)}</b> Uyumsuz" if show_incompatible else "")
        + f" · <b>Sayfa {page}/{total_pages}</b>",
    ]

    # Warning if user has any KPSS record with empty type
    has_empty_kpss_type = any(
        r.kpss_type is None or not str(r.kpss_type).strip()
        for r in profile.kpss_records
    )
    if has_empty_kpss_type:
        header_parts.append(
            "⚠️ <i>Profilinizde puan türü belirtilmemiş KPSS kaydı bulunmaktadır; doğru eşleşme için /durum üzerinden ekleyin.</i>"
        )

    if auto_fallback_note:
        header_parts.append(auto_fallback_note)

    meta_notes: list[str] = []
    if hidden_general > 0:
        meta_notes.append(f"{hidden_general} genel kodlu (2001/3001/4001) ilan gizlendi")
    if user_hidden_visible_count > 0 and filter_mode != FILTER_HIDDEN:
        meta_notes.append(f"🙈 {user_hidden_visible_count} gizli")
    if blacklisted_visible_count > 0:
        meta_notes.append(f"🚫 {blacklisted_visible_count} ilan kara listeniz nedeniyle gizli")
    if meta_notes:
        header_parts.append(f"<i>{' · '.join(meta_notes)}</i>")

    if search_query:
        header_parts.append(f"🔍 <b>Arama:</b> <code>{html.escape(search_query)}</code> ({total_items} sonuç)")

    header_text = "\n".join(header_parts) + "\n"

    if total_items == 0:
        if search_query:
            body_text = f"\n<i>'{html.escape(search_query)}' aramasına uygun ilan bulunamadı.</i>\n"
        elif filter_mode == FILTER_MATCH and visible_unverified:
            body_text = (
                f"\n<i>Profilinizle kesin eşleşen ilan yok. "
                f"Aşağıdan 🟡 Doğrulanamayan ({len(visible_unverified)}) sekmesine bakabilirsiniz.</i>\n"
            )
        elif filter_mode != FILTER_ALL:
            body_text = "\n<i>Bu sekmede gösterilecek ilan bulunamadı.</i>\n"
        else:
            body_text = "\n<i>Profilinize uygun ilan bulunamadı.</i>\n"
        page_items = []
    else:
        start_idx = (page - 1) * PAGE_SIZE
        end_idx = start_idx + PAGE_SIZE
        page_items = display_items[start_idx:end_idx]

        sec_counts: dict[str, int] = {}
        for sec_name, _, _, _ in display_items:
            sec_counts[sec_name] = sec_counts.get(sec_name, 0) + 1

        # Only show section sub-headers when multiple sections appear on the same view (e.g. Tümü / Kayıtlılar)
        multi_sec_mode = len(sec_counts) > 1 or filter_mode == FILTER_ALL

        bot_uname = getattr(getattr(context, "bot", None), "username", None) or get_bot_username()
        if bot_uname and not get_bot_username():
            set_bot_username(bot_uname)

        body_cards = []
        current_section = None
        for i, (sec_name, job, pos, res) in enumerate(page_items, start=start_idx + 1):
            if multi_sec_mode and sec_name != current_section:
                current_section = sec_name
                cnt = sec_counts.get(sec_name, 0)
                if sec_name == "Eşleşenler":
                    body_cards.append(f"\n<b>🟢 Eşleşenler ({cnt})</b>")
                elif sec_name == "Doğrulanamayanlar":
                    body_cards.append(f"\n<b>🟡 Doğrulanamayanlar ({cnt})</b>")
                elif sec_name == "Yakın İlanlar":
                    body_cards.append(f"\n<b>💡 Yakın İlanlar ({cnt})</b>")
                elif sec_name == "Uyumsuzlar":
                    body_cards.append(f"\n<b>🔴 Uyumsuzlar ({cnt})</b>")

            pos_key = position_action_key(job, pos)
            card = format_position_card(
                job,
                pos,
                res,
                index_on_page=i,
                user_actions=_pos_actions(job, pos),
                user_note=notes_map.get(pos_key),
                is_preferred=matches_any_keyword(job, pos, prefer_kws),
                compact=True,
                now=now,
                bot_username=bot_uname,
            )
            body_cards.append(card.rstrip("\n"))

        body_text = "\n" + "\n".join(body_cards) + "\n"

    full_message = header_text + body_text

    # Build clean, minimal inline keyboard
    keyboard_rows: list[list[InlineKeyboardButton]] = []
    show_inc_int = 1 if show_incompatible else 0

    # Row 1: Single sleek row of Detail quick-tap buttons (🔍 1  🔍 2  🔍 3  🔍 4  🔍 5)
    # Tapping opens full detail view with '📄 Resmî PDF'i İndir' (for SBB), '📋 Şartların tamamı', Save/Applied/Hide, Notes, and .ics.
    if page_items:
        detail_buttons = [
            InlineKeyboardButton(
                f"🔍 {i}. Detay" if len(page_items) <= 2 else f"🔍 {i}",
                callback_data=f"ilan_dt:{user_id}:{pos.id}:{page}:{show_inc_int}:{filter_mode}",
            )
            for i, (_, _, pos, _) in enumerate(page_items, start=(page - 1) * PAGE_SIZE + 1)
        ]
        keyboard_rows.append(detail_buttons)

    # Status & Quick Filter Tabs
    def _flbl(code: str, label: str) -> str:
        return f"✓ {label}" if filter_mode == code else label

    def _pg_cb(pg: int, show_inc: int, fmode: str = filter_mode) -> str:
        base = f"ilan_pg:{user_id}:{pg}:{show_inc}"
        return base if fmode == FILTER_ALL else f"{base}:{fmode}"

    # Row 2: Primary Status Tabs (🟢 Eşleşen | 🟡 Belirsiz | Tümü)
    keyboard_rows.append([
        InlineKeyboardButton(
            _flbl(FILTER_MATCH, f"🟢 Eşleşen ({len(visible_matched)})"),
            callback_data=_pg_cb(1, 0, FILTER_MATCH),
        ),
        InlineKeyboardButton(
            _flbl(FILTER_UNVERIFIED, f"🟡 Belirsiz ({len(visible_unverified)})"),
            callback_data=_pg_cb(1, 0, FILTER_UNVERIFIED),
        ),
        InlineKeyboardButton(
            _flbl(FILTER_ALL, "Tümü"),
            callback_data=_pg_cb(1, 0, FILTER_ALL),
        ),
    ])

    # Row 3: Personal & Quick Filters
    filter_row_3 = [
        InlineKeyboardButton(_flbl(FILTER_NEW, "🆕 3 Gün"), callback_data=_pg_cb(1, 0, FILTER_NEW)),
        InlineKeyboardButton(_flbl(FILTER_NOKPSS, "KPSS'siz"), callback_data=_pg_cb(1, 0, FILTER_NOKPSS)),
        InlineKeyboardButton(
            _flbl(FILTER_SAVED, f"⭐ ({active_saved_cnt})"),
            callback_data=_pg_cb(1, 0, FILTER_SAVED),
        ),
        InlineKeyboardButton(
            _flbl(FILTER_APPLIED, f"✅ ({active_applied_cnt})"),
            callback_data=_pg_cb(1, 0, FILTER_APPLIED),
        ),
    ]
    keyboard_rows.append(filter_row_3)

    # Row 4 (Optional): Near-miss / Hidden / Incompatible toggle — only when non-empty
    extra_row: list[InlineKeyboardButton] = []
    if active_near_cnt > 0 or filter_mode == FILTER_NEAR_MISS:
        extra_row.append(
            InlineKeyboardButton(
                _flbl(FILTER_NEAR_MISS, f"💡 Yakın ({active_near_cnt})"),
                callback_data=_pg_cb(1, 0, FILTER_NEAR_MISS),
            )
        )
    if active_hidden_cnt > 0 or filter_mode == FILTER_HIDDEN:
        extra_row.append(
            InlineKeyboardButton(
                _flbl(FILTER_HIDDEN, f"🙈 Gizli ({active_hidden_cnt})"),
                callback_data=_pg_cb(1, 0, FILTER_HIDDEN),
            )
        )
    if len(incompatible) > 0 and filter_mode == FILTER_ALL:
        if not show_incompatible:
            extra_row.append(
                InlineKeyboardButton(
                    f"❌ Uyumsuz ({len(incompatible)})",
                    callback_data=_pg_cb(1, 1, FILTER_ALL),
                )
            )
        else:
            extra_row.append(
                InlineKeyboardButton(
                    "🙈 Uyumsuzları gizle",
                    callback_data=_pg_cb(1, 0, FILTER_ALL),
                )
            )
    if extra_row:
        keyboard_rows.append(extra_row)

    if search_query:
        keyboard_rows.append(
            [InlineKeyboardButton(f"✖️ Aramayı Temizle ({search_query[:20]})", callback_data=f"ilan_clrq:{user_id}")]
        )

    # Pagination row (only shown when > 1 page)
    if total_pages > 1:
        nav_row: list[InlineKeyboardButton] = []
        if page > 1:
            nav_row.append(InlineKeyboardButton("◀️ Önceki", callback_data=_pg_cb(page - 1, show_inc_int)))
        nav_row.append(InlineKeyboardButton(f"{page} / {total_pages}", callback_data=f"ilan_noop:{user_id}"))
        if page < total_pages:
            nav_row.append(InlineKeyboardButton("Sonraki ▶️", callback_data=_pg_cb(page + 1, show_inc_int)))
        keyboard_rows.append(nav_row)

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
                # If message split required, edit first chunk with markup and send remaining as new messages
                await update.callback_query.edit_message_text(
                    chunks[0],
                    reply_markup=reply_markup,
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )
                for chunk in chunks[1:]:
                    await update.callback_query.message.reply_text(
                        chunk, parse_mode="HTML", disable_web_page_preview=True
                    )
        except Exception as exc:
            if "message is not modified" in str(exc).lower():
                return
            logger.warning("Failed to edit message in ilanlar page: %s", type(exc).__name__)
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

def format_all_conditions_message(job: Job, pos: JobPosition) -> str:
    """Format full uncontrolled conditions breakdown message with category headers and raw text."""
    inst_str = job.institution if (job.institution and job.institution.strip()) else "belirtilmemiş"
    pos_title = clean_display_title(pos.advertisement_title or pos.title)
    _, _, _, iln_no = extract_job_links_and_meta(job)
    iln_str = iln_no if iln_no else (pos.source_position_id.split(":")[0] if pos.source_position_id else "belirtilmemiş")

    header = (
        "📋 <b>ŞARTLARIN TAMAMI</b>\n\n"
        f"🏢 <b>Kurum:</b> {html.escape(inst_str)}\n"
        f"📌 <b>Pozisyon:</b> {html.escape(pos_title)}\n"
        f"🆔 <b>İlan No:</b> {html.escape(iln_str)}\n\n"
        "Aşağıdaki şartlar sistem tarafından otomatik kontrol edilmemektedir, lütfen başvurmadan önce inceleyiniz:\n\n"
    )

    raw_list = pos.uncontrolled_conditions
    if not raw_list and pos.general_conditions:
        try:
            gc = json.loads(pos.general_conditions)
            if isinstance(gc, dict) and gc.get("uncontrolled_conditions"):
                raw_list = gc["uncontrolled_conditions"]
        except (json.JSONDecodeError, TypeError) as exc:
            logger.warning("pos.general_conditions ayrıştırılamadı: %s", type(exc).__name__)
            raw_list = []

    categorized: dict[str, list[str]] = {}
    unparsed_items: list[str] = []

    for item in (raw_list or []):
        txt = item if isinstance(item, str) else getattr(item, "raw_text", str(item))
        # Exclude Görev Tanımı (A5)
        if any(w in txt.lower() for w in ["görev tanımı", "görev tanimi", "görevler"]):
            continue
        cat, clean_txt = categorize_uncontrolled_item(txt)
        # Strip leading list markers ("- ", "• ", "• - ") so we never render double bullets
        clean_txt = re.sub(r"^(?:[-•*–—]\s+)+", "", clean_txt).strip()
        if not clean_txt:
            continue
        # Cap text at 300 characters
        if len(clean_txt) > 300:
            clean_txt = clean_txt[:297] + "..."
        if cat in ("Ayrıştırılamayan maddeler", "Diğer"):
            # Skip pure bare section headings or dangling intro lines with no condition content
            if _BARE_UNPARSED_HEADING_RE.match(clean_txt):
                continue
            if len(clean_txt) < 80 and re.search(r"(?:pozisyonu|kadrosu)\s+için\s*[:;]?$", clean_txt, re.IGNORECASE):
                continue
            unparsed_items.append(clean_txt)
        else:
            categorized.setdefault(cat, []).append(clean_txt)

    body_parts = []
    for cat, items in categorized.items():
        body_parts.append(f"<b>🔹 {html.escape(cat)}</b>")
        for it in items:
            body_parts.append(f"• {html.escape(it)}")
        body_parts.append("")

    if unparsed_items:
        body_parts.append("<b>❓ Ayrıştırılamayan maddeler</b>")
        for it in unparsed_items:
            body_parts.append(f"• {html.escape(it)}")
        body_parts.append("")

    return header + "\n".join(body_parts).rstrip()


async def sartlarin_tamami_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Callback triggered from '📋 Şartların tamamı' button to send detailed condition message."""
    query = update.callback_query
    if not query:
        return

    data = query.data or ""
    parts = data.split(":")
    if len(parts) < 2 or not parts[1].strip():
        logger.warning("Corrupted sart callback data received")
        await query.answer()
        return

    pos_id_raw = parts[1].strip()
    await query.answer()

    service = IlanlarService()
    job, pos = None, None
    try:
        jobs = service.job_repo.list_all_jobs(include_quarantined=False)
        for j in jobs:
            for p in j.positions:
                if str(p.id) == pos_id_raw or str(p.source_position_id) == pos_id_raw:
                    job, pos = j, p
                    break
            if job:
                break
    except Exception as exc:
        logger.warning("Error fetching position for sart callback: %s", type(exc).__name__)

    if not job or not pos:
        if query.message:
            await query.message.reply_text("⚠️ Pozisyon bilgisi bulunamadı veya ilan kaldırılmış.")
        return

    msg = format_all_conditions_message(job, pos)
    chunks = split_telegram_message(msg, max_length=MAX_TELEGRAM_MSG_LEN)
    if query.message:
        for chunk in chunks:
            await query.message.reply_text(chunk, parse_mode="HTML", disable_web_page_preview=True)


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

    # Handle sart callback directly if routed here
    if prefix == "sart":
        await sartlarin_tamami_callback_handler(update, context)
        return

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

    if prefix == "ilan_noop":
        await query.answer()
        return

    if prefix == "ilan_del":
        await query.answer()
        if query.message:
            try:
                await query.message.delete()
            except Exception:
                pass
        return

    if prefix == "ilan_clrq":
        await query.answer("Arama filtresi temizlendi.")
        if hasattr(context, "user_data") and isinstance(context.user_data, dict):
            context.user_data.pop("ilanlar_query", None)
        await render_ilanlar_page(
            update=update,
            context=context,
            user_id=target_user_id,
            page=1,
            show_incompatible=False,
            is_edit=True,
            filter_mode=FILTER_ALL,
            search_query="",
        )
        return

    if prefix == "ilan_pdf":
        # Format: ilan_pdf:user_id:job_id
        if len(parts) < 3:
            await query.answer("PDF bilgisi eksik.")
            return
        try:
            job_id_target = int(parts[2])
        except ValueError:
            await query.answer("Geçersiz ilan kimliği.")
            return

        service = IlanlarService()
        target_job = None
        for j in service.job_repo.list_all_jobs(include_quarantined=False):
            if j.id == job_id_target:
                target_job = j
                break

        if not target_job:
            await query.answer("İlan bulunamadı.", show_alert=True)
            return

        await query.answer("📄 Resmî PDF gönderiliyor...")
        pdf_bytes, filename = await asyncio.to_thread(fetch_sbb_pdf_bytes, target_job)
        if pdf_bytes and query.message:
            _, basv_u, edev_u, _ = extract_job_links_and_meta(target_job)
            apply_u = edev_u or basv_u
            cap_lines = [
                f"📄 <b>{html.escape(_pretty_institution(target_job.institution))}</b>",
                html.escape(target_job.title or ""),
            ]
            if apply_u:
                cap_lines.append(f'🔗 <a href="{html.escape(apply_u, quote=True)}">Başvuru</a>')
            await query.message.reply_document(
                document=io.BytesIO(pdf_bytes),
                filename=filename,
                caption="\n".join(cap_lines)[:1024],
                parse_mode="HTML",
                reply_markup=InlineKeyboardMarkup(
                    [[InlineKeyboardButton("✖️ Kapat", callback_data=f"ilan_del:{target_user_id}")]]
                ),
            )
        elif query.message:
            await query.message.reply_text(
                f"⚠️ <b>{html.escape(_pretty_institution(target_job.institution))}</b> ilanının PDF dosyasına şu an ulaşılamıyor.",
                parse_mode="HTML",
            )
        return

    if prefix == "ilan_act":
        # Format: ilan_act:user_id:pos_id:action_code:origin...
        if len(parts) < 5:
            await query.answer("İşlem verisi eksik.")
            return
        pos_id_raw = parts[2]
        action_name = _ACTION_CODE_MAP.get(parts[3])
        origin_parts = parts[4:]
        if not action_name:
            await query.answer("Geçersiz işlem.")
            return

        service = IlanlarService()
        job, pos = None, None
        for j in service.job_repo.list_all_jobs(include_quarantined=False):
            for p in j.positions:
                if str(p.id) == pos_id_raw or str(p.source_position_id) == pos_id_raw:
                    job, pos = j, p
                    break
            if job:
                break

        if not job or not pos:
            await query.answer("Pozisyon bulunamadı veya kaldırılmış.")
            return

        pos_key = position_action_key(job, pos)
        action_repo = PositionActionRepository(service.db_path)
        now_enabled = action_repo.toggle_action(target_user_id, pos_key, action_name)
        toast_map = {
            ("saved", True): "⭐ İlan favorilere kaydedildi.",
            ("saved", False): "Favorilerden çıkarıldı.",
            ("applied", True): "✅ Başvuruldu olarak işaretlendi.",
            ("applied", False): "Başvuru işareti kaldırıldı.",
            ("hidden", True): "🙈 İlan gizlendi (Filtre → Gizli'den geri açabilirsiniz).",
            ("hidden", False): "👁️ İlan tekrar görünür yapıldı.",
        }
        await query.answer(toast_map[(action_name, now_enabled)])
        active_actions = action_repo.get_position_actions(target_user_id, pos_key)

        origin_str = ":".join(origin_parts)
        action_row = build_position_action_buttons(
            target_user_id,
            pos.id if pos.id is not None else pos_id_raw,
            active_actions,
            origin_str,
        )

        if origin_parts[0] == "notif":
            rows: list[list[InlineKeyboardButton]] = []
            if pos.id is not None:
                rows.append([InlineKeyboardButton("📋 Şartların tamamı", callback_data=f"sart:{str(pos.id)[:50]}")])
            rows.append(action_row)
            try:
                await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(rows))
            except Exception as exc:
                logger.debug("Bildirim düğmeleri güncellenemedi: %s", type(exc).__name__)
            return

        if origin_parts[0] == "dt":
            page = int(origin_parts[1]) if len(origin_parts) > 1 else 1
            show_inc = bool(int(origin_parts[2])) if len(origin_parts) > 2 else False
            fmode = origin_parts[3] if len(origin_parts) > 3 and origin_parts[3] in VALID_FILTERS else FILTER_ALL
            back_cb = f"ilan_pg:{target_user_id}:{page}:{1 if show_inc else 0}"
            if fmode != FILTER_ALL:
                back_cb = f"{back_cb}:{fmode}"
            rows = [
                [InlineKeyboardButton("🔙 İlan Listesine Dön", callback_data=back_cb)],
                action_row,
            ]
            if pos.id is not None:
                rows.append([InlineKeyboardButton("📋 Şartların tamamı", callback_data=f"sart:{str(pos.id)[:50]}")])
            try:
                await query.edit_message_reply_markup(reply_markup=InlineKeyboardMarkup(rows))
            except Exception as exc:
                logger.debug("Detay düğmeleri güncellenemedi: %s", type(exc).__name__)
            return
        return

    await query.answer()

    if prefix == "ilan_pg":
        # Format: ilan_pg:user_id:page:show_incompatible[:filter_mode]
        page = int(parts[2]) if len(parts) > 2 else 1
        show_inc = bool(int(parts[3])) if len(parts) > 3 else False
        fmode = parts[4] if len(parts) > 4 and parts[4] in VALID_FILTERS else FILTER_ALL
        await render_ilanlar_page(
            update=update,
            context=context,
            user_id=target_user_id,
            page=page,
            show_incompatible=show_inc,
            is_edit=True,
            filter_mode=fmode,
        )
    elif prefix == "ilan_dt":
        # Format: ilan_dt:user_id:pos_id:page:show_incompatible[:filter_mode]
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
        fmode = parts[5] if len(parts) > 5 and parts[5] in VALID_FILTERS else FILTER_ALL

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

        user_profile = service.get_user_profile(target_user_id)
        match_res = service.matching_engine.match(user_profile, pos) if user_profile else None
        bot_uname = getattr(getattr(context, "bot", None), "username", None) or get_bot_username()
        detail_text = format_position_detail(job, pos, res=match_res, bot_username=bot_uname)
        pos_key = position_action_key(job, pos)
        try:
            active_actions = PositionActionRepository(service.db_path).get_position_actions(target_user_id, pos_key)
        except Exception:
            active_actions = set()
        try:
            existing_note = UserExtrasRepository(service.db_path).get_note(target_user_id, pos_key)
        except Exception:
            existing_note = None

        if existing_note:
            detail_text += f"\n\n📝 <b>Kişisel Notunuz:</b>\n{html.escape(existing_note)}"

        origin_str = f"dt:{page}:{1 if show_inc else 0}:{fmode}"
        back_cb = f"ilan_pg:{target_user_id}:{page}:{1 if show_inc else 0}"
        if fmode != FILTER_ALL:
            back_cb = f"{back_cb}:{fmode}"
        note_lbl = "📝 Notu Düzenle" if existing_note else "📝 Not Ekle"
        detail_rows: list[list[InlineKeyboardButton]] = [
            [InlineKeyboardButton("🔙 İlan Listesine Dön", callback_data=back_cb)],
        ]
        if is_sbb_job(job) and job.id is not None:
            detail_rows.append(
                [InlineKeyboardButton("📄 Resmî PDF'i İndir", callback_data=f"ilan_pdf:{target_user_id}:{job.id}")]
            )
        detail_rows.extend([
            build_position_action_buttons(target_user_id, pos_id, active_actions, origin_str),
            [
                InlineKeyboardButton(note_lbl, callback_data=f"ilan_note:{target_user_id}:{pos_id}"),
                InlineKeyboardButton("📅 Takvime Ekle (.ics)", callback_data=f"ilan_ics:{target_user_id}:{pos_id}"),
            ],
        ])
        if pos.uncontrolled_conditions or pos.general_conditions:
            detail_rows.append(
                [InlineKeyboardButton("📋 Şartların tamamı", callback_data=f"sart:{str(pos_id)[:50]}")]
            )
        reply_markup = InlineKeyboardMarkup(detail_rows)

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
            logger.warning("Error rendering detail view: %s", type(exc).__name__)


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
