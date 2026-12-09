"""Source adapter converting SBB Kamu İlan HTML listings and extracted PDF text into domain models."""

from __future__ import annotations

import datetime
import hashlib
import html as html_lib
import json
import logging
import re
from typing import Any, Sequence
from urllib.parse import parse_qs, urlparse

from bs4 import BeautifulSoup

from kamudan.models import FieldStatus, Job, JobPosition
from kamudan.repositories.qualification_repository import QualificationRepository, normalize_tr
from kamudan.scrapers.pdf_extractor import PdfExtractionResult
from kamudan.scrapers.text_parser import PositionTextParser, compute_text_hash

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
    r"\b(?:sözleşmeli\s+personel\s+alacak|sözleşmeli\s+personel\s+alım|adet\s+sözleşmeli\s+personel)\b",
    re.IGNORECASE,
)


def is_academic_listing(institution: str, title: str, category: str = "") -> bool:
    """Return True if an SBB listing is an out-of-scope academic faculty/researcher ad."""
    norm = normalize_tr(f"{institution} {title} {category}")
    if "akademik" in norm:
        return True
    return bool(ACADEMIC_FILTER_REGEX.search(norm))


def parse_sbb_index_html(
    html_text: str,
    include_academic: bool = False,
    include_cancellations: bool = False,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """
    Parse SBB main page HTML into normalized unique listing metadata dicts.
    Returns (filtered_listings, stats_dict).
    """
    soup = BeautifulSoup(html_text or "", "html.parser")
    all_items: list[dict[str, Any]] = []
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
            # Also extract trailing parenthesized date range like "( 8 Aralık - 18 Aralık)"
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

        all_items.append(
            {
                "kod": kod,
                "href": href,
                "url": f"{SBB_BASE_URL}ilanDetay.aspx?kod={kod}",
                "institution": institution or "Kamu Kurumu",
                "title": title or "Kamu Personeli Alım İlanı",
                "date_range": date_range,
                "category": category,
                "is_academic": is_acad,
                "is_cancellation": is_cancel,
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
                    "url": f"{SBB_BASE_URL}ilanDetay.aspx?kod={kod}",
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

        kk_inst = normalize_institution_key(kk.institution)
        if not sbb_inst or not kk_inst:
            continue
        inst_match = (sbb_inst == kk_inst) or (sbb_inst in kk_inst) or (kk_inst in sbb_inst)
        if not inst_match:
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
        if denom > 0 and (overlap / denom) >= 0.5:
            return kk

    return None


def _infer_city_from_institution(institution: str, pdf_text: str) -> str | None:
    """Infer province name from institution name or explicit alias when PDF omits explicit city."""
    inst_norm = normalize_tr(institution)
    for alias, prov in _CITY_ALIASES.items():
        if normalize_tr(alias) in inst_norm:
            return prov
    for prov in _TURKISH_PROVINCES:
        if normalize_tr(prov) in inst_norm:
            return prov
    if re.search(r"\bmerkez\s+teşkilat\w*\b", pdf_text, re.IGNORECASE):
        return "ANKARA"
    return None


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
    out = re.sub(r"\bve\s+daha\s+üzeri\s+puan\b", "ve üzeri puan", out, flags=re.IGNORECASE)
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


class SbbAdapter:
    """Translate SBB HTML listing metadata + extracted PDF text into Job and JobPosition models."""

    def __init__(self, qualification_repo: QualificationRepository | None = None) -> None:
        self.q_repo = qualification_repo or QualificationRepository()
        self.parser = PositionTextParser(qualification_repo=self.q_repo)

    def adapt_listing(
        self,
        listing: dict[str, Any],
        pdf_result: PdfExtractionResult | None,
        ref_date: datetime.date | None = None,
        is_archive: bool = False,
    ) -> tuple[Job, list[JobPosition]]:
        """Convert one SBB listing + PDF extraction into (Job, [JobPosition, ...])."""
        today = ref_date or datetime.date.today()
        kod = str(listing.get("kod") or "").strip()
        if not kod:
            kod = hashlib.sha256(
                f"{listing.get('institution')}|{listing.get('title')}|{listing.get('date_range')}".encode("utf-8")
            ).hexdigest()[:16]

        source_job_id = f"sbb:{kod}"
        source_url = str(listing.get("url") or f"{SBB_BASE_URL}ilanDetay.aspx?kod={kod}").strip()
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

        # Detect optional Kariyer Kapısı / e-Devlet link mentioned inside PDF
        edevlet_url = None
        m_edevlet = re.search(r"https?://(?:www\.)?turkiye\.gov\.tr/[^\s\)\],;]+", norm_pdf_text, re.IGNORECASE)
        if m_edevlet:
            edevlet_url = m_edevlet.group(0).rstrip(".")
        apply_url = None
        m_kk = re.search(r"https?://isealimkariyerkapisi\.cbiko\.gov\.tr[^\s\)\],;]*", norm_pdf_text, re.IGNORECASE)
        if m_kk:
            apply_url = m_kk.group(0).rstrip(".")

        positions: list[JobPosition] = []
        is_scanned = pdf_result is None or pdf_result.is_scanned_or_empty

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
            parsed = self.parser.parse(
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

            # Detect multi-role / multi-branch PDF tables so we never falsely restrict to a single row
            kpss_level_groups = _distinct_kpss_level_groups(parsed.kpss_types)
            eff_quota = parsed.quota or inferred_quota or 0
            is_multi_level_4b = bool(
                _MULTI_ROLE_HINTS_RE.search(title)
                and eff_quota >= 5
                and (len(parsed.accepted_education_levels) >= 2 or len(kpss_level_groups) >= 2)
            )
            is_multi_branch_table = bool(
                eff_quota >= 5 and len(parsed.kpss_types) >= 3
            )
            is_unparsed_table = bool(
                parsed.education_level is None and not parsed.qualification_codes
            )
            is_multi_role_table = is_multi_level_4b or is_multi_branch_table

            is_ext_ref = is_multi_role_table or is_unparsed_table or (
                parsed.field_statuses.get("education_code") == FieldStatus.IN_SOURCE_UNPARSED.value
            )

            uncontrolled = list(parsed.uncontrolled_conditions)
            if is_multi_role_table or is_unparsed_table:
                note = "Çok kadrolu / tablo formatlı SBB PDF ilanı: pozisyon bazlı özel nitelikler için resmî PDF'i inceleyiniz."
                if note not in uncontrolled:
                    uncontrolled.insert(0, note)

            # Never claim a single narrow qualification code for a multi-role/multi-branch table
            qual_codes = [] if is_multi_role_table else list(parsed.qualification_codes)
            edu_tree = None if is_multi_role_table else parsed.education_condition_tree
            eff_edu_level = None if is_multi_level_4b else parsed.education_level
            field_statuses = dict(parsed.field_statuses)
            if is_multi_role_table or is_unparsed_table:
                field_statuses["education_code"] = FieldStatus.IN_SOURCE_UNPARSED.value
            if is_multi_level_4b:
                field_statuses["education_level"] = FieldStatus.UNCERTAIN.value

            # If PDF text never mentions KPSS at all, treat kpss_required honestly as False
            has_any_kpss_mention = bool(re.search(r"\bkpss\b", norm_pdf_text, re.IGNORECASE))
            eff_kpss_required = parsed.kpss_required and has_any_kpss_mention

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

            positions.append(
                JobPosition(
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
            )

        raw_meta = {
            "source": SBB_SOURCE_NAME,
            "is_active": is_active_flag,
            "is_archive": is_archive,
            "archive_year": listing.get("archive_year"),
            "sbb_kod": kod,
            "category": listing.get("category") or "",
            "date_range": date_range,
            "date_uncertain": date_uncertain,
            "page_count": pdf_result.page_count if pdf_result else 0,
            "char_count": pdf_result.char_count if pdf_result else 0,
            "metadata_only": pdf_result is None,
            "is_scanned_or_empty": bool(pdf_result.is_scanned_or_empty) if pdf_result is not None else False,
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
