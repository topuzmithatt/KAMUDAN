"""Source adapter converting SBB Kamu İlan HTML listings and extracted PDF text into domain models."""

from __future__ import annotations

import datetime
import hashlib
import html as html_lib
import json
import logging
import re
from typing import Any, Sequence
from urllib.parse import parse_qs, quote, urlparse

from bs4 import BeautifulSoup

from kamudan.models import FieldStatus, Job, JobPosition
from kamudan.repositories.qualification_repository import QualificationRepository, normalize_tr
from kamudan.scrapers.pdf_extractor import ExtractedPdfTable, PdfExtractionResult
from kamudan.scrapers.text_parser import PositionTextParser, compute_text_hash
from kamudan.services.location_resolver import get_location_resolver

logger = logging.getLogger(__name__)

SBB_BASE_URL = "https://kamuilan.sbb.gov.tr/"
SBB_SOURCE_NAME = "sbb_kamuilan"

ACADEMIC_FILTER_REGEX = re.compile(
    r"\b(?:öğretim\s+üyesi|öğretim\s+görevlisi|araştırma\s+görevlisi|doçent|profesör|"
    r"doktor\s+öğretim|dr\.?\s*öğr\.?\s*üyesi|akademik\s+personel|öğretim\s+elemanı)\b",
    re.IGNORECASE,
)

CANCELLATION_FILTER_REGEX = re.compile(
    r"^\s*(?:iptal\s+ilanı|ilan\s+iptali|düzeltme\s+ilanı)\s*$",
    re.IGNORECASE,
)

_TR_MONTH_MAP: dict[str, int] = {
    "ocak": 1,
    "subat": 2,
    "şubat": 2,
    "mart": 3,
    "nisan": 4,
    "mayis": 5,
    "mayıs": 5,
    "haziran": 6,
    "temmuz": 7,
    "agustos": 8,
    "ağustos": 8,
    "eylul": 9,
    "eylül": 9,
    "ekim": 10,
    "kasim": 11,
    "kasım": 11,
    "aralik": 12,
    "aralık": 12,
}

_CITY_ALIASES: dict[str, str] = {
    "alanya": "ANTALYA",
    "gebze": "KOCAELİ",
    "tarsus": "MERSİN",
    "iskenderun": "HATAY",
    "bandirma": "BALIKESİR",
    "bandırma": "BALIKESİR",
    "cerrahpasa": "İSTANBUL",
    "cerrahpaşa": "İSTANBUL",
    "marmara": "İSTANBUL",
    "bogazici": "İSTANBUL",
    "boğaziçi": "İSTANBUL",
    "odtü": "ANKARA",
    "odtu": "ANKARA",
    "hacettepe": "ANKARA",
    "gazi": "ANKARA",
    "ege": "İZMİR",
    "dokuz eylul": "İZMİR",
    "dokuz eylül": "İZMİR",
    "uludag": "BURSA",
    "uludağ": "BURSA",
    "anadolu": "ESKİŞEHİR",
    "osmangazi": "ESKİŞEHİR",
    "erciyes": "KAYSERİ",
    "selcuk": "KONYA",
    "selçuk": "KONYA",
    "cukurova": "ADANA",
    "çukurova": "ADANA",
    "akdeniz": "ANTALYA",
    "karadeniz teknik": "TRABZON",
    "ondokuz mayis": "SAMSUN",
    "ondokuz mayıs": "SAMSUN",
    "ataturk": "ERZURUM",
    "atatürk": "ERZURUM",
    "firat": "ELAZIĞ",
    "fırat": "ELAZIĞ",
    "inonu": "MALATYA",
    "inönü": "MALATYA",
    "dicle": "DİYARBAKIR",
    "pamukkale": "DENİZLİ",
    "trakya": "EDİRNE",
    "cumhuriyet": "SİVAS",
    "harran": "ŞANLIURFA",
}

_TURKISH_PROVINCES = [
    "ADANA", "ADIYAMAN", "AFYONKARAHİSAR", "AĞRI", "AKSARAY", "AMASYA", "ANKARA", "ANTALYA",
    "ARDAHAN", "ARTVİN", "AYDIN", "BALIKESİR", "BARTIN", "BATMAN", "BAYBURT", "BİLECİK",
    "BİNGÖL", "BİTLİS", "BOLU", "BURDUR", "BURSA", "ÇANAKKALE", "ÇANKIRI", "ÇORUM",
    "DENİZLİ", "DİYARBAKIR", "DÜZCE", "EDİRNE", "ELAZIĞ", "ERZİNCAN", "ERZURUM", "ESKİŞEHİR",
    "GAZİANTEP", "GİRESUN", "GÜMÜŞHANE", "HAKKARİ", "HATAY", "IĞDIR", "ISPARTA", "İSTANBUL",
    "İZMİR", "KAHRAMANMARAŞ", "KARABÜK", "KARAMAN", "KARS", "KASTAMONU", "KAYSERİ", "KİLİS",
    "KIRIKKALE", "KIRKLARELİ", "KIRŞEHİR", "KOCAELİ", "KONYA", "KÜTAHYA", "MALATYA", "MANİSA",
    "MARDİN", "MERSİN", "MUĞLA", "MUŞ", "NEVŞEHİR", "NİĞDE", "ORDU", "OSMANİYE", "RİZE",
    "SAKARYA", "SAMSUN", "ŞANLIURFA", "SİİRT", "SİNOP", "ŞIRNAK", "SİVAS", "TEKİRDAĞ",
    "TOKAT", "TRABZON", "TUNCELİ", "UŞAK", "VAN", "YALOVA", "YOZGAT", "ZONGULDAK",
]

_MULTI_ROLE_HINTS_RE = re.compile(
    r"\b(?:sözleşmeli\s+personel\s+alacak|sözleşmeli\s+personel\s+alım|adet\s+sözleşmeli\s+personel|"
    r"sözleşmeli\s+alan\s+uzmanı|proje\s+bazlı\s+sözleşmeli)\b",
    re.IGNORECASE,
)


def is_academic_listing(institution: str, title: str, category: str = "") -> bool:
    """Return True if an SBB listing is an out-of-scope academic faculty/researcher ad."""
    norm = normalize_tr(f"{institution} {title} {category}")
    if "akademik" in norm:
        return True
    return bool(ACADEMIC_FILTER_REGEX.search(norm))


def _build_sbb_url(kod: str, href: str = "") -> str:
    """Build a valid SBB detail URL preserving percent-encoding (%2b, %2f) required by ASP.NET."""
    h = (href or "").strip()
    if h:
        if h.startswith("http"):
            return h
        return SBB_BASE_URL + h.lstrip("/")
    return f"{SBB_BASE_URL}ilanDetay.aspx?kod={quote(kod, safe='')}"


def parse_sbb_index_html(
    html_text: str,
    include_academic: bool = False,
    include_cancellations: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """
    Parse SBB main page HTML into normalized unique listing metadata dicts.
    Deduplicates both by `kod` and semantically by (institution, title, date_range)
    preferring `#nav2` over `#manset` (SBB renders each headline ad twice with different AES IVs).
    """
    soup = BeautifulSoup(html_text or "", "html.parser")
    raw_items: list[dict[str, Any]] = []
    seen_kods: set[str] = set()

    for a in soup.find_all("a", href=re.compile(r"ilanDetay\.aspx\?kod=", re.I)):
        href = html_lib.unescape(a.get("href", "")).strip()
        qs = parse_qs(urlparse(href).query)
        kod = (qs.get("kod") or [""])[0].strip()
        if not kod or kod in seen_kods:
            continue
        seen_kods.add(kod)

        black = a.find(class_="black")
        patrol = a.find(class_="patrol")
        h5date = a.find(class_="h5date")

        if black or patrol:
            institution = black.get_text(" ", strip=True) if black else ""
            title = patrol.get_text(" ", strip=True) if patrol else a.get_text(" ", strip=True)
            date_range = h5date.get_text(" ", strip=True) if h5date else ""
        else:
            raw_lines = [ln.strip() for ln in a.get_text("\n", strip=True).split("\n") if ln.strip()]
            institution = raw_lines[0] if len(raw_lines) >= 1 else ""
            title = raw_lines[1] if len(raw_lines) >= 2 else institution
            date_range = raw_lines[2] if len(raw_lines) >= 3 else ""
            m_paren = re.search(r"\(\s*([^()]*?-\s*[^()]*?)\s*\)\s*$", title)
            if m_paren and not date_range:
                date_range = m_paren.group(1).strip()
                title = title[: m_paren.start()].strip()

        institution = re.sub(r"\s+", " ", institution).strip()
        title = re.sub(r"\s+", " ", title).strip()
        date_range = re.sub(r"\s+", " ", date_range).strip("() ")

        category = ""
        for p in a.parents:
            pid = p.get("id") if hasattr(p, "get") else None
            if pid and pid not in ("form1",):
                category = pid
                break

        is_acad = is_academic_listing(institution, title, category)
        is_cancel = bool(CANCELLATION_FILTER_REGEX.match(normalize_tr(title)))

        raw_items.append(
            {
                "kod": kod,
                "href": href,
                "url": _build_sbb_url(kod, href),
                "institution": institution or "Kamu Kurumu",
                "title": title or "Kamu Personeli Alım İlanı",
                "date_range": date_range,
                "category": category,
                "is_academic": is_acad,
                "is_cancellation": is_cancel,
            }
        )

    # Prefer main list (#nav2 / #UpdatePanel1) over headline carousel (#manset) when deduplicating
    prioritized = sorted(raw_items, key=lambda x: 1 if x.get("category") == "manset" else 0)
    all_items: list[dict[str, Any]] = []
    seen_sem: set[tuple[str, str, str]] = set()
    manset_dups = 0
    for it in prioritized:
        sem_key = (
            normalize_tr(it["institution"]),
            normalize_tr(it["title"]),
            normalize_tr(it["date_range"]),
        )
        if sem_key in seen_sem:
            manset_dups += 1
            continue
        seen_sem.add(sem_key)
        all_items.append(it)

    academic_skipped = 0
    cancellation_skipped = 0
    filtered: list[dict[str, Any]] = []
    for item in all_items:
        if item["is_academic"] and not include_academic:
            academic_skipped += 1
            continue
        if item["is_cancellation"] and not include_cancellations:
            cancellation_skipped += 1
            continue
        filtered.append(item)

    stats = {
        "total_unique": len(all_items),
        "in_scope": len(filtered),
        "academic_skipped": academic_skipped,
        "cancellation_skipped": cancellation_skipped,
        "manset_duplicates_skipped": manset_dups,
    }
    return filtered, stats


def parse_sbb_archive_html(
    html_text: str,
    year_hint: int | None = None,
    include_academic: bool = False,
    include_cancellations: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Parse SBB archive results inside `<ul id='nav2'>` timeline with exact archive dates."""
    soup = BeautifulSoup(html_text or "", "html.parser")
    nav = soup.find(id="nav2") or soup.find(id="UpdatePanel1") or soup

    all_items: list[dict[str, Any]] = []
    seen_kods: set[str] = set()

    for li in nav.find_all("li"):
        time_el = li.find("time")
        date_text = time_el.get_text(" ", strip=True) if time_el else ""
        if not date_text and year_hint:
            date_text = f"01 Ocak {year_hint}"

        for a in li.find_all("a", href=re.compile(r"ilanDetay\.aspx\?kod=", re.I)):
            href = html_lib.unescape(a.get("href", "")).strip()
            qs = parse_qs(urlparse(href).query)
            kod = (qs.get("kod") or [""])[0].strip()
            if not kod or kod in seen_kods:
                continue
            seen_kods.add(kod)

            p1 = a.find(class_="alt_p1")
            p2 = a.find(class_="alt_p2")
            inst = p1.get_text(" ", strip=True) if p1 else ""
            title = p2.get_text(" ", strip=True) if p2 else a.get_text(" ", strip=True)
            inst = re.sub(r"\s+", " ", inst).strip() or "Kamu Kurumu"
            title = re.sub(r"\s+", " ", title).strip() or "SBB Arşiv İlanı"

            yr = year_hint
            m_yr = re.search(r"\b(20\d{2})\b", date_text)
            if m_yr:
                yr = int(m_yr.group(1))

            is_acad = is_academic_listing(inst, title, "arsiv")
            is_cancel = bool(CANCELLATION_FILTER_REGEX.match(normalize_tr(title)))
            all_items.append(
                {
                    "kod": kod,
                    "href": href,
                    "url": _build_sbb_url(kod, href),
                    "institution": inst,
                    "title": title,
                    "date_range": date_text,
                    "archive_year": yr,
                    "category": "arsiv",
                    "is_academic": is_acad,
                    "is_cancellation": is_cancel,
                    "is_archive": True,
                }
            )

    academic_skipped = 0
    cancellation_skipped = 0
    filtered: list[dict[str, Any]] = []
    for item in all_items:
        if item["is_academic"] and not include_academic:
            academic_skipped += 1
            continue
        if item["is_cancellation"] and not include_cancellations:
            cancellation_skipped += 1
            continue
        filtered.append(item)

    stats = {
        "total_unique": len(all_items),
        "in_scope": len(filtered),
        "academic_skipped": academic_skipped,
        "cancellation_skipped": cancellation_skipped,
    }
    return filtered, stats


def parse_sbb_date_range(
    date_range: str | None,
    pdf_text: str = "",
    ref_date: datetime.date | None = None,
) -> tuple[str | None, str | None, bool]:
    """
    Parse Turkish SBB date range (e.g. '8 Aralık - 8 Ocak' or '08.12.2026 - 22.12.2026')
    into ISO dates (start_iso, end_iso, date_uncertain).
    """
    today = ref_date or datetime.date.today()
    dr = (date_range or "").strip()

    # 1. Explicit full numeric range DD.MM.YYYY - DD.MM.YYYY
    m_full = re.search(
        r"(\d{1,2})[./](\d{1,2})[./](20\d{2})\s*[-–]\s*(\d{1,2})[./](\d{1,2})[./](20\d{2})",
        dr,
    )
    if m_full:
        try:
            d1 = datetime.date(int(m_full.group(3)), int(m_full.group(2)), int(m_full.group(1)))
            d2 = datetime.date(int(m_full.group(6)), int(m_full.group(5)), int(m_full.group(4)))
            return f"{d1.isoformat()}T00:00:00", f"{d2.isoformat()}T23:59:00", False
        except ValueError:
            pass

    # 2. Turkish month names with optional year: "8 Aralık - 22 Aralık" or "8 Aralık 2025 - 8 Ocak 2026"
    m_tr = re.search(
        r"(\d{1,2})\s+([A-Za-zÇĞİÖŞÜçğıöşü]+)(?:\s+(20\d{2}))?\s*[-–]\s*(\d{1,2})\s+([A-Za-zÇĞİÖŞÜçğıöşü]+)(?:\s+(20\d{2}))?",
        dr,
    )
    if m_tr:
        d1_day = int(m_tr.group(1))
        m1_num = _TR_MONTH_MAP.get(m_tr.group(2).lower())
        y1_explicit = int(m_tr.group(3)) if m_tr.group(3) else None
        d2_day = int(m_tr.group(4))
        m2_num = _TR_MONTH_MAP.get(m_tr.group(5).lower())
        y2_explicit = int(m_tr.group(6)) if m_tr.group(6) else None

        if m1_num and m2_num:
            # Prefer explicit year on card; otherwise use ref_date.year (never grab arbitrary future age-cutoff dates from PDF)
            inferred_year = y1_explicit or y2_explicit
            if inferred_year is None:
                inferred_year = today.year
                if today.month == 1 and m1_num == 12:
                    inferred_year = today.year - 1
                elif today.month >= 11 and m1_num <= 2:
                    inferred_year = today.year + 1

            y1 = y1_explicit or inferred_year
            if y2_explicit:
                y2 = y2_explicit
            elif m2_num < m1_num:
                y2 = y1 + 1
            else:
                y2 = y1

            try:
                start_d = datetime.date(y1, m1_num, d1_day)
                end_d = datetime.date(y2, m2_num, d2_day)
                return f"{start_d.isoformat()}T00:00:00", f"{end_d.isoformat()}T23:59:00", False
            except ValueError:
                pass

    # 2b. Single Turkish date with year (e.g. archive timeline heading "31 Aralık 2025")
    m_single = re.match(r"^\s*(\d{1,2})\s+([A-Za-zÇĞİÖŞÜçğıöşü]+)\s+(20\d{2})\s*$", dr)
    if m_single:
        m_num = _TR_MONTH_MAP.get(m_single.group(2).lower())
        if m_num:
            try:
                d_one = datetime.date(int(m_single.group(3)), m_num, int(m_single.group(1)))
                return f"{d_one.isoformat()}T00:00:00", f"{d_one.isoformat()}T23:59:00", False
            except ValueError:
                pass

    # 3. Fallback: try explicit application date pair inside PDF text
    if pdf_text:
        m_pdf = re.search(
            r"(\d{1,2})[./](\d{1,2})[./](20\d{2})\s*[-–]\s*(\d{1,2})[./](\d{1,2})[./](20\d{2})",
            pdf_text,
        )
        if m_pdf:
            try:
                d1 = datetime.date(int(m_pdf.group(3)), int(m_pdf.group(2)), int(m_pdf.group(1)))
                d2 = datetime.date(int(m_pdf.group(6)), int(m_pdf.group(5)), int(m_pdf.group(4)))
                if d2 >= d1:
                    return f"{d1.isoformat()}T00:00:00", f"{d2.isoformat()}T23:59:00", False
            except ValueError:
                pass

    return None, None, True


def normalize_institution_key(name: str | None) -> str:
    """Normalize Turkish institution names for cross-source Kariyer Kapısı deduplication."""
    if not name:
        return ""
    norm = normalize_tr(name)
    norm = re.sub(r"\bt\.?\s*c\.?\b", " ", norm)
    norm = re.sub(
        r"\b(?:baskanligi|genel mudurlugu|rektorlugu|bakanligi|belediye baskanligi|belediyesi|mudurlugu|isletmesi)\b",
        " ",
        norm,
    )
    norm = re.sub(r"[^a-z0-9]+", " ", norm).strip()
    return norm


def _title_tokens(title: str | None) -> set[str]:
    norm = normalize_tr(title or "")
    stop = {"alacak", "alimi", "ilani", "ilan", "personel", "adet", "kamu", "ve", "ile", "icin"}
    return {t for t in re.findall(r"[a-z0-9]{3,}", norm) if t not in stop and not t.isdigit()}


def _parse_iso_to_date(raw: str | None) -> datetime.date | None:
    if not raw or not str(raw).strip():
        return None
    try:
        return datetime.date.fromisoformat(str(raw).strip()[:10])
    except ValueError:
        return None


def _kk_institution_matches(sbb_inst: str, kk: Job) -> bool:
    """Match SBB institution key against Kariyer Kapısı institution, affiliated birim_adi, or title."""
    if not sbb_inst:
        return False
    for raw_cand in (kk.institution, kk.birim_adi):
        kk_inst = normalize_institution_key(raw_cand)
        if not kk_inst:
            continue
        if (sbb_inst == kk_inst) or (sbb_inst in kk_inst) or (kk_inst in sbb_inst):
            return True
    # Affiliated General Directorate placed inside KK title (e.g. "TARIM VE ORMAN BAKANLIĞI - DOĞA KORUMA VE MİLLİ PARKLAR...")
    if len(sbb_inst) >= 10:
        kk_title_key = normalize_institution_key(kk.title)
        if kk_title_key and sbb_inst in kk_title_key:
            return True
    return False


def find_duplicate_kariyer_kapisi_job(
    sbb_job: Job,
    existing_kk_jobs: Sequence[Job],
) -> Job | None:
    """
    Detect if an SBB job duplicates an existing Kariyer Kapısı job in the DB.
    Never modifies existing Kariyer Kapısı records; returns the matched KK Job if duplicate.
    """
    sbb_inst = normalize_institution_key(sbb_job.institution)
    sbb_end = _parse_iso_to_date(sbb_job.application_end)
    sbb_tokens = _title_tokens(sbb_job.title)

    for kk in existing_kk_jobs:
        if kk.source == SBB_SOURCE_NAME or (kk.source_job_id or "").startswith("sbb:"):
            continue

        # Direct ilan_no match
        if sbb_job.ilan_no and kk.ilan_no and sbb_job.ilan_no.strip().upper() == kk.ilan_no.strip().upper():
            return kk

        if not _kk_institution_matches(sbb_inst, kk):
            continue

        # Check deadline proximity (±2 days)
        kk_end = _parse_iso_to_date(kk.application_end)
        if sbb_end and kk_end:
            if abs((sbb_end - kk_end).days) > 2:
                continue

        # Check title / position overlap
        kk_title_all = kk.title + " " + " ".join(p.title for p in (kk.positions or []))
        kk_tokens = _title_tokens(kk_title_all)
        if not sbb_tokens or not kk_tokens:
            if sbb_end and kk_end and sbb_end == kk_end:
                return kk
            continue
        overlap = len(sbb_tokens & kk_tokens)
        denom = min(len(sbb_tokens), len(kk_tokens))
        if denom > 0 and (overlap / denom) >= 0.45:
            return kk

        # When institution has a single KK ad on the exact same deadline date and SBB uses a generic card title
        # (e.g. "8 MEMUR ALACAK", "2 SÜREKLİ İŞÇİ ALACAK", "2 SÖZLEŞMELİ PERSONEL ALACAK"), treat as duplicate
        if sbb_end and kk_end and sbb_end == kk_end:
            same_inst_date_kk = [
                other
                for other in existing_kk_jobs
                if other.source != SBB_SOURCE_NAME
                and not (other.source_job_id or "").startswith("sbb:")
                and _parse_iso_to_date(other.application_end) == sbb_end
                and _kk_institution_matches(sbb_inst, other)
            ]
            generic_sbb = bool(
                re.search(
                    r"^\s*\d*\s*(?:\([^)]+\)\s*)?(?:adet\s+)?(?:sözleşmeli\s+|sürekli\s+)?(?:personel|memur|işçi|uzman\s+personel)\s+al",
                    normalize_tr(sbb_job.title),
                )
            )
            if len(same_inst_date_kk) == 1 and generic_sbb:
                return kk

    return None


def _infer_city_from_institution(institution: str, pdf_text: str) -> str | None:
    """Infer province name(s) using the unified Turkey LocationResolver (81 provinces, 973 districts, 26 dev agencies, universities, public bodies)."""
    return get_location_resolver().resolve_city_string(
        institution=institution,
        text=pdf_text,
    )


def _extract_quota_from_title(title: str) -> int | None:
    m = re.search(r"\b(\d{1,4})\s*(?:\([^)]+\)\s*)?(?:adet\s+)?[A-Za-zÇĞİÖŞÜçğıöşü]", title or "")
    if m:
        val = int(m.group(1))
        if 1 <= val <= 5000:
            return val
    return None


def _normalize_pdf_text_for_parser(text: str) -> str:
    """Repair PDF-specific line wraps like 'KPSS\\nP3' and 'asgari 70\\n(Yetmiş) ve daha üzeri puan'."""
    if not text:
        return ""
    out = re.sub(r"\b(KPSS)\s*\n\s*(P\d{1,3})\b", r"\1 \2", text, flags=re.IGNORECASE)
    out = re.sub(r"\b(20\d{2})\s*\n\s*(KPSS)\b", r"\1 \2", out, flags=re.IGNORECASE)
    out = re.sub(
        r"\b(en\s+az|asgari|taban)\s+(\d+(?:[.,]\d+)?)\s*\n\s*(\([^)]*\)\s*(?:ve\s+(?:daha\s+)?)?(?:üzeri|üstü|puan))",
        r"\1 \2 \3",
        out,
        flags=re.IGNORECASE,
    )
    out = re.sub(r"\bve\s+(?:daha\s+)?üzeri(?:nde)?\s+(?:KPSS\s+)?puan\w*\b", "ve üzeri puan", out, flags=re.IGNORECASE)
    return out


def _distinct_kpss_level_groups(kpss_types: Sequence[str]) -> set[str]:
    """Map KPSS P-codes to education level groups to detect multi-level 4/B tables."""
    groups: set[str] = set()
    for t in kpss_types:
        u = str(t).upper()
        if u == "P94":
            groups.add("ortaogretim")
        elif u == "P93":
            groups.add("onlisans")
        elif u.startswith("P") and u[1:].isdigit():
            groups.add("lisans")
    return groups


_TABLE_DISQUALIFIER_HINTS = (
    "konu başlık",
    "soruların",
    "değerlendirme bileşen",
    "yazılı sınav",
    "sözlü sınav tarih",
    "sınav giriş",
    "ales",
    "ilan tarihi",
    "başvuru tarih",
    "başvuru yeri",
    "duyuru başlama",
    "özgeçmiş",
    "sınava girmeye hak",
    "kariyer kapısı",
    "pozisyonun bulunduğu",
    "görevlendirileceği ilçe",
    "tercih edilen",
)

_BROAD_FACULTY_RE = re.compile(
    r"\b(?:iktisadi\s+ve\s+idari\s+bilimler|siyasal\s+bilgiler|mühendislik\s+fakülte|"
    r"mühendislik\s+bölümler|sağlık\s+bilimleri\s+fakülte|fen[\s-]*edebiyat\s+fakülte|"
    r"eğitim\s+fakülte|teknoloji\s+fakülte|iletişim\s+fakülte|ziraat\s+fakülte|"
    r"orman\s+fakülte|veteriner\s+fakülte|ilahiyat\s+fakülte|güzel\s+sanatlar\s+fakülte|"
    r"fakültelerinin\s+ilgili|ilgili\s+bölümler|benzeri\s+bölüm|diğer\s+ilgili\s+bölüm|"
    r"alanlarından\s+birinden|genel\s+şartlar\s+ve\s+özel\s+şartlar|"
    r"en\s+az\s+dört\s+yıllık\s+eğitim\s+veren\s+fakültelerin\s+(?:iktisat|işletme|maliye|hukuk)\s+dışındaki)\b",
    re.IGNORECASE,
)

_KPSS_CODE_RE = re.compile(r"\b(?:KPSS\s*[-]?\s*)?(P\d{1,3})\b", re.IGNORECASE)
_SCORE_VAL_RE = re.compile(r"\b(5\d|6\d|7\d|8\d|9\d|100)(?:[.,](\d{1,2}))?\b")
_YEAR_VAL_RE = re.compile(r"\b(202[0-9])\b")


def _extract_kpss_types_from_text(text: str) -> list[str]:
    found: list[str] = []
    for m in _KPSS_CODE_RE.finditer(text or ""):
        code = m.group(1).upper()
        # Exclude non-KPSS codes like P0/P00 or P2026
        num = int(code[1:])
        if 1 <= num <= 125 and code not in found:
            found.append(code)
    return found


def _extract_score_from_cell(text: str) -> float | None:
    if not text:
        return None
    m = _SCORE_VAL_RE.search(text)
    if not m:
        return None
    val = float(f"{m.group(1)}.{m.group(2) or '0'}")
    if 50.0 <= val <= 100.0:
        return val
    return None


def _extract_quota_int(text: str) -> int | None:
    if not text:
        return None
    m = re.search(r"\b(\d{1,4})\b", text)
    if not m:
        return None
    val = int(m.group(1))
    return val if 1 <= val <= 5000 else None


def _map_table_columns(headers: list[str]) -> dict[str, list[int]]:
    """Map column indices of an ExtractedPdfTable to semantic roles."""
    roles: dict[str, list[int]] = {}

    def add(role: str, idx: int) -> None:
        roles.setdefault(role, []).append(idx)

    for idx, raw_h in enumerate(headers):
        h = normalize_tr(raw_h)
        if not h:
            continue
        if any(k in h for k in ("sınav konu", "yarışma sınav")):
            continue
        if any(k in h for k in ("sıra no", "unvan kodu", "ünvan kodu", "ilan kodu", "ilan no", "ilan sıra", "başvuru no", "başvuru kodu", "alan kodu")):
            add("code", idx)
        elif any(k in h for k in ("unvan", "ünvan", "pozisyon unvan", "kadro unvan", "pozisyon")):
            # Distinguish "Pozisyon Adedi" / "Pozisyon Derecesi" from "Pozisyon Unvanı"
            if any(k in h for k in ("adet", "adedi", "sayı", "kontenjan")):
                add("quota", idx)
            elif "derece" in h:
                add("degree", idx)
            else:
                add("title", idx)
        elif any(k in h for k in ("öğrenim", "eğitim düzey", "eğitim durum")):
            if "niteli" in h:
                add("nitelik", idx)
            else:
                add("edu_level", idx)
        elif any(k in h for k in ("taban puan", "en az puan", "asgari puan", "kpss puanı", "kpss taban")):
            add("kpss_score", idx)
        elif any(k in h for k in ("kpss", "puan türü", "başvuru türü", "başvuru puan")):
            add("kpss_type", idx)
        elif any(k in h for k in ("yds", "yabancı dil")):
            add("yds", idx)
        elif any(k in h for k in ("adet", "adedi", "kadro sayı", "kontenjan", "personel sayı", "işçi sayı", "sayı")):
            # Ignore "Sınava Çağrılacak Aday Sayısı" / "Mülakata Çağrılacak"
            if any(k in h for k in ("sınav", "mülakat", "çağrıl", "davet")):
                continue
            add("quota", idx)
        elif "cinsiyet" in h:
            add("gender", idx)
        elif any(k in h for k in ("görev yeri", "il / ilçe", "işe alınacağı", "istihdam edilecek il")):
            add("city", idx)
        elif any(
            k in h
            for k in (
                "niteli",
                "aranan",
                "aranılan",
                "ilan şart",
                "özel şart",
                "fakülte",
                "bölüm",
                "mezuniyet",
                "ihtisas",
                "görev",
            )
        ):
            add("nitelik", idx)
        elif any(k in h for k in ("istihdam edilecek", "alan")):
            add("title", idx)
    return roles


def _extract_cities_from_breakdown_tables(tables: list[ExtractedPdfTable]) -> list[str]:
    """Extract city names from GİB-style 'GÖREV YERİ | SAYI' tables without splitting them into separate roles."""
    cities: list[str] = []
    for tbl in tables:
        roles = _map_table_columns(tbl.headers)
        if "city" not in roles:
            continue
        # Only treat as city breakdown if it does NOT have position title/nitelik columns
        if "title" in roles or "nitelik" in roles or "kpss_type" in roles:
            continue
        city_col = roles["city"][0]
        for row in tbl.rows:
            if city_col >= len(row):
                continue
            c_raw = row[city_col].strip()
            if not c_raw:
                continue
            c_norm = normalize_tr(c_raw)
            if any(k in c_norm for k in ("toplam", "görev yeri", "sayı")):
                continue
            if "merkez" in c_norm or "başkanlığ" in c_norm:
                if "ANKARA" not in cities:
                    cities.append("ANKARA")
                continue
            for prov in get_location_resolver().extract_provinces_from_city_text(c_raw):
                if prov not in cities:
                    cities.append(prov)
    return cities


def _is_valid_position_table(tbl: ExtractedPdfTable) -> tuple[bool, dict[str, list[int]]]:
    """Classify whether an ExtractedPdfTable represents actual job positions/branches."""
    if not tbl.headers or not tbl.rows:
        return False, {}
    # Reject giant cross-tab province x role distribution matrices (e.g. İçişleri 23-38 columns)
    if len(tbl.headers) > 13:
        return False, {}
    joined_h = normalize_tr(" ".join(tbl.headers))
    if any(disq in joined_h for disq in _TABLE_DISQUALIFIER_HINTS):
        return False, {}
    roles = _map_table_columns(tbl.headers)
    # Reject exam-topic tables ("KONULAR* | Soruların Testteki...") unless they clearly carry position identity + quota
    if "konular" in joined_h and not (("nitelik" in roles or "title" in roles) and "quota" in roles):
        return False, {}
    # Pure city-quota breakdown is NOT a position table
    if set(roles.keys()).issubset({"city", "quota", "code"}):
        return False, {}
    has_identity = "title" in roles or "nitelik" in roles
    if not has_identity or len(roles) < 2:
        return False, {}
    # Reject 2-column layout boxes unless one column is explicitly Bölüm/Unvan and the other is Quota/Nitelik/KPSS
    if len(tbl.headers) == 2 and not (
        ("title" in roles or "nitelik" in roles)
        and ("quota" in roles or "nitelik" in roles or "kpss_type" in roles)
    ):
        return False, {}
    # Reject province/directorate quota distribution matrices where nitelik cells are mostly numbers/'-'
    if len(tbl.rows) >= 6:
        nitelik_cols = roles.get("nitelik", [])
        if nitelik_cols:
            numeric_or_blank = 0
            for r in tbl.rows[:30]:
                txt = " ".join(r[c] for c in nitelik_cols if c < len(r)).strip()
                alpha_only = re.sub(r"[^a-zçğıöşü]+", "", normalize_tr(txt))
                if len(alpha_only) < 4:
                    numeric_or_blank += 1
            sample_n = min(len(tbl.rows), 30)
            if numeric_or_blank / max(1, sample_n) >= 0.5:
                return False, {}
        elif "kpss_type" not in roles and "edu_level" not in roles:
            return False, {}
    return True, roles


def _strip_leading_quota_from_title(title: str) -> str:
    """Turn '24 TARIM VE ORMAN UZMAN YARDIMCISI ALACAK' into 'Tarım ve Orman Uzman Yardımcısı'."""
    t = re.sub(r"^\s*\d{1,4}\s*(?:\([^)]+\)\s*)?(?:ADET\s+)?", "", title or "", flags=re.IGNORECASE)
    t = re.sub(r"\s+(?:ALACAK|ALIMI|ALIM\s+İLANI)\s*$", "", t, flags=re.IGNORECASE).strip()
    return t or (title or "Kamu Personeli")


_NON_APPLY_URL_HINTS = (
    "kamuilan.sbb.gov.tr",
    "dokuman.osym.gov.tr",
    "esdegerlik",
    "uluslararasi-yabanci-dil",
    "yok.gov.tr",
    "mevzuat.gov.tr",
    "resmigazete.gov.tr",
    "sgk.gov.tr/mevzuat",
)


def _clean_extracted_url(raw: str) -> str:
    u = raw.strip().rstrip(".,;:)\"'")
    # Strip glued Turkish suffixes like "https://personel.iuc.edu.tr_adresinde"
    u = re.sub(r"_(?:adres\w*|üzerinden|sayfas\w*)$", "", u, flags=re.IGNORECASE)
    # Repair glued Turkish words before bare 'www.' (e.g. "Belediyemizinwww.gerede.bel.tr")
    m_glued_www = re.search(r"(?<![/:.])(www\.[a-z0-9\-]+(?:\.[a-z0-9\-]+)+(?:/[^\s]*)?)$", u, re.IGNORECASE)
    if m_glued_www and not re.match(r"^https?://", u, re.IGNORECASE):
        u = m_glued_www.group(1)
    if not re.match(r"^https?://", u, re.IGNORECASE):
        u = "https://" + u
    # Fold Turkish diacritics inside host portion (e.g. elazıgozelidaresi.gov.tr -> elazigozelidaresi.gov.tr)
    m_parts = re.match(r"^(https?://)([^/]+)(.*)$", u, re.IGNORECASE)
    if m_parts:
        host = m_parts.group(2).translate(str.maketrans("İIıĞğÜüŞşÖöÇç", "iiigguussoocc"))
        u = f"{m_parts.group(1)}{host}{m_parts.group(3)}"
    return u


def _extract_application_urls_from_pdf(norm_pdf_text: str) -> tuple[str | None, str | None]:
    """Extract (edevlet_url, apply_url) mentioned inside an SBB announcement PDF."""
    if not norm_pdf_text:
        return None, None

    edevlet_url: str | None = None
    m_edevlet = re.search(
        r"(?:https?://)?(?:www\.)?turkiye\.gov\.tr/[^\s\)\],;\"<>]+",
        norm_pdf_text,
        re.IGNORECASE,
    )
    if m_edevlet:
        edevlet_url = _clean_extracted_url(m_edevlet.group(0))

    apply_url: str | None = None
    # Priority 1: Kariyer Kapısı (new & legacy CBİKO domains)
    m_kk = re.search(
        r"(?:https?://)?(?:www\.)?(?:kariyerkapisi\.gov\.tr(?:/isealim[^\s\)\],;\"<>]*)?|isealimkariyerkapisi\.cbiko\.gov\.tr[^\s\)\],;\"<>]*)",
        norm_pdf_text,
        re.IGNORECASE,
    )
    if m_kk:
        apply_url = _clean_extracted_url(m_kk.group(0))

    # Priority 2: ÖSYM Aday İşlemleri (AİS)
    if not apply_url:
        m_ais = re.search(r"(?:https?://)?ais\.osym\.gov\.tr[^\s\)\],;\"<>]*", norm_pdf_text, re.IGNORECASE)
        if m_ais:
            apply_url = _clean_extracted_url(m_ais.group(0))

    # Priority 3: İŞKUR e-Şube / İŞKUR
    if not apply_url:
        m_iskur = re.search(
            r"(?:https?://)?(?:esube\.|www\.)?iskur\.gov\.tr[^\s\)\],;\"<>]*",
            norm_pdf_text,
            re.IGNORECASE,
        )
        if m_iskur:
            apply_url = _clean_extracted_url(m_iskur.group(0))

    # Priority 4: Institution online application URL near BAŞVURU context
    if not apply_url:
        url_pat = re.compile(
            r"(?:https?://)?(?:www\.)?[a-z0-9\-]+(?:\.[a-z0-9\-]+)*\.(?:gov|bel|edu|org)\.tr(?:/[^\s\)\],;\"<>]*)?",
            re.IGNORECASE,
        )
        for m in url_pat.finditer(norm_pdf_text):
            cand = _clean_extracted_url(m.group(0))
            low_cand = cand.lower()
            if any(bad in low_cand for bad in _NON_APPLY_URL_HINTS) or "turkiye.gov.tr" in low_cand:
                continue
            window_start = max(0, m.start() - 220)
            window_end = min(len(norm_pdf_text), m.end() + 220)
            ctx_win = normalize_tr(norm_pdf_text[window_start:window_end])
            if re.search(r"\b(?:başvur\w*|elektronik\s+ortam|online|internet\s+adres\w*)\b", ctx_win):
                apply_url = cand
                break

    return edevlet_url, apply_url


def _infer_edu_level_from_kpss_types(kpss_types: Sequence[str]) -> str | None:
    groups = _distinct_kpss_level_groups(kpss_types)
    if len(groups) == 1:
        return next(iter(groups))
    return None


def _is_explicit_general_degree_text(level: str | None, norm_text: str) -> bool:
    """
    Detect explicit general-degree wording (any high-school / associate / bachelor degree)
    regardless of Turkish word order (e.g. 'herhangi bir lisans' OR
    'lisans düzeyinde eğitim veren kurumların herhangi birinden mezun').
    """
    if not level or not norm_text:
        return False
    if "ilgili " in norm_text or "ekteki" in norm_text:
        return False
    if level == "ortaogretim":
        return (
            "herhangi bir ortaöğretim" in norm_text
            or "ortaöğretim kurumlarının herhangi bir" in norm_text
            or "lise ve dengi" in norm_text
            or "lise veya dengi" in norm_text
            or bool(
                re.search(
                    r"\b(?:ortaöğretim|lise)\s+(?:düzeyinde\s+eğitim\s+veren\s+)?"
                    r"(?:kurum\w*|okul\w*|program\w*|bölüm\w*)\s+herhangi\s+bir\w*\s+mezun",
                    norm_text,
                )
            )
            or (
                "ortaöğretim" in norm_text
                and not re.search(r"bölüm|alan|dal|meslek\s+lise|teknik\s+lise|sağlık\s+meslek", norm_text)
            )
        )
    if level == "onlisans":
        return (
            "herhangi bir önlisans" in norm_text
            or "herhangi bir ön lisans" in norm_text
            or "önlisans programlarının birinden" in norm_text
            or "ön lisans programlarının birinden" in norm_text
            or bool(
                re.search(
                    r"\bön\s*lisans\s+(?:düzeyinde\s+eğitim\s+veren\s+)?"
                    r"(?:yükseköğretim\s+|yükseköğrenim\s+|meslek\s+yüksekokul\w*\s+)?"
                    r"(?:kurum\w*|okul\w*|program\w*|bölüm\w*)\s+herhangi\s+bir\w*\s+mezun",
                    norm_text,
                )
            )
        )
    if level == "lisans":
        return (
            "herhangi bir lisans" in norm_text
            or "fakültelerin herhangi bir" in norm_text
            or "lisans programlarının birinden" in norm_text
            or "en az lisans düzeyinde mezun" in norm_text
            or bool(
                re.search(
                    r"\blisans\s+(?:düzeyinde\s+eğitim\s+veren\s+)?"
                    r"(?:yükseköğretim\s+|yüksek\s+öğretim\s+|yükseköğrenim\s+)?"
                    r"(?:kurum\w*|okul\w*|fakülte\w*|program\w*|bölüm\w*)\s+herhangi\s+bir\w*\s+mezun",
                    norm_text,
                )
            )
            or (
                "lisans mezun" in norm_text
                and not re.search(
                    r"bölüm|program|fakülte|mühendis|hukuk|iktisat|işletme|maliye|hemşire|psikoloji",
                    norm_text,
                )
            )
        )
    return False


class SbbAdapter:
    """Translate SBB HTML listing metadata + extracted PDF text into Job and JobPosition models."""

    def __init__(self, qualification_repo: QualificationRepository | None = None) -> None:
        self.q_repo = qualification_repo or QualificationRepository()
        self.parser = PositionTextParser(qualification_repo=self.q_repo)
        self._exact_prog_cache: dict[str, list[tuple[str, list[str]]]] = {}

    def _get_exact_program_catalog(self, level: str) -> list[tuple[str, list[str]]]:
        """Load and cache sorted (longest-first) exact ÖSYM (normalized_program_name, [codes]) for level."""
        if level in self._exact_prog_cache:
            return self._exact_prog_cache[level]
        catalog: dict[str, set[str]] = {}
        try:
            with self.q_repo._connect() as conn:
                cur = conn.cursor()
                cur.execute(
                    "SELECT code, program_names_derived FROM qualifications WHERE level = ?",
                    (level,),
                )
                for row in cur.fetchall():
                    code = str(row["code"] or "").strip()
                    if not code:
                        continue
                    progs = json.loads(row["program_names_derived"] or "[]")
                    for prog in progs:
                        norm_p = normalize_tr(str(prog))
                        if len(norm_p) >= 4:
                            catalog.setdefault(norm_p, set()).add(code)
        except Exception:
            catalog = {}
        ordered = sorted(
            ((k, sorted(v)) for k, v in catalog.items()),
            key=lambda kv: len(kv[0]),
            reverse=True,
        )
        self._exact_prog_cache[level] = ordered
        return ordered

    def _match_exact_osym_programs_in_cell(self, level: str | None, cell_text: str) -> list[str]:
        """
        Zero-fabrication exact ÖSYM program matcher for concise SBB table cells & prose blocks.
        Uses strict word-boundary exact matching against official ÖSYM CSV program names only,
        excluding KPSS/health/driver clauses and ultra-ambiguous generic words ('personel', 'eğitim', 'yönetim').
        """
        if not level or not cell_text:
            return []
        norm_text = normalize_tr(cell_text)
        # Cut non-education clauses (KPSS exam name, driver license, health, work experience)
        norm_text = re.split(
            r"\b(?:kamu\s+personel\w*\s+seçme|kpss|sürücü\s+belge|ehliyet|"
            r"görevini\s+devamlı|en\s+az\s+\d+\s+yıl\s+tecrübe|mesleki\s+deneyim)\b",
            norm_text,
        )[0]
        # Mask non-program administrative phrases that collide with 1-word ÖSYM program names
        norm_text = re.sub(
            r"\b(?:sözleşmeli\s+personel\w*|destek\s+personel\w*|büro\s+personel\w*|"
            r"eğitim\s+veren|eğitim\s+düzey\w*|yönetim\s+kurul\w*)\b",
            " ",
            norm_text,
        )
        catalog = self._get_exact_program_catalog(level)
        if not catalog:
            return []

        ambiguous_single_words = {"personel", "eğitim", "yönetim"}
        found_codes: list[str] = []
        covered_spans: list[tuple[int, int]] = []
        for norm_prog, codes in catalog:
            if norm_prog not in norm_text:
                continue
            if norm_prog in ambiguous_single_words:
                pat = re.compile(
                    rf"(?<![a-zçğıöşü0-9]){re.escape(norm_prog)}(?=\s+(?:program\w*|bölüm\w*|ön\s*lisans))"
                )
            else:
                pat = re.compile(rf"(?<![a-zçğıöşü0-9]){re.escape(norm_prog)}(?![a-zçğıöşü0-9])")
            for m in pat.finditer(norm_text):
                st, en = m.span()
                if any(cs <= st and en <= ce for cs, ce in covered_spans):
                    continue
                covered_spans.append((st, en))
                for c in codes:
                    if c not in found_codes:
                        found_codes.append(c)
        return found_codes

    def adapt_listing(
        self,
        listing: dict[str, Any],
        pdf_result: PdfExtractionResult | None,
        ref_date: datetime.date | None = None,
        is_archive: bool = False,
        include_academic: bool = False,
    ) -> tuple[Job, list[JobPosition]]:
        """Convert one SBB listing + PDF extraction into (Job, [JobPosition, ...])."""
        today = ref_date or datetime.date.today()
        kod = str(listing.get("kod") or "").strip()
        if not kod:
            kod = hashlib.sha256(
                f"{listing.get('institution')}|{listing.get('title')}|{listing.get('date_range')}".encode("utf-8")
            ).hexdigest()[:16]

        source_job_id = f"sbb:{kod}"
        source_url = _build_sbb_url(kod, str(listing.get("href") or listing.get("url") or ""))
        institution = str(listing.get("institution") or "Kamu Kurumu").strip()
        title = str(listing.get("title") or "Kamu Personeli Alım İlanı").strip()
        date_range = str(listing.get("date_range") or "").strip()

        raw_pdf_text = pdf_result.text if (pdf_result and not pdf_result.is_scanned_or_empty) else ""
        norm_pdf_text = _normalize_pdf_text_for_parser(raw_pdf_text)

        app_start, app_end, date_uncertain = parse_sbb_date_range(
            date_range=date_range,
            pdf_text=norm_pdf_text,
            ref_date=today,
        )

        # Determine active flag strictly: archive or past deadline => False
        if is_archive:
            is_active_flag = False
        elif app_end:
            end_d = _parse_iso_to_date(app_end)
            is_active_flag = (end_d >= today) if end_d else True
        else:
            is_active_flag = True

        # Detect optional Kariyer Kapısı / e-Devlet / ÖSYM / İŞKUR / institution application link inside PDF
        edevlet_url, apply_url = _extract_application_urls_from_pdf(norm_pdf_text)

        positions: list[JobPosition] = []
        is_scanned = pdf_result is None or pdf_result.is_scanned_or_empty
        is_ales_pdf = False

        if is_scanned:
            # Honest fallback: keep job visible, never fabricate codes or conditions
            reason = (
                "SBB ilan PDF'i taranmış/metinsiz olduğu için şartlar otomatik okunamadı; resmî PDF'i inceleyiniz."
                if (pdf_result is not None)
                else "SBB ilan metadata kaydı (PDF indirilmedi); şartlar için resmî ilan sayfasını inceleyiniz."
            )
            gc_payload = {
                "raw_cleaned_text": "",
                "is_external_reference": True,
                "kpss_required": True,
                "uncontrolled_conditions": [reason],
            }
            positions.append(
                JobPosition(
                    source_position_id=f"{source_job_id}:p0",
                    title=title,
                    advertisement_title=title,
                    city=_infer_city_from_institution(institution, ""),
                    quota=_extract_quota_from_title(title),
                    education_level=None,
                    education_condition_tree=None,
                    kpss_type=None,
                    kpss_min_score=None,
                    kpss_year=None,
                    general_conditions=json.dumps(gc_payload, ensure_ascii=False),
                    field_statuses={
                        "education_code": FieldStatus.IN_SOURCE_UNPARSED.value,
                        "education_level": FieldStatus.UNCERTAIN.value,
                        "kpss": FieldStatus.UNCERTAIN.value,
                    },
                    qualification_codes=[],
                    is_education_unresolved=True,
                    kpss_required=True,
                    uncontrolled_conditions=[reason],
                    is_external_reference=True,
                )
            )
        else:
            inferred_city = _infer_city_from_institution(institution, norm_pdf_text)
            inferred_quota = _extract_quota_from_title(title)
            table_cities = _extract_cities_from_breakdown_tables(pdf_result.tables if pdf_result else [])
            if table_cities:
                inferred_city = ", ".join(table_cities[:15])

            doc_parsed = self.parser.parse(
                raw_position={
                    "unvan": title,
                    "ilanBaslik": title,
                    "ilanMetni": norm_pdf_text,
                    "ilAdi": inferred_city or "",
                    "kontenjan": inferred_quota,
                },
                position_index=0,
                source_job_id=source_job_id,
            )

            # Check whether PDF contains valid multi-position / structured tables (Clusters A, B, C)
            pos_tables: list[tuple[ExtractedPdfTable, dict[str, list[int]]]] = []
            for tbl in (pdf_result.tables if pdf_result else []):
                ok, roles = _is_valid_position_table(tbl)
                if ok:
                    pos_tables.append((tbl, roles))

            # If multiple candidate tables exist and one is a richer KPSS/detail table while another is a 2-col summary,
            # keep only the richer table(s) to avoid duplicating the same positions (e.g. Zafer Kalkınma Ajansı).
            if len(pos_tables) > 1:
                rich = [(t, r) for t, r in pos_tables if ("kpss_type" in r or "kpss_score" in r or len(r) >= 4)]
                if rich:
                    pos_tables = rich

            # Academic ALES-only PDFs slipped past title filter (e.g. Bursa Teknik "3 ALACAK"):
            # mark inactive unless include_academic=True so non-academic users never receive ALES faculty ads.
            is_ales_pdf = bool(
                re.search(r"\bALES\b", norm_pdf_text)
                and not re.search(r"\bKPSS", norm_pdf_text, re.IGNORECASE)
                and re.search(r"\b(?:araştırma\s+görevlisi|öğretim\s+görevlisi|öğretim\s+üyesi)\b", norm_pdf_text, re.IGNORECASE)
            )
            if is_ales_pdf and not include_academic:
                is_active_flag = False

            if pos_tables and not is_ales_pdf:
                positions = self._adapt_positions_from_tables(
                    pos_tables=pos_tables,
                    job_title=title,
                    institution=institution,
                    source_job_id=source_job_id,
                    norm_pdf_text=norm_pdf_text,
                    doc_parsed=doc_parsed,
                    default_city=inferred_city,
                )

            if not positions and not is_ales_pdf:
                positions = self._adapt_positions_from_prose_sections(
                    job_title=title,
                    institution=institution,
                    source_job_id=source_job_id,
                    norm_pdf_text=norm_pdf_text,
                    doc_parsed=doc_parsed,
                    default_city=inferred_city,
                )

            if not positions:
                positions = [
                    self._adapt_single_text_position(
                        title=title,
                        source_job_id=source_job_id,
                        norm_pdf_text=norm_pdf_text,
                        parsed=doc_parsed,
                        inferred_city=inferred_city,
                        inferred_quota=inferred_quota,
                        is_ales_pdf=is_ales_pdf,
                    )
                ]

        raw_meta = {
            "source": SBB_SOURCE_NAME,
            "is_active": is_active_flag,
            "is_archive": is_archive,
            "is_academic": bool(listing.get("is_academic")) or is_ales_pdf,
            "archive_year": listing.get("archive_year"),
            "archive_category": listing.get("archive_category"),
            "sbb_kod": kod,
            "category": listing.get("category") or "",
            "date_range": date_range,
            "date_uncertain": date_uncertain,
            "page_count": pdf_result.page_count if pdf_result else 0,
            "char_count": pdf_result.char_count if pdf_result else 0,
            "metadata_only": pdf_result is None,
            "is_scanned_or_empty": bool(pdf_result.is_scanned_or_empty) if pdf_result is not None else False,
            "ocr_used": bool(getattr(pdf_result, "ocr_used", False)) if pdf_result is not None else False,
        }
        raw_json_str = json.dumps(raw_meta, ensure_ascii=False)

        ilan_turu = "SBB Arşiv İlanı" if is_archive else "SBB Kamu İlanı"
        job = Job(
            source_job_id=source_job_id,
            title=title,
            institution=institution,
            application_start=app_start,
            application_end=app_end,
            link=source_url,
            source_hash=compute_text_hash(f"{title}|{institution}|{app_end}|{norm_pdf_text[:2000]}"),
            raw_data=raw_json_str,
            positions=positions,
            ilan_no=None,
            ilan_turu=ilan_turu,
            birim_adi=None,
            edevlet_url=edevlet_url,
            apply_url=apply_url,
        )
        return job, positions

    def _adapt_single_text_position(
        self,
        title: str,
        source_job_id: str,
        norm_pdf_text: str,
        parsed: Any,
        inferred_city: str | None,
        inferred_quota: int | None,
        is_ales_pdf: bool = False,
    ) -> JobPosition:
        """Build a single honest JobPosition from full PDF text when no valid multi-row table exists."""
        kpss_level_groups = _distinct_kpss_level_groups(parsed.kpss_types)
        eff_quota = parsed.quota or inferred_quota or 0
        is_multi_level_4b = bool(
            _MULTI_ROLE_HINTS_RE.search(title)
            and eff_quota >= 5
            and (
                len(parsed.accepted_education_levels) >= 2
                or len(kpss_level_groups) >= 2
                or re.search(r"alan\s+uzmanı|proje\s+bazlı", title, re.IGNORECASE)
            )
        )
        has_branch_specific_kpss = bool(
            re.search(
                r"grup(?:lara)?\s+göre|alanlar[ıi]na\s+göre\s+puan\s+tür|bölümlere\s+göre\s+puan\s+tür|"
                r"1\.\s*grup.{0,250}2\.\s*grup",
                normalize_tr(norm_pdf_text[:12000]),
                re.DOTALL,
            )
        )
        # Single-level A-Grubu ads accepting multiple P-types for ONE uniform degree list (e.g. GİB 40 DGUY)
        # must preserve parsed.qualification_codes and education_condition_tree instead of wiping them.
        is_multi_branch_table = bool(
            eff_quota >= 5
            and len(parsed.kpss_types) >= 3
            and (
                len(kpss_level_groups) >= 2
                or has_branch_specific_kpss
                or not parsed.qualification_codes
            )
        )
        is_unparsed_table = bool(parsed.education_level is None and not parsed.qualification_codes)
        is_multi_role_table = is_multi_level_4b or is_multi_branch_table or is_ales_pdf

        is_ext_ref = (
            is_multi_role_table
            or is_unparsed_table
            or (parsed.field_statuses.get("education_code") == FieldStatus.IN_SOURCE_UNPARSED.value)
        )

        uncontrolled = list(parsed.uncontrolled_conditions)
        if is_ales_pdf:
            note = "Akademik (ALES) kadro ilanı: KPSS kapsamı dışındadır, resmî PDF'i inceleyiniz."
            if note not in uncontrolled:
                uncontrolled.insert(0, note)
        elif is_multi_role_table or is_unparsed_table:
            note = "Çok kadrolu / tablo formatlı SBB PDF ilanı: pozisyon bazlı özel nitelikler için resmî PDF'i inceleyiniz."
            if note not in uncontrolled:
                uncontrolled.insert(0, note)

        qual_codes = [] if is_multi_role_table else list(parsed.qualification_codes)
        edu_tree = None if is_multi_role_table else parsed.education_condition_tree
        eff_edu_level = None if (is_multi_level_4b or is_ales_pdf) else parsed.education_level
        field_statuses = dict(parsed.field_statuses)
        if is_multi_role_table or is_unparsed_table:
            field_statuses["education_code"] = FieldStatus.IN_SOURCE_UNPARSED.value
        if is_multi_level_4b or is_ales_pdf:
            field_statuses["education_level"] = FieldStatus.UNCERTAIN.value

        has_any_kpss_mention = bool(re.search(r"\bkpss\b", norm_pdf_text, re.IGNORECASE))
        eff_kpss_required = parsed.kpss_required and has_any_kpss_mention and not is_ales_pdf

        gc_payload = {
            "raw_cleaned_text": norm_pdf_text[:6000],
            "is_external_reference": is_ext_ref,
            "kpss_required": eff_kpss_required,
            "kpss_years": parsed.kpss_years,
            "kpss_types": parsed.kpss_types,
            "accepted_education_levels": parsed.accepted_education_levels,
            "no_higher_education": parsed.no_higher_education,
            "kpss_is_ranking_only": parsed.kpss_is_ranking_only,
            "has_c_clause": parsed.has_c_clause,
            "has_c_clause_2x_limit": parsed.has_c_clause_2x_limit,
            "age_limit": parsed.age_limit,
            "uncontrolled_conditions": uncontrolled,
        }

        return JobPosition(
            source_position_id=f"{source_job_id}:p0",
            title=title,
            advertisement_title=title,
            city=parsed.city or inferred_city,
            quota=eff_quota or None,
            education_level=eff_edu_level,
            education_condition_tree=edu_tree,
            kpss_type=parsed.kpss_type,
            kpss_min_score=parsed.kpss_min_score,
            kpss_year=parsed.kpss_year,
            general_conditions=json.dumps(gc_payload, ensure_ascii=False),
            field_statuses=field_statuses,
            source_evidences=parsed.source_evidences,
            qualification_codes=qual_codes,
            prohibit_higher_education=parsed.no_higher_education,
            is_education_unresolved=(
                field_statuses.get("education_code") == FieldStatus.IN_SOURCE_UNPARSED.value
            ),
            kpss_required=eff_kpss_required,
            uncontrolled_conditions=uncontrolled,
            is_external_reference=is_ext_ref,
        )

    def _adapt_positions_from_tables(
        self,
        pos_tables: list[tuple[ExtractedPdfTable, dict[str, list[int]]]],
        job_title: str,
        institution: str,
        source_job_id: str,
        norm_pdf_text: str,
        doc_parsed: Any,
        default_city: str | None,
    ) -> list[JobPosition]:
        """
        Split structured multi-row PDF tables (Clusters A, B, C) into individual JobPosition records,
        inheriting document-level general conditions (KPSS years, age limit, general KPSS score)
        while strictly forbidding qualification code fabrication.
        """
        base_role = _strip_leading_quota_from_title(job_title)
        doc_has_kpss = bool(re.search(r"\bkpss", norm_pdf_text, re.IGNORECASE))
        doc_kpss_years = list(doc_parsed.kpss_years or [])
        doc_age_limit = doc_parsed.age_limit
        doc_kpss_min_score = doc_parsed.kpss_min_score

        # Also catch explicit document-level KPSS years like "2026 yılı KPSS" / "2025 veya 2026 KPSS"
        if not doc_kpss_years and doc_has_kpss:
            for m in re.finditer(r"\b(202[0-9])\s*(?:veya|ve|/|-|,)?\s*(202[0-9])?\s*(?:yılı\s+)?KPSS\b", norm_pdf_text, re.IGNORECASE):
                for g in (m.group(1), m.group(2)):
                    if g and int(g) not in doc_kpss_years:
                        doc_kpss_years.append(int(g))
            doc_kpss_years.sort()

        # General document-level uncontrolled conditions (e.g. health/security)
        doc_uncontrolled = [
            u for u in (doc_parsed.uncontrolled_conditions or [])
            if "çok kadrolu" not in u.lower()
        ]

        out_positions: list[JobPosition] = []
        pos_idx = 0

        for tbl, roles in pos_tables:
            def cell_join(row: list[str], role: str) -> str:
                parts = [row[c].strip() for c in roles.get(role, []) if c < len(row) and row[c].strip()]
                return " ".join(parts).strip()

            for row in tbl.rows:
                row_code = cell_join(row, "code")
                row_title_raw = cell_join(row, "title")
                row_edu_col = cell_join(row, "edu_level")
                row_nitelik = cell_join(row, "nitelik")
                row_quota_str = cell_join(row, "quota")
                row_kpss_type_str = cell_join(row, "kpss_type")
                row_kpss_score_str = cell_join(row, "kpss_score")
                row_gender = cell_join(row, "gender")
                row_city_raw = cell_join(row, "city")
                row_yds = cell_join(row, "yds")

                # Skip empty/decorative/header-echo rows
                if not row_title_raw and not row_nitelik:
                    continue
                row_norm_all = normalize_tr(f"{row_title_raw} {row_nitelik}")
                if len(row_norm_all) < 3:
                    continue
                if re.match(r"^(?:toplam|genel\s+toplam|not\s*:|\*)", row_norm_all):
                    continue
                if any(k in row_norm_all for k in ("hesaplama yöntem", "puan ağırlık", "değerlendirme bileşen")):
                    continue

                # Clean leading bullets/numbers from nitelik text so PositionTextParser doesn't absorb prefixes
                clean_nitelik = re.sub(r"^[\s•·▪►\-\*]+", "", row_nitelik).strip()
                clean_nitelik = re.sub(r"^\d+\s*[-.)]\s*", "", clean_nitelik).strip()

                # Skip PDF page-break continuation rows that lack title/code/quota and start mid-sentence
                # (e.g. "denetim, (vi) Kamu ihale mevzuatı..." overflowing from previous page's table cell)
                if (
                    not row_title_raw
                    and not row_code
                    and not row_quota_str
                    and clean_nitelik
                    and (
                        clean_nitelik[0].islower()
                        or bool(re.match(r"^(?:\([ivx]+\)|[a-zçğıöşü]\))\s", clean_nitelik))
                    )
                ):
                    continue

                # Build descriptive position title
                if row_title_raw:
                    pos_title = row_title_raw
                    if row_code and len(row_code) <= 12 and not row_code.isdigit() and row_code not in pos_title:
                        pos_title = f"{row_title_raw} ({row_code})"
                else:
                    # Cluster B branch table (e.g. Tarım ve Orman / Sağlık Bak. / Kalkınma Ajansı)
                    short_branch = re.split(r"[.;\n]", clean_nitelik)[0].strip()
                    short_branch = short_branch[:55].rstrip(", -")
                    pos_title = f"{base_role} ({short_branch})" if short_branch else base_role

                # Parse explicit row KPSS types, years, and min score
                row_kpss_types = _extract_kpss_types_from_text(f"{row_kpss_type_str} {clean_nitelik}")
                row_kpss_score = _extract_score_from_cell(row_kpss_score_str)
                row_kpss_years: list[int] = []
                for ym in _YEAR_VAL_RE.finditer(f"{row_kpss_type_str} {clean_nitelik}"):
                    yv = int(ym.group(1))
                    if yv not in row_kpss_years:
                        row_kpss_years.append(yv)

                row_gender_norm = normalize_tr(row_gender)
                explicit_gender_tag = ""
                if row_gender_norm in ("kadın", "bayan"):
                    explicit_gender_tag = "Kadın"
                elif row_gender_norm in ("erkek", "bay"):
                    explicit_gender_tag = "Erkek"
                if explicit_gender_tag and explicit_gender_tag.lower() not in pos_title.lower():
                    pos_title = f"{pos_title} ({explicit_gender_tag})"

                # Build clean row-scoped text for PositionTextParser
                text_parts: list[str] = [pos_title]
                if row_edu_col:
                    text_parts.append(row_edu_col)
                if clean_nitelik:
                    text_parts.append(clean_nitelik)
                if row_kpss_type_str:
                    text_parts.append(f"KPSS Puan Türü: {row_kpss_type_str}")
                if row_kpss_score is not None:
                    text_parts.append(f"KPSS Taban Puanı: En az {row_kpss_score:g} puan")
                if explicit_gender_tag:
                    text_parts.append(f"Cinsiyet: {explicit_gender_tag}")
                if row_yds and re.search(r"\d{2}|[A-E]\s*düzey", row_yds, re.IGNORECASE):
                    text_parts.append(f"YDS en az {row_yds}")
                if doc_age_limit and not re.search(r"\byaş\b", clean_nitelik, re.IGNORECASE):
                    age_s = str(doc_age_limit).strip()
                    text_parts.append(f"{age_s} şartı." if "yaş" in age_s.lower() else f"{age_s} yaşını doldurmamış olmak.")

                row_text = "\n".join(text_parts)
                row_city = default_city
                if row_city_raw:
                    inferred_row_city = _infer_city_from_institution(row_city_raw, "")
                    row_city = inferred_row_city or row_city_raw[:60]

                row_quota = _extract_quota_int(row_quota_str)

                parsed = self.parser.parse(
                    raw_position={
                        "unvan": pos_title,
                        "ilanBaslik": job_title,
                        "ilanMetni": row_text,
                        "ilAdi": row_city or "",
                        "kontenjan": row_quota,
                    },
                    position_index=pos_idx,
                    source_job_id=source_job_id,
                )

                # Merge row-level explicit KPSS fields with parsed & inherited doc-level conditions
                eff_kpss_types = row_kpss_types or list(parsed.kpss_types or [])
                row_mentions_kpss = bool(
                    eff_kpss_types
                    or re.search(r"\bkpss\b", f"{row_kpss_type_str} {row_nitelik}", re.IGNORECASE)
                )
                eff_kpss_required = bool(
                    row_mentions_kpss or (parsed.kpss_required and doc_has_kpss)
                )
                # Explicit "KPSS şartı aranmamaktadır" / "İşkur" non-KPSS check
                if re.search(r"kpss\s+(?:şartı\s+)?aranma|kpss\s+puan\s+şartı\s+bulunmamaktadır", row_nitelik, re.IGNORECASE):
                    eff_kpss_required = False

                eff_kpss_years = row_kpss_years or list(parsed.kpss_years or [])
                if not eff_kpss_years and eff_kpss_required and doc_kpss_years:
                    eff_kpss_years = list(doc_kpss_years)
                eff_kpss_year = max(eff_kpss_years) if eff_kpss_years else parsed.kpss_year

                eff_kpss_min_score = row_kpss_score if row_kpss_score is not None else parsed.kpss_min_score
                if eff_kpss_min_score is None and eff_kpss_required and doc_kpss_min_score is not None:
                    # Only inherit document-level KPSS threshold if document doesn't state conflicting thresholds
                    eff_kpss_min_score = doc_kpss_min_score

                # Infer education level cleanly from row KPSS type when text omitted it
                eff_edu_level = parsed.education_level
                if eff_edu_level is None and eff_kpss_types:
                    eff_edu_level = _infer_edu_level_from_kpss_types(eff_kpss_types)

                # Handle general-degree wording cleanly if PositionTextParser missed short table phrasing
                qual_codes = list(parsed.qualification_codes or [])
                field_statuses = dict(parsed.field_statuses)
                edu_tree = parsed.education_condition_tree
                norm_row_edu = normalize_tr(f"{row_edu_col} {row_nitelik}")

                # Zero-fabrication exact ÖSYM program lookup for concise SBB table cells
                if eff_edu_level and row_nitelik:
                    exact_cell_codes = self._match_exact_osym_programs_in_cell(eff_edu_level, f"{row_edu_col} {row_nitelik}")
                    for ec in exact_cell_codes:
                        if ec not in qual_codes:
                            qual_codes.append(ec)

                if not qual_codes and eff_edu_level and _is_explicit_general_degree_text(eff_edu_level, norm_row_edu):
                    if eff_edu_level == "ortaogretim":
                        qual_codes = ["2001"]
                        field_statuses["education_code"] = FieldStatus.VERIFIED.value
                    elif eff_edu_level == "onlisans":
                        qual_codes = ["3001"]
                        field_statuses["education_code"] = FieldStatus.VERIFIED.value
                    elif eff_edu_level == "lisans":
                        qual_codes = ["4001"]
                        field_statuses["education_code"] = FieldStatus.VERIFIED.value

                # Strict zero-fabrication guard for broad umbrella faculties, empty codes, or special statutory quotas
                is_special_quota = bool(
                    re.search(r"\b(?:engelli|eski\s+hükümlü|terörle\s+mücadele|tmy)\b", normalize_tr(f"{job_title} {pos_title} {clean_nitelik}"))
                )
                has_broad_faculty = bool(_BROAD_FACULTY_RE.search(f"{row_edu_col} {clean_nitelik}"))
                if not qual_codes or has_broad_faculty:
                    field_statuses["education_code"] = FieldStatus.IN_SOURCE_UNPARSED.value
                elif is_special_quota:
                    # Special statutory quota (Engelli/Eski Hükümlü): never emit false ESLESIYOR for general users
                    qual_codes = []
                    field_statuses["education_code"] = FieldStatus.IN_SOURCE_UNPARSED.value
                    edu_tree = None
                else:
                    field_statuses["education_code"] = FieldStatus.VERIFIED.value
                    # Clear stale UNRESOLVED condition tree when exact ÖSYM codes were verified from official CSV
                    if edu_tree and "UNRESOLVED" in json.dumps(edu_tree, ensure_ascii=False):
                        edu_tree = None

                is_unresolved = field_statuses.get("education_code") in (
                    FieldStatus.IN_SOURCE_UNPARSED.value,
                    FieldStatus.UNCERTAIN.value,
                )
                is_ext_ref = is_unresolved or (eff_edu_level is None)

                # Merge uncontrolled conditions (row-specific + general doc conditions like health/security)
                uncontrolled = list(parsed.uncontrolled_conditions or [])
                if is_special_quota:
                    sq_note = "Özel kota şartı (Engelli / Eski Hükümlü / TMY): resmî ilanı kontrol ediniz."
                    if sq_note not in uncontrolled:
                        uncontrolled.insert(0, sq_note)
                for du in doc_uncontrolled:
                    if du not in uncontrolled and len(uncontrolled) < 8:
                        uncontrolled.append(du)

                eff_kpss_type = eff_kpss_types[0] if eff_kpss_types else parsed.kpss_type
                eff_age_limit = parsed.age_limit if parsed.age_limit is not None else doc_age_limit
                eff_accepted_levels = list(parsed.accepted_education_levels or [])
                if eff_edu_level and eff_edu_level not in eff_accepted_levels:
                    eff_accepted_levels.append(eff_edu_level)

                gc_payload = {
                    "raw_cleaned_text": row_text[:3000],
                    "is_external_reference": is_ext_ref,
                    "kpss_required": eff_kpss_required,
                    "kpss_years": eff_kpss_years,
                    "kpss_types": eff_kpss_types,
                    "accepted_education_levels": eff_accepted_levels,
                    "no_higher_education": parsed.no_higher_education,
                    "kpss_is_ranking_only": parsed.kpss_is_ranking_only,
                    "has_c_clause": parsed.has_c_clause,
                    "has_c_clause_2x_limit": parsed.has_c_clause_2x_limit,
                    "age_limit": eff_age_limit,
                    "uncontrolled_conditions": uncontrolled,
                }

                out_positions.append(
                    JobPosition(
                        source_position_id=f"{source_job_id}:p{pos_idx}",
                        title=pos_title,
                        advertisement_title=pos_title,
                        city=parsed.city or row_city,
                        quota=row_quota,
                        education_level=eff_edu_level,
                        education_condition_tree=edu_tree,
                        kpss_type=eff_kpss_type,
                        kpss_min_score=eff_kpss_min_score,
                        kpss_year=eff_kpss_year,
                        general_conditions=json.dumps(gc_payload, ensure_ascii=False),
                        field_statuses=field_statuses,
                        source_evidences=parsed.source_evidences,
                        qualification_codes=qual_codes,
                        prohibit_higher_education=parsed.no_higher_education,
                        is_education_unresolved=is_unresolved,
                        kpss_required=eff_kpss_required,
                        uncontrolled_conditions=uncontrolled,
                        is_external_reference=is_ext_ref,
                    )
                )
                pos_idx += 1

        # If every extracted row from table(s) lacked education/KPSS/qualification substance (e.g. a bare title-only schedule),
        # discard the empty skeleton rows and fall back cleanly to full-text single-position parsing.
        if out_positions and all(
            (p.education_level is None and not p.qualification_codes and not p.kpss_type)
            for p in out_positions
        ):
            return []

        return out_positions

    def _adapt_positions_from_prose_sections(
        self,
        job_title: str,
        institution: str,
        source_job_id: str,
        norm_pdf_text: str,
        doc_parsed: Any,
        default_city: str | None,
    ) -> list[JobPosition]:
        """
        Split large prose-section multi-role Ministry 4/B PDFs (e.g. İçişleri 1170 Sözleşmeli)
        that define roles under an explicit 'ÖZEL ŞARTLAR' heading with numbered role blocks
        (1-AVUKAT:, 5-MÜHENDİS: -> Mühendis (Bilgisayar):, 10-BÜRO PERSONELİ: -> Ön Lisans (Diğer) Mezunları İçin:).
        """
        if not norm_pdf_text or len(norm_pdf_text) < 1500:
            return []

        # Locate 'ÖZEL ŞARTLAR' / 'ARANAN NİTELİKLER' section up to 'BAŞVURU ...' / 'SINAVIN ŞEKLİ'
        m_start = re.search(
            r"(?:^|\n)\s*(?:[A-ZÇĞİÖŞÜ][.)]|[IVX]+\.|\d+[.)])?\s*(?:ÖZEL\s+ŞARTLAR|ARANAN\s+NİTELİKLER)\b[^\n]*\n",
            norm_pdf_text,
            re.IGNORECASE,
        )
        if not m_start:
            return []
        tail = norm_pdf_text[m_start.end() :]
        m_end = re.search(
            r"(?:^|\n)\s*(?:[A-ZÇĞİÖŞÜ][.)]|[IVX]+\.|\d+[.)])?\s*(?:BAŞVURU\s+VE\s+BAŞVURU\s+ŞEKLİ|BAŞVURU\s+ŞEKLİ|BAŞVURU\s+YERİ|BAŞVURU\s+TARİH|SINAVIN\s+ŞEKLİ)\b",
            tail,
            re.IGNORECASE,
        )
        special_block = tail[: m_end.start()] if m_end else tail[:28000]
        if len(special_block) < 500:
            return []

        # Style A: numbered role headings ("1-ARŞİV UZMANI:", "10-BÜRO PERSONELİ:", "1. Büro Personeli:")
        numbered_re = re.compile(
            r"(?m)^\s*(\d{1,2})\s*[-.)]\s*([A-ZÇĞİÖŞÜ][A-ZÇĞİÖŞÜ\s/()\-]{2,70}?)\s*:?\s*$"
        )
        numbered_mixed_re = re.compile(
            r"(?m)^\s*(\d{1,2})\s*[-.)]\s*([A-ZÇĞİÖŞÜ][A-Za-zÇĞİÖŞÜçğıöşü\s/()\-]{2,65}?)\s*:\s*$"
        )
        # Style B: explicit unnumbered role headings ("Destek Personeli (Temizlik) Pozisyonu İçin:", "Avukat Kadrosu İçin:")
        named_role_re = re.compile(
            r"(?m)^\s*([A-ZÇĞİÖŞÜ][A-Za-zÇĞİÖŞÜçğıöşü\s/()\-]{1,70}?)\s+(?:Pozisyonu|Pozisyonları|Kadrosu|Kadroları|Unvanı|Ünvanı)\s+İçin\s*:\s*$",
            re.IGNORECASE,
        )

        def _is_valid_major_heading(raw_h: str) -> bool:
            h = raw_h.strip()
            if not any(ch.isalpha() for ch in h):
                return False
            nh = normalize_tr(h)
            if re.match(r"^(?:genel|ortak|başvuru|sınav|diğer\s+husus|istenilen\s+belge)", nh):
                return False
            if re.search(r"\b(?:olmak|gerekmektedir|şarttır|bulunmamak|alınacaktır)\b", nh):
                return False
            return True

        major_entries: list[tuple[int, int, str]] = []
        named_matches = [
            (m.start(), m.end(), m.group(1))
            for m in named_role_re.finditer(special_block)
            if _is_valid_major_heading(m.group(1))
        ]
        numbered_matches = [
            (m.start(), m.end(), m.group(2))
            for m in numbered_re.finditer(special_block)
            if _is_valid_major_heading(m.group(2))
        ]
        if len(numbered_matches) < 3:
            numbered_mixed_matches = [
                (m.start(), m.end(), m.group(2))
                for m in numbered_mixed_re.finditer(special_block)
                if _is_valid_major_heading(m.group(2))
            ]
            if len(numbered_mixed_matches) > len(numbered_matches):
                numbered_matches = numbered_mixed_matches

        if len(named_matches) >= 3 and len(named_matches) >= len(numbered_matches):
            major_entries = named_matches
        elif len(numbered_matches) >= 3:
            major_entries = numbered_matches
        else:
            return []

        # Detect Merkez (Ankara) vs Taşra organizational scope headers inside special_block
        scope_markers: list[tuple[int, str, str]] = []
        for sm in re.finditer(
            r"(?m)^\s*[^\n]{0,40}\b(MERKEZ(?:\s*\(ANKARA\))?|TAŞRA)\s+TEŞKİLAT[^\n]{0,60}:\s*$",
            special_block,
            re.IGNORECASE,
        ):
            tag = "Merkez" if "merkez" in normalize_tr(sm.group(1)) else "Taşra"
            city_val = "ANKARA" if tag == "Merkez" else "Türkiye Geneli (Merkez ve Taşra)"
            scope_markers.append((sm.start(), tag, city_val))

        # Extract document-level general KPSS conditions from text before ÖZEL ŞARTLAR
        preamble = norm_pdf_text[: m_start.start()]
        doc_has_kpss = bool(re.search(r"\bkpss", norm_pdf_text, re.IGNORECASE))
        doc_kpss_years = list(doc_parsed.kpss_years or [])
        if not doc_kpss_years and doc_has_kpss:
            for ym in re.finditer(r"\b(202[0-9])\s*(?:yılında\s+yapılan|yılı)?\s*(?:Kamu\s+Personel\s+Seçme\s+Sınavı|KPSS)\b", preamble, re.IGNORECASE):
                yv = int(ym.group(1))
                if yv not in doc_kpss_years:
                    doc_kpss_years.append(yv)
            doc_kpss_years.sort()

        doc_kpss_min_score = doc_parsed.kpss_min_score
        if doc_kpss_min_score is None and doc_has_kpss:
            m_sc = re.search(r"\b(?:en\s+az|asgari)\s+(\d{2}(?:[.,]\d+)?)\s*(?:ve\s+üzeri|puan)\b", preamble, re.IGNORECASE)
            if m_sc:
                val = float(m_sc.group(1).replace(",", "."))
                if 50.0 <= val <= 100.0:
                    doc_kpss_min_score = val

        doc_age_limit = doc_parsed.age_limit
        is_nationwide = bool(
            re.search(
                r"\b(?:merkez\s+ve\s+taşra\s+teşkilat\w*|81\s+il\w*|valilik\s+birimlerinin)\b",
                normalize_tr(norm_pdf_text[:6000]),
            )
        )
        eff_default_city = "Türkiye Geneli (Merkez ve Taşra)" if is_nationwide else default_city

        def _tr_title(s: str) -> str:
            low = normalize_tr(s)
            words = low.split()
            out_w = []
            for w in words:
                if not w:
                    continue
                if w in ("ve", "veya", "ile"):
                    out_w.append(w)
                    continue
                first = "İ" if w[0] == "i" else ("I" if w[0] == "ı" else w[0].upper())
                out_w.append(first + w[1:])
            return " ".join(out_w)

        # Subheading matcher inside a major block:
        #   - "Lisans Mezunları İçin:", "Ön Lisans (Diğer) Mezunları İçin:", "Ortaöğretim ... Mezunları İçin:"
        #   - "Mühendis (Bilgisayar):", "Tekniker (Elektrik-Elektronik):", "Destek Personeli (Şoför):"
        level_sub_re = re.compile(
            r"(?m)^\s*((?:Lisans|Ön\s*Lisans|Ortaöğretim)(?:\s*\([^)\n]{1,60}\))?\s+Mezunları\s+İçin)\s*:\s*$",
            re.IGNORECASE,
        )
        branch_sub_re = re.compile(
            r"(?m)^\s*([A-ZÇĞİÖŞÜ][A-Za-zÇĞİÖŞÜçğıöşü\s\-]{2,40}\s*\([^)\n]{2,55}\))\s*:\s*$"
        )

        def _scope_for_offset(offset: int) -> tuple[str | None, str | None]:
            tag: str | None = None
            city_val: str | None = None
            for pos_off, s_tag, s_city in scope_markers:
                if pos_off <= offset:
                    tag = s_tag
                    city_val = s_city
                else:
                    break
            return tag, city_val

        # leaf_blocks: (leaf_title, leaf_text, hint_lvl, scope_tag, scope_city)
        leaf_blocks: list[tuple[str, str, str | None, str | None, str | None]] = []
        for idx, (m_start_off, m_end_off, m_raw_role) in enumerate(major_entries):
            raw_role = re.sub(r"\s+", " ", m_raw_role).strip(" :")
            role_title = _tr_title(raw_role) if raw_role.isupper() else raw_role
            blk_start = m_end_off
            blk_end = major_entries[idx + 1][0] if idx + 1 < len(major_entries) else len(special_block)
            # Trim trailing organizational scope banner from the end of this block if next block starts a new scope
            blk_raw = special_block[blk_start:blk_end]
            for pos_off, _, _ in scope_markers:
                if blk_start < pos_off < blk_end:
                    blk_raw = special_block[blk_start:pos_off]
                    break
            blk_text = blk_raw.strip()
            if len(blk_text) < 25:
                continue
            s_tag, s_city = _scope_for_offset(m_start_off)

            lvl_subs = list(level_sub_re.finditer(blk_text))
            if lvl_subs:
                shared_intro = blk_text[: lvl_subs[0].start()].strip()
                for si, sm in enumerate(lvl_subs):
                    sub_hdr = re.sub(r"\s+", " ", sm.group(1)).strip()
                    sub_start = sm.end()
                    sub_end = lvl_subs[si + 1].start() if si + 1 < len(lvl_subs) else len(blk_text)
                    sub_body = blk_text[sub_start:sub_end].strip()
                    short_lvl = re.sub(r"\s+Mezunları\s+İçin$", "", sub_hdr, flags=re.IGNORECASE).strip()
                    leaf_title = f"{role_title} - {short_lvl}"
                    hint_lvl = (
                        "onlisans"
                        if re.search(r"ön\s*lisans", sub_hdr, re.IGNORECASE)
                        else ("ortaogretim" if re.search(r"ortaöğretim|lise", sub_hdr, re.IGNORECASE) else "lisans")
                    )
                    leaf_blocks.append((leaf_title, f"{sub_hdr}:\n{sub_body}\n{shared_intro[:500]}", hint_lvl, s_tag, s_city))
                continue

            br_subs = [
                bm
                for bm in branch_sub_re.finditer(blk_text)
                if normalize_tr(bm.group(1)).startswith(normalize_tr(role_title.split()[0]))
            ]
            if br_subs:
                shared_intro = blk_text[: br_subs[0].start()].strip()
                for si, bm in enumerate(br_subs):
                    sub_hdr = re.sub(r"\s+", " ", bm.group(1)).strip()
                    sub_start = bm.end()
                    sub_end = br_subs[si + 1].start() if si + 1 < len(br_subs) else len(blk_text)
                    sub_body = blk_text[sub_start:sub_end].strip()
                    leaf_blocks.append((sub_hdr, f"{sub_hdr}:\n{sub_body}\n{shared_intro[:500]}", None, s_tag, s_city))
                continue

            leaf_blocks.append((role_title, blk_text, None, s_tag, s_city))

        if len(leaf_blocks) < 3:
            return []

        # Disambiguate duplicate role titles appearing in both Merkez and Taşra scopes
        title_counts: dict[str, int] = {}
        for lt, _, _, _, _ in leaf_blocks:
            k = normalize_tr(lt)
            title_counts[k] = title_counts.get(k, 0) + 1

        out_positions: list[JobPosition] = []
        for pos_idx, (raw_leaf_title, leaf_text, hint_lvl, s_tag, s_city) in enumerate(leaf_blocks):
            leaf_title = raw_leaf_title
            if s_tag and title_counts.get(normalize_tr(raw_leaf_title), 0) > 1 and s_tag.lower() not in raw_leaf_title.lower():
                leaf_title = f"{raw_leaf_title} ({s_tag})"
            leaf_city = s_city or eff_default_city
            clean_leaf = _normalize_pdf_text_for_parser(leaf_text)
            parsed = self.parser.parse(
                raw_position={
                    "unvan": leaf_title,
                    "ilanBaslik": leaf_title,
                    "ilanMetni": clean_leaf,
                    "ilAdi": leaf_city or "",
                    "kontenjan": None,
                },
                position_index=pos_idx,
                source_job_id=source_job_id,
            )

            eff_edu_level = hint_lvl or parsed.education_level
            if eff_edu_level is None:
                nl = normalize_tr(clean_leaf)
                if re.search(r"\b(?:ön\s*lisans|iki\s+yıllık\s+yüksekokul)\b", nl):
                    eff_edu_level = "onlisans"
                elif re.search(r"\b(?:ortaöğretim|lise\s+ve\s+dengi|meslek\s+lise)\b", nl):
                    eff_edu_level = "ortaogretim"
                elif re.search(r"\b(?:lisans\s+program|lisans\s+bölüm|dört\s+yıllık|fakülte)\b", nl):
                    eff_edu_level = "lisans"

            # Infer exact B-group KPSS type for this leaf's level when document specifies P3/P93/P94
            eff_kpss_types = list(parsed.kpss_types or [])
            if not eff_kpss_types and doc_has_kpss and eff_edu_level:
                lvl_to_kpss = {"lisans": "P3", "onlisans": "P93", "ortaogretim": "P94"}
                if eff_edu_level in lvl_to_kpss:
                    eff_kpss_types = [lvl_to_kpss[eff_edu_level]]

            eff_kpss_years = list(parsed.kpss_years or []) or list(doc_kpss_years)
            eff_kpss_year = max(eff_kpss_years) if eff_kpss_years else parsed.kpss_year
            eff_kpss_min_score = parsed.kpss_min_score if parsed.kpss_min_score is not None else doc_kpss_min_score
            eff_kpss_type = eff_kpss_types[0] if eff_kpss_types else parsed.kpss_type

            qual_codes = list(parsed.qualification_codes or [])
            exact_leaf_codes = self._match_exact_osym_programs_in_cell(eff_edu_level, clean_leaf) if eff_edu_level else []
            for ec in exact_leaf_codes:
                if ec not in qual_codes:
                    qual_codes.append(ec)

            norm_leaf = normalize_tr(clean_leaf)
            explicit_any_degree = bool(
                re.search(
                    r"\bherhangi\s+bir\s+(?:lisans|ön\s*lisans|ortaöğretim|lise)\b|"
                    r"\blise\s+ve\s+dengi\s+okul\w*\s+mezun\b",
                    norm_leaf,
                )
            )
            # Strip spurious general codes (2001/3001/4001) when specific ÖSYM programs are listed and "herhangi bir" is NOT stated
            if exact_leaf_codes and not explicit_any_degree:
                qual_codes = [c for c in qual_codes if c not in ("2001", "3001", "4001")]

            if not qual_codes and eff_edu_level and _is_explicit_general_degree_text(eff_edu_level, norm_leaf):
                if eff_edu_level == "ortaogretim":
                    qual_codes = ["2001"]
                elif eff_edu_level == "onlisans":
                    qual_codes = ["3001"]
                elif eff_edu_level == "lisans":
                    qual_codes = ["4001"]

            field_statuses = dict(parsed.field_statuses)
            edu_tree = parsed.education_condition_tree
            has_broad_faculty = bool(_BROAD_FACULTY_RE.search(clean_leaf))
            if not qual_codes or has_broad_faculty:
                field_statuses["education_code"] = FieldStatus.IN_SOURCE_UNPARSED.value
            else:
                field_statuses["education_code"] = FieldStatus.VERIFIED.value
                # Use exact verified qualification_codes cleanly (clear stale parsed tree with spurious general codes or UNRESOLVED)
                edu_tree = None

            is_unresolved = field_statuses.get("education_code") == FieldStatus.IN_SOURCE_UNPARSED.value
            is_ext_ref = is_unresolved or (eff_edu_level is None)

            eff_accepted = list(parsed.accepted_education_levels or [])
            if eff_edu_level and eff_edu_level not in eff_accepted:
                eff_accepted.append(eff_edu_level)

            gc_payload = {
                "raw_cleaned_text": clean_leaf[:3000],
                "is_external_reference": is_ext_ref,
                "kpss_required": doc_has_kpss,
                "kpss_years": eff_kpss_years,
                "kpss_types": eff_kpss_types,
                "accepted_education_levels": eff_accepted,
                "no_higher_education": parsed.no_higher_education,
                "kpss_is_ranking_only": parsed.kpss_is_ranking_only,
                "has_c_clause": parsed.has_c_clause,
                "has_c_clause_2x_limit": parsed.has_c_clause_2x_limit,
                "age_limit": parsed.age_limit if parsed.age_limit is not None else doc_age_limit,
                "uncontrolled_conditions": list(parsed.uncontrolled_conditions or []),
            }

            out_positions.append(
                JobPosition(
                    source_position_id=f"{source_job_id}:p{pos_idx}",
                    title=leaf_title,
                    advertisement_title=leaf_title,
                    city=leaf_city or parsed.city,
                    quota=None,
                    education_level=eff_edu_level,
                    education_condition_tree=edu_tree,
                    kpss_type=eff_kpss_type,
                    kpss_min_score=eff_kpss_min_score,
                    kpss_year=eff_kpss_year,
                    general_conditions=json.dumps(gc_payload, ensure_ascii=False),
                    field_statuses=field_statuses,
                    source_evidences=parsed.source_evidences,
                    qualification_codes=qual_codes,
                    prohibit_higher_education=parsed.no_higher_education,
                    is_education_unresolved=is_unresolved,
                    kpss_required=doc_has_kpss,
                    uncontrolled_conditions=list(parsed.uncontrolled_conditions or []),
                    is_external_reference=is_ext_ref,
                )
            )

        return out_positions
