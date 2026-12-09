"""Parser for Kariyer Kapısı job advertisement text and unstructured conditions."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import html
import json
import logging
import re
import sqlite3
from typing import Any

from kamudan.database import get_db_connection
from kamudan.education_conditions import ConditionNode, ConditionNodeType
from kamudan.models import FieldStatus, SourceEvidence
from kamudan.repositories.qualification_repository import QualificationRepository, normalize_tr

logger = logging.getLogger(__name__)

BBCODE_TAGS_REGEX = re.compile(r"\[/?[a-zA-Z0-9_-]+(?:=[^\]]*)?\]")
KPSS_YEAR_TYPE_REGEX = re.compile(
    r"\b(20\d{2})\s*(?:yılı\s*)?(?:kamu personeli seçme sınavı\s*)?(?:\([^\)]+\)\s*)?KPSS\s*(?:\([^\)]+\)\s*)?(?:puanı\s*)?(P\d+)\b",
    re.IGNORECASE,
)
KPSS_MIN_SCORE_PREFIX_REGEX = re.compile(
    r"(?:en az|asgari|taban)\s*(\d+(?:[.,]\d+)?)(?:\s*\([^)]*\))?(?:\s*(?:ve\s+üzeri(?:nde)?|ve\s+uzeri(?:nde)?|ve\s+üstü(?:nde)?|ve\s+ustu(?:nde)?|\+))?\s*puan",
    re.IGNORECASE,
)
KPSS_MIN_SCORE_POSTFIX_REGEX = re.compile(
    r"(\d+(?:[.,]\d+)?)(?:\s*\([^)]*\))?\s*(?:ve\s+üzeri(?:nde)?|ve\s+uzeri(?:nde)?|ve\s+üstü(?:nde)?|ve\s+ustu(?:nde)?|\+|üzeri|uzeri)\s*puan",
    re.IGNORECASE,
)
KPSS_MIN_SCORE_POSTFIX2_REGEX = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*puan\s*(?:ve\s+üzeri|ve\s+uzeri)",
    re.IGNORECASE,
)
KPSS_MIN_SCORE_AZ_OLMAMAK_REGEX = re.compile(
    r"(\d+(?:[.,]\d+)?)\s*(?:\([^)]*\)\s*)?puandan\s+az\s+olmamak\s+(?:üzere|uzere|kaydıyla|kaydiyla)",
    re.IGNORECASE,
)
KPSS_MIN_SCORE_WORD_PAREN_REGEX = re.compile(
    r"(?:kırk|kirk|elli|altmış|altmis|yetmiş|yetmis|seksen|doksan)"
    r"(?:\s+(?:bir|iki|üç|uc|dört|dort|beş|bes|altı|alti|yedi|sekiz|dokuz))?"
    r"\s*\(\s*(\d+(?:[.,]\d+)?)\s*\)"
    r"(?:\s*(?:ve\s+üzeri(?:nde)?|ve\s+uzeri(?:nde)?|ve\s+üstü(?:nde)?|ve\s+ustu(?:nde)?|\+|üzeri|uzeri))?"
    r"\s*puan",
    re.IGNORECASE,
)
KPSS_TYPE_TOKEN_REGEX = re.compile(
    r"\b(?:KPSS\s*[-–]?\s*)?P\s*\(\s*(\d{1,3})\s*\)|\b(?:KPSS\s*[-–]?\s*|\b)P(\d{1,3})\b",
    re.IGNORECASE,
)
KPSS_MIN_SCORE_REGEX = KPSS_MIN_SCORE_PREFIX_REGEX


def _extract_kpss_types(text: str) -> list[str]:
    """Extract normalized KPSS score types (e.g. P3, P93, P94) including parenthesized forms like KPSSP(3)."""
    found: list[str] = []
    for m in KPSS_TYPE_TOKEN_REGEX.finditer(text):
        num = m.group(1) or m.group(2)
        if not num:
            continue
        code = f"P{num}"
        if code not in found:
            found.append(code)
    return found


@dataclass(slots=True)
class ParsedJobPosition:
    """Structured extraction result for a job position."""

    title: str
    education_level: str | None = None
    accepted_education_levels: list[str] = field(default_factory=list)
    education_condition_raw: str | None = None
    qualification_codes: list[str] = field(default_factory=list)
    education_condition_tree: dict[str, Any] | None = None
    kpss_year: int | None = None
    kpss_type: str | None = None
    kpss_min_score: float | None = None
    kpss_required: bool = True
    kpss_years: list[int] = field(default_factory=list)
    kpss_types: list[str] = field(default_factory=list)
    has_weighted_kpss_formula: bool = False
    kpss_formula_desc: str | None = None
    kpss_is_ranking_only: bool = False
    kpss_ranking_desc: str | None = None
    has_c_clause: bool = False
    has_c_clause_2x_limit: bool = False
    quota: int | None = None
    city: str | None = None
    district: str | None = None
    gender: str | None = None
    no_higher_education: bool = False
    no_formal_student: bool = False
    age_limit: str | None = None
    military: str | None = None
    tattoo: str | None = None
    security_law_5188: str | None = None
    certificates: list[str] = field(default_factory=list)
    height_weight: str | None = None
    shift_health: list[str] = field(default_factory=list)
    other_conditions: list[str] = field(default_factory=list)
    experience: list[str] = field(default_factory=list)
    foreign_lang: list[str] = field(default_factory=list)
    ales: list[str] = field(default_factory=list)
    security_investigation: list[str] = field(default_factory=list)
    field_statuses: dict[str, str] = field(default_factory=dict)
    source_evidences: list[SourceEvidence] = field(default_factory=list)
    uncontrolled_conditions: list[str] = field(default_factory=list)


WEIGHTED_KPSS_FORMULA_REGEX = re.compile(
    r"(?:(?:kpss|kpssp\d+)[^\.\n;]{1,80}(?:yüzde yetmiş|yuzde yetmis|% ?70)|(?:yüzde yetmiş|yuzde yetmis|% ?70)[^\.\n;]{1,80}(?:kpss|kpssp\d+))",
    re.IGNORECASE,
)
RANKING_ONLY_KPSS_REGEX = re.compile(
    r"(?:kpss[^\.\n;]{0,80}(?:olmayan|mevcut\s+değil|mevcut\s+degil|ibraz\s+etmeyen)[^\.\n;]{0,80}70"
    r"|(?:olmayan|mevcut\s+değil|mevcut\s+degil|ibraz\s+etmeyen)[^\.\n;]{0,80}kpss[^\.\n;]{0,80}70"
    r"|belge\s+ibraz\s+etmeyenlerin\s+kpssp?3\s+puanı\s+70)",
    re.IGNORECASE,
)


def is_weighted_kpss_formula(text: str) -> bool:
    """Check if text specifies a composite weighted formula (e.g. 70% KPSS + 30% YDS)."""
    norm = normalize_tr(text)
    return bool(WEIGHTED_KPSS_FORMULA_REGEX.search(norm))


def is_ranking_only_kpss(text: str) -> bool:
    """Check if text specifies ranking-only KPSS where candidates without KPSS score are evaluated as 70."""
    norm = normalize_tr(text)
    return bool(RANKING_ONLY_KPSS_REGEX.search(norm))


C_CLAUSE_REGEX = re.compile(
    r"(?:\(\s*b\s*\)\s*bendinde\s+belirtilenler|\(\s*b\s*\)\s*(?:veya|ve)\s*\(\s*c\s*\)\s*(?:bendinde|f[ıi]kras[ıi]nda))",
    re.IGNORECASE,
)


def has_c_clause_education(text: str) -> bool:
    """Check if announcement text specifies broad clause (c) education scope."""
    norm = normalize_tr(text)
    return bool(C_CLAUSE_REGEX.search(norm))


C_CLAUSE_2X_REGEX = re.compile(
    r"(?:tavan[ıi]n[ıi]n\s*2\s*(?:\(\s*iki\s*\)\s*)?kat[ıi]\s*(?:ödenecek\s+pozisyonlar\s+)?i[çc]in\s*ba[şs]vuru\s*yapabilirler"
    r"|tavan[ıi]n[ıi]n\s*2\s*(?:\(\s*iki\s*\)\s*)?kat[ıi][^\.\n;]{0,140}\(\s*c\s*\)\s*(?:bendinde|f[ıi]kras[ıi]nda))",
    re.IGNORECASE,
)


def has_c_clause_2x_limit_check(text: str) -> bool:
    """Check if announcement restricts clause (c) graduates specifically to 2x wage ceiling."""
    norm = normalize_tr(text)
    return bool(C_CLAUSE_2X_REGEX.search(norm))


def is_informative_line(norm_line: str) -> bool:
    """Detect non-condition informational lines such as work location, job duties, or ranking notes."""
    informative_keywords = [
        "görev yapacaktır",
        "görev alacaktır",
        "hizmet verecektir",
        "emrinde görev",
        "görevlerin tamamını yürütecektir",
        "görevlerini yürütecektir",
        "görevleri yürütecektir",
        "istihdam edilmek üzere",
        "sıralama yapılacaktır",
        "dikkate alınacaktır",
    ]
    return any(k in norm_line for k in informative_keywords)


def clean_bbcode(text: str) -> str:
    """Remove BBCode tags, unescape HTML entities, replace non-breaking spaces, and normalize spacing."""
    if not text:
        return ""
    cleaned = text.replace("\u00A0", " ")
    cleaned = BBCODE_TAGS_REGEX.sub("", cleaned)
    cleaned = html.unescape(cleaned)
    cleaned = cleaned.replace("\u00A0", " ")
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r" *\n *", "\n", cleaned)
    cleaned = re.sub(r"\n{3,}", "\n\n", cleaned)
    return cleaned.strip()


def _is_non_education_line(raw_line: str, norm_line: str) -> bool:
    """Filter out KPSS ranking paragraphs, document upload items, and post-graduation experience lines."""
    # Reject application document / upload checklist lines (e.g. TÜBA preview "a. Lisans, yüksek lisans ... mezuniyet belgesi")
    if any(
        k in norm_line
        for k in (
            "mezuniyet belgesi",
            "mezuniyet belgelerini",
            "gösterir belge",
            "gosterir belge",
            "denklik belgesi talep edilir",
            "onaylı diploma",
            "onayli diploma",
            "resmî transkript",
            "resmi transkript",
            "mezun olunduğunu gösterir",
            "mezuniyet ortalaması",
        )
    ):
        return True

    has_explicit_grad_phrase = any(
        k in norm_line
        for k in (
            "bölümlerinden mezun",
            "programlarından mezun",
            "programından mezun",
            "programlarının birinden mezun",
            "programlarının herhangi birinden mezun",
            "alanlarından mezun",
            "alanından mezun",
            "alanı ve dallarından mezun",
            "fakültesinden mezun",
            "fakültesini bitirmiş",
            "okullarından mezun",
            "lise mezunu",
            "ortaöğretim mezunu",
            "önlisans mezunu",
            "ön lisans mezunu",
            "lisans mezunu",
            "doktora derecesine sahip",
            "yüksek lisans derecesine sahip",
        )
    )
    # Reject KPSS/YDS ranking formula paragraphs
    if not has_explicit_grad_phrase and (
        is_weighted_kpss_formula(raw_line)
        or (
            "kpss" in norm_line
            and any(k in norm_line for k in ("sıralama", "siralama", "yüzde yetmiş", "yuzde yetmis", "%70", "% 70"))
        )
    ):
        return True

    # Reject post-graduation work experience sentences ("lisans mezuniyetinden sonra ... yıl ... tecrübe")
    if not has_explicit_grad_phrase and (
        "mezuniyetinden sonra" in norm_line
        or "mezuniyet sonrası" in norm_line
        or (
            any(k in norm_line for k in ("tecrübe", "tecrube", "deneyim"))
            and "mezun olmak" not in norm_line
            and "bitirmiş olmak" not in norm_line
        )
    ):
        return True

    # Reject exam syllabus / curriculum topic lines (e.g. "c) Mezun olunan bölümün müfredatı kapsamında ... alan bilgisi")
    if not has_explicit_grad_phrase and any(
        k in norm_line for k in ("müfredat", "mufredat", "meslekî alan bilgisi", "mesleki alan bilgisi", "sınav konuları", "sinav konulari")
    ):
        return True

    return False


def _is_generic_table_reference(norm_text: str) -> bool:
    """Check if an education line only points generically to an external table or following lines."""
    if ("tablo" in norm_text and "belirtilen" in norm_text) or (
        "ekteki" in norm_text and any(k in norm_text for k in ("belirtilen", "yer alan", "tabloda", "listede"))
    ):
        return True
    if re.search(r"aşağıda\s+(?:belirtilen|yer\s+alan)\s+(?:bölümlerden|bölümlerinden|programlardan|alanlardan)", norm_text):
        return True
    return False


def _is_external_education_reference(norm_text: str) -> bool:
    """Check if education requirement only references an external regulation clause, vague faculty, or broad discipline."""
    if "ekteki" in norm_text and any(k in norm_text for k in ("belirtilen", "yer alan", "tabloda", "listede")):
        return True
    if "tablo" in norm_text and "belirtilen" in norm_text and not _is_broad_umbrella_candidate(norm_text):
        return True
    if re.search(
        r"maddesinin\s*\(\s*[bc]\s*\)\s*(?:veya\s*\(\s*c\s*\)\s*)?(?:fıkrasında|fıkrasının|bendinde|bendinin)\s*(?:sayılan|belirtilen)\s*(?:bölümlerden|alanlardan|programlardan)",
        norm_text,
    ):
        return True
    # Open/vague faculty reference with no concrete program name (e.g. "Fakültelerin ilgili bölümünden mezun olmak",
    # "Yükseköğretim Kurumlarının Lisans düzeyinde eğitim veren ilgili bölümlerinden mezun olmak")
    if re.match(
        r"^(?:(?:üniversitelerin|fakültelerin|(?:yükseköğretim|yüksek\s+öğretim|yükseköğrenim)\s+kurumlar[ıi]n[ıi]n)\s+)?"
        r"(?:(?:lisans|önlisans|ön\s+lisans|ortaöğretim)\s+düzeyinde\s+eğitim\s+veren\s+)?"
        r"ilgili\s+(?:bölüm(?:ün|lerin)?den|program(?:ın|ların)?dan|alan(?:ın|ların)?dan)\s+mezun",
        norm_text,
    ):
        return True
    # Broad postgraduate discipline umbrella (e.g. TÜBA "doktora derecesine sahip olmak veya ... tezli yüksek lisans")
    if "doktora derecesine sahip" in norm_text or "yüksek lisans derecesine sahip" in norm_text:
        return True
    return False


BROAD_UMBRELLA_PHRASES = (
    "mühendislik bölümleri",
    "mühendislik bölümü",
    "mühendislik fakültesi",
    "mühendislik fakülteleri",
    "sosyal ve beşeri bilimler",
    "sosyal ve beşerî bilimler",
    "fen ve mühendislik bilimleri",
    "sağlık ve yaşam bilimleri",
)


def _is_broad_umbrella_candidate(cand_norm: str) -> bool:
    """Check if an unresolved program token represents a broad discipline umbrella rather than a missing specific program."""
    return any(p in cand_norm for p in BROAD_UMBRELLA_PHRASES)


_TR_AGE_TENS: dict[str, int] = {
    "on": 10,
    "yirmi": 20,
    "otuz": 30,
    "kırk": 40,
    "kirk": 40,
    "elli": 50,
    "altmış": 60,
    "altmis": 60,
}
_TR_AGE_ONES: dict[str, int] = {
    "bir": 1,
    "iki": 2,
    "üç": 3,
    "uc": 3,
    "dört": 4,
    "dort": 4,
    "beş": 5,
    "bes": 5,
    "altı": 6,
    "alti": 6,
    "yedi": 7,
    "sekiz": 8,
    "dokuz": 9,
}
_TR_AGE_WORD_REGEX = re.compile(
    r"\b(on|yirmi|otuz|kırk|kirk|elli|altmış|altmis)\s*(bir|iki|üç|uc|dört|dort|beş|bes|altı|alti|yedi|sekiz|dokuz)?\s*"
    r"(?:yaşını\s*(?:doldurmamış|bitirmemiş)\s*olma(?:k|sı|si|ları|lari)|yaşından\s*gün\s*almamış)",
    re.IGNORECASE,
)


def _extract_age_limit(norm_text: str) -> str | None:
    """Extract upper age limit phrasing (numeric or Turkish number words, e.g., 'otuz beş yaşını doldurmamış olmak')."""
    age_m = (
        re.search(r"(\d{2})\s*(?:\([^)]*\)\s*)?yaşını\s*(?:doldurmamış|bitirmemiş)\s*olma(?:k|sı|si|ları|lari)", norm_text)
        or re.search(r"\(\s*(\d{2})\s*\)\s*yaşını\s*(?:doldurmamış|bitirmemiş)\s*olma(?:k|sı|si|ları|lari)", norm_text)
        or re.search(r"(\d{2})\s*(?:\([^)]*\)\s*)?yaşından\s*gün\s*almamış", norm_text)
        or re.search(r"(?:en fazla|en çok)\s*(\d{2})\s*(?:\([^)]*\)\s*)?yaş", norm_text)
    )
    if age_m:
        return f"en fazla {age_m.group(1)} yaş"
    word_m = _TR_AGE_WORD_REGEX.search(norm_text)
    if word_m:
        tens = _TR_AGE_TENS.get(word_m.group(1).lower(), 0)
        ones = _TR_AGE_ONES.get((word_m.group(2) or "").lower(), 0)
        val = tens + ones
        if 18 <= val <= 65:
            return f"en fazla {val} yaş"
    return None


_WRAPPED_NEW_ITEM_RE = re.compile(
    r"^(?:[-•*]\s*|\(\s*\d+\s*\)\s*|[a-zçğıöşü]{1,2}\s*[\)\.]\s*|\d+(?:\.\d+)*\s*[\)\.\-]\s*"
    r"|[A-ZÇĞİÖŞÜ0-9]+(?:\.[A-ZÇĞİÖŞÜ0-9]+)+\s*[-–]\s*"
    r"|[A-ZÇĞİÖŞÜ]{1,2}\s*[-–]\s*"
    r"|\()",
)
_TERMINAL_LINE_END_RE = re.compile(
    r"(?:[\.\:\;]|(?:olmak|olmaları|olması|bulunmamak|taşımak|gerekmektedir|edilecektir|yapılacaktır|yapacaktır|alınacaktır|verilecektir|gerekmekte|aranır|almak|almaları)\s*,?)$",
    re.IGNORECASE,
)
_SECTION_HEADING_RE = re.compile(
    r"^(?:aranan\s+nitelikler|genel\s+şartlar|özel\s+şartlar|başvuru\s+şartları|başvuru\s+koşulları|"
    r"sınava\s+katılma\s+(?:koşulları|şartları)|başvuru\s+tarihi|istenen\s+belgeler|diğer\s+şartlar|"
    r"öğrenim\s+(?:şartı|şartları|durumu)|tercih\s+nedenleri|açıklamalar|notlar)\b",
    re.IGNORECASE,
)
_SECTION_HEADING_SUFFIX_RE = re.compile(
    r"(?:aranan\s+nitelikler|genel\s+şartlar|özel\s+şartlar|başvuru\s+şartları|başvuru\s+koşulları)\s*[:;]?$",
    re.IGNORECASE,
)
_ACADEMIC_SCOPE_SUFFIX_RE = re.compile(
    r"\b(?:fakültesi|fakülteleri|programı|programları|bölümü|bölümleri)\b",
    re.IGNORECASE,
)


def _extract_title_program_candidates(adv_title: str | None, require_academic_suffix: bool = False) -> list[str]:
    """Extract academic program/faculty candidate strings from advertisement_title when explicitly present."""
    if not adv_title or not adv_title.strip():
        return []
    title = adv_title.strip()
    candidates: list[str] = []

    # 1. Parenthesized segments (e.g. "(Hukuk Fakültesi - 15 Kontenjan)", "(İstatistik, Ekonometri, ...)")
    for paren_inner in re.findall(r"\(([^()]+)\)", title):
        cleaned = re.sub(r"\s*[-–]\s*\d+\s*kontenjan\b.*$", "", paren_inner, flags=re.IGNORECASE).strip(" \t\r\n,;:-–")
        if not cleaned:
            continue
        if require_academic_suffix:
            if _ACADEMIC_SCOPE_SUFFIX_RE.search(cleaned):
                candidates.append(cleaned)
        else:
            candidates.append(cleaned)

    if require_academic_suffix:
        return candidates

    # 2. Comma-separated program list after closing parenthesis (e.g. "Uzman (KPSS Puanı) İktisat, İşletme, ...")
    if ")" in title:
        after_paren = title.rsplit(")", 1)[-1].strip(" \t\r\n,;:-–")
        if after_paren and "," in after_paren:
            candidates.append(after_paren)

    # 3. Direct title ending with explicit academic scope suffix (e.g. "Ziraat Mühendisliği Lisans Programı")
    if _ACADEMIC_SCOPE_SUFFIX_RE.search(title):
        cleaned = re.sub(r"\s*[-–]\s*\d+\s*kontenjan\b.*$", "", title, flags=re.IGNORECASE).strip()
        cleaned = re.sub(
            r"\s+(?:lisans|önlisans|ön\s+lisans|ortaöğretim)?\s*(?:programı|programları|bölümü|bölümleri|fakültesi|fakülteleri)$",
            "",
            cleaned,
            flags=re.IGNORECASE,
        ).strip(" \t\r\n,;:-–")
        if cleaned and cleaned not in candidates:
            candidates.append(cleaned)

    return candidates


def _merge_wrapped_lines(raw_lines: list[str]) -> list[str]:
    """Merge hard-wrapped continuation lines inside bullet items without merging distinct clauses or tables."""
    if len(raw_lines) <= 1:
        return list(raw_lines)

    merged: list[str] = []
    for raw_line in raw_lines:
        line = raw_line.strip(" \t\r")
        if not line:
            continue
        if not merged:
            merged.append(line)
            continue

        prev = merged[-1]
        prev_norm = normalize_tr(prev)
        curr_norm = normalize_tr(line)

        starts_new_item = (
            bool(_WRAPPED_NEW_ITEM_RE.match(line))
            or bool(_SECTION_HEADING_RE.match(curr_norm))
            or bool(_SECTION_HEADING_SUFFIX_RE.search(curr_norm))
            or bool(re.match(r"^[A-ZÇĞİÖŞÜ0-9\s/]{3,40}\s*:", line))
            or (line.isupper() and len(line) >= 4)
            or curr_norm.startswith("alınacak personel")
            or curr_norm.startswith("not:")
        )
        prev_is_complete = (
            bool(_TERMINAL_LINE_END_RE.search(prev))
            or bool(_SECTION_HEADING_RE.match(prev_norm))
            or bool(_SECTION_HEADING_SUFFIX_RE.search(prev_norm))
            or bool(re.match(r"^[A-ZÇĞİÖŞÜ0-9\s/]{3,40}\s*:", prev))
            or (prev.isupper() and len(prev) >= 4)
            or (prev.rstrip(" ,;").endswith(")") and not re.match(r"^(?:puan|olmak|olmaları|ve\b|veya\b|mezun)", curr_norm))
        )
        # Keep KPSS score table sub-lines (e.g. Zafer "İktisat (Ekonomi) P14, P15") as separate lines
        if _extract_kpss_types(line) and "kpss" not in curr_norm and "puan" not in curr_norm:
            starts_new_item = True

        if not starts_new_item and not prev_is_complete:
            merged[-1] = f"{prev} {line}"
        else:
            merged.append(line)

    return merged


def compute_text_hash(text: str) -> str:
    """Generate SHA-256 hash of cleaned text."""
    return hashlib.sha256(text.strip().encode("utf-8")).hexdigest()


class PositionTextParser:
    """Extracts typed domain fields and audit evidence from job position postings."""

    def __init__(self, qualification_repo: Any | None = None) -> None:
        self.q_repo = qualification_repo or QualificationRepository()

    def parse(
        self,
        raw_position: dict[str, Any],
        position_index: int = 0,
        source_job_id: str = "JOB",
        preview_text: str | None = None,
    ) -> ParsedJobPosition:
        """Parse raw position JSON into structured ParsedJobPosition."""
        unvan = (raw_position.get("unvan") or raw_position.get("ilanBaslik") or "Kadro").strip()
        raw_metin = raw_position.get("ilanMetni") or ""
        cleaned_metin = clean_bbcode(raw_metin)

        # Break text into separate lines/clauses, merging hard-wrapped bullet continuations
        raw_lines = [line.strip(" \t\r") for line in cleaned_metin.split("\n") if line.strip(" \t\r")]
        lines = [line.rstrip(" ,;") for line in _merge_wrapped_lines(raw_lines)]

        parsed = ParsedJobPosition(title=unvan)

        # 1. Parse Kontenjan and City from kontenjanList
        self._parse_kontenjan_and_city(raw_position, parsed)

        # 2. Parse Evaluation stages (degerlemeAsamaList) for KPSS requirement
        self._parse_evaluation_stages(raw_position, parsed)

        # 3. Parse lines of text for education, KPSS, and general conditions
        adv_title = (raw_position.get("ilanBaslik") or "").strip() or None
        self._parse_condition_lines(lines, parsed, position_index, preview_text=preview_text, adv_title=adv_title)

        # Check gender in title / ilanBaslik if not extracted from text (A6)
        if not parsed.gender:
            title_to_check = f"{raw_position.get('ilanBaslik', '')} {raw_position.get('unvan', '')}"
            m_erkek = re.search(r"(?:^|[\s\(\-\–\_\/])erkek(?:[\s\)\-\–\_\/\,\.]|$)", title_to_check, re.IGNORECASE)
            m_kadin = re.search(r"(?:^|[\s\(\-\–\_\/])(kadın|kadin)(?:[\s\)\-\–\_\/\,\.]|$)", title_to_check, re.IGNORECASE)
            if m_erkek and not m_kadin:
                parsed.gender = "ERKEK"
                parsed.field_statuses["gender"] = FieldStatus.VERIFIED.value
            elif m_kadin and not m_erkek:
                parsed.gender = "KADIN"
                parsed.field_statuses["gender"] = FieldStatus.VERIFIED.value

        # Build uncontrolled conditions summary list for user transparency (A3 & Stage 11)
        uncontrolled: list[str] = []
        if parsed.kpss_is_ranking_only and parsed.kpss_ranking_desc:
            uncontrolled.append(parsed.kpss_ranking_desc)
        if parsed.gender:
            uncontrolled.append(f"Cinsiyet: {parsed.gender}")
        if parsed.age_limit:
            uncontrolled.append(f"Yaş Şartı ({parsed.age_limit})")
        if parsed.height_weight:
            uncontrolled.append("Boy-Kilo Şartı")
        if parsed.military:
            uncontrolled.append("Askerlik Şartı")
        if parsed.tattoo:
            uncontrolled.append("Dövme Şartı")
        if parsed.security_law_5188:
            uncontrolled.append("Özel Güvenlik (5188) Şartları")
        if parsed.certificates:
            uncontrolled.append(f"Belge/Sertifika: {', '.join(parsed.certificates)}")
        if parsed.shift_health:
            uncontrolled.append("Vardiya / Sağlık Koşulları")
        if parsed.no_formal_student:
            uncontrolled.append("Örgün Öğrenci Olmama Şartı")
        if parsed.experience:
            for exp in parsed.experience:
                uncontrolled.append(f"Deneyim: {exp}")
        if parsed.foreign_lang:
            for yds in parsed.foreign_lang:
                uncontrolled.append(f"Yabancı Dil: {yds}")
        if parsed.ales:
            for a in parsed.ales:
                uncontrolled.append(f"ALES: {a}")
        if parsed.security_investigation:
            for sec in parsed.security_investigation:
                uncontrolled.append(f"Güvenlik Soruşturması: {sec}")
        if parsed.other_conditions:
            for cond in parsed.other_conditions:
                uncontrolled.append(f"Diğer şartlar (ayrıştırılamadı): {cond}")
        parsed.uncontrolled_conditions = uncontrolled

        return parsed

    def _parse_kontenjan_and_city(
        self,
        raw_position: dict[str, Any],
        parsed: ParsedJobPosition,
    ) -> None:
        kontenjan_list = raw_position.get("kontenjanList") or []
        total_quota = 0
        cities: list[str] = []
        districts: list[str] = []

        for item in kontenjan_list:
            q = item.get("kontenjan") or 0
            total_quota += int(q)
            raw_il = item.get("il") or ""
            if "/" in raw_il:
                parts = raw_il.split("/", 1)
                c = parts[0].strip().upper()
                d = parts[1].strip()
                cities.append(c)
                districts.append(d)
            elif raw_il.strip():
                cities.append(raw_il.strip().upper())

        parsed.quota = total_quota if total_quota > 0 else None
        parsed.city = ", ".join(dict.fromkeys(cities)) if cities else None
        parsed.district = ", ".join(dict.fromkeys(districts)) if districts else None

        if parsed.quota is not None:
            parsed.field_statuses["quota"] = FieldStatus.VERIFIED.value
        else:
            parsed.field_statuses["quota"] = FieldStatus.NOT_IN_SOURCE.value

        if parsed.city:
            parsed.field_statuses["city"] = FieldStatus.VERIFIED.value
        else:
            parsed.field_statuses["city"] = FieldStatus.NOT_IN_SOURCE.value

    def _parse_evaluation_stages(
        self,
        raw_position: dict[str, Any],
        parsed: ParsedJobPosition,
    ) -> None:
        stages = raw_position.get("degerlemeAsamaList") or []
        for stage in stages:
            if stage.get("sinavsizAsama") == 1:
                parsed.kpss_required = False
                parsed.kpss_year = None
                parsed.kpss_type = None
                parsed.kpss_min_score = None
                parsed.field_statuses["kpss"] = FieldStatus.VERIFIED.value
                parsed.source_evidences.append(
                    SourceEvidence(
                        field_name="kpss",
                        text_ref="degerlemeAsamaList.sinavsizAsama",
                        hash=compute_text_hash("sinavsizAsama=1"),
                        snippet="Sınavsız aşama (KPSS şartı aranmamaktadır)",
                    )
                )
                break

    def _parse_condition_lines(
        self,
        lines: list[str],
        parsed: ParsedJobPosition,
        position_index: int,
        preview_text: str | None = None,
        adv_title: str | None = None,
    ) -> None:
        edu_lines: list[str] = []
        in_job_description = False
        in_edu_continuation = False
        in_kpss_sublines = False
        just_saw_kpss_type_subline = False

        for idx, line in enumerate(lines):
            norm_line = normalize_tr(line)
            line_categorized = False
            is_new_clause = bool(re.match(r"^(?:[a-zçğıöşü]{1,2}\s*[\)\.]|\d+(?:\.\d+)*\s*[\)\.\-])\s*", norm_line))
            if is_new_clause:
                in_edu_continuation = False
                in_kpss_sublines = False
                just_saw_kpss_type_subline = False

            # A5: Exclude Görev Tanımı / Görevler from conditions
            if (
                any(h in norm_line for h in ("görev tanımı", "gorev tanimi", "görevleri:", "gorevleri:", "görevler:", "gorevler:"))
                or norm_line.startswith("görev tanımı")
                or norm_line.startswith("gorev tanimi")
                or norm_line in ("görevler", "gorevler")
            ):
                in_job_description = True

            if in_job_description:
                if "vardiya" in norm_line:
                    parsed.shift_health.append(line)
                continue

            # KPSS condition check (if not already marked sınavsız)
            # KPSS condition check (if not already marked sınavsız)
            if parsed.kpss_required:
                if "kpss şartı aranmamaktadır" in norm_line or "kpss aranmaz" in norm_line:
                    parsed.kpss_required = False
                    parsed.field_statuses["kpss"] = FieldStatus.VERIFIED.value
                    parsed.source_evidences.append(
                        SourceEvidence(
                            field_name="kpss",
                            text_ref=f"line_{idx}",
                            hash=compute_text_hash(line),
                            snippet=line,
                        )
                    )
                    line_categorized = True
                elif "kpss" in norm_line or "sınav" in norm_line or "puan" in norm_line:
                    # Check for weighted formula
                    if is_weighted_kpss_formula(line):
                        parsed.has_weighted_kpss_formula = True
                        parsed.kpss_formula_desc = "%70 KPSS + %30 Yabancı Dil ağırlıklı sıralama"
                        parsed.kpss_min_score = None
                        line_categorized = True

                    # Extract multi-year or single year (including hyphenated ranges like "2025 - 2026")
                    multi_year_m = re.search(r"\b(202[4-6])\s*(?:veya|ve|,|/|-|–)\s*(202[4-6])\b", line, re.IGNORECASE)
                    if multi_year_m and ("kpss" in norm_line or "kamu personel" in norm_line):
                        for y in (int(multi_year_m.group(1)), int(multi_year_m.group(2))):
                            if y not in parsed.kpss_years:
                                parsed.kpss_years.append(y)
                        parsed.kpss_years.sort()
                        if parsed.kpss_year is None:
                            parsed.kpss_year = parsed.kpss_years[0]
                            parsed.field_statuses["kpss_year"] = FieldStatus.VERIFIED.value
                        line_categorized = True
                    else:
                        single_year_m = re.search(r"\b(202[4-6])\s*(?:yılı|yıllarında)?.*kpss|\bkpss.*\b(202[4-6])\b", line, re.IGNORECASE)
                        if single_year_m:
                            y_val = int(single_year_m.group(1) or single_year_m.group(2))
                            if y_val not in parsed.kpss_years:
                                parsed.kpss_years.append(y_val)
                            if parsed.kpss_year is None:
                                parsed.kpss_year = y_val
                                parsed.field_statuses["kpss_year"] = FieldStatus.VERIFIED.value
                            line_categorized = True

                    # Extract KPSS types (including parenthesized forms like KPSSP(3))
                    types_found = _extract_kpss_types(line)
                    if types_found and "kpss" in norm_line:
                        for t in types_found:
                            if t not in parsed.kpss_types:
                                parsed.kpss_types.append(t)
                        if parsed.kpss_type is None and parsed.kpss_types:
                            parsed.kpss_type = parsed.kpss_types[0]
                            parsed.field_statuses["kpss_type"] = FieldStatus.VERIFIED.value
                        line_categorized = True

                    if "kpss" in norm_line:
                        in_kpss_sublines = True
                        just_saw_kpss_type_subline = False
                elif in_kpss_sublines:
                    sub_types = _extract_kpss_types(line)
                    if sub_types:
                        for t in sub_types:
                            if t not in parsed.kpss_types:
                                parsed.kpss_types.append(t)
                        if parsed.kpss_type is None and parsed.kpss_types:
                            parsed.kpss_type = parsed.kpss_types[0]
                            parsed.field_statuses["kpss_type"] = FieldStatus.VERIFIED.value
                        if not parsed.has_weighted_kpss_formula and parsed.kpss_min_score is None:
                            inline_m = re.search(r"\bP\d{1,2}\s+(\d{2}(?:[.,]\d{1,2})?)\b", line, re.IGNORECASE)
                            if inline_m:
                                s_val = float(inline_m.group(1).replace(",", "."))
                                if 45.0 <= s_val <= 99.0:
                                    parsed.kpss_min_score = s_val
                                    parsed.field_statuses["kpss_min_score"] = FieldStatus.VERIFIED.value
                        line_categorized = True
                        just_saw_kpss_type_subline = True
                    elif (
                        just_saw_kpss_type_subline
                        and not parsed.has_weighted_kpss_formula
                        and parsed.kpss_min_score is None
                    ):
                        standalone_score = re.match(r"^\s*(\d{2}(?:[.,]\d{1,2})?)\s*$", line)
                        if standalone_score:
                            s_val = float(standalone_score.group(1).replace(",", "."))
                            if 45.0 <= s_val <= 99.0:
                                parsed.kpss_min_score = s_val
                                parsed.field_statuses["kpss_min_score"] = FieldStatus.VERIFIED.value
                                line_categorized = True
                        just_saw_kpss_type_subline = False
                    else:
                        just_saw_kpss_type_subline = False

            # KPSS min score check (prefix, postfix, word-paren "seksen (80)", "X puandan az olmamak üzere", and "Asgari KPSS Puanı: 70")
            # Guard: never extract KPSS min score from YDS/YÖKDİL/ALES-only lines without KPSS mention
            is_non_kpss_exam_line = (
                "kpss" not in norm_line
                and (
                    any(k in norm_line for k in ("yds", "e-yds", "yabancı dil", "yabanci dil", "yökdil", "yokdil"))
                    or bool(re.search(r"\bales\b", norm_line))
                )
            )
            if not parsed.has_weighted_kpss_formula and parsed.kpss_min_score is None and not is_non_kpss_exam_line:
                asgari_m = re.search(r"(?:asgari\s*kpss\s*puanı|kpss\s*taban\s*puanı)\s*:\s*(\d+(?:[.,]\d+)?)", line, re.IGNORECASE)
                min_m = (
                    asgari_m
                    or KPSS_MIN_SCORE_PREFIX_REGEX.search(line)
                    or KPSS_MIN_SCORE_POSTFIX_REGEX.search(line)
                    or KPSS_MIN_SCORE_POSTFIX2_REGEX.search(line)
                    or KPSS_MIN_SCORE_AZ_OLMAMAK_REGEX.search(line)
                    or KPSS_MIN_SCORE_WORD_PAREN_REGEX.search(line)
                )
                if min_m and ("kpss" in norm_line or "puan" in norm_line or asgari_m):
                    score_val = float(min_m.group(1).replace(",", "."))
                    parsed.kpss_min_score = score_val
                    parsed.field_statuses["kpss_min_score"] = FieldStatus.VERIFIED.value
                    line_categorized = True

            # Deneyim şartı
            if (
                ("deneyim" in norm_line or "tecrübe" in norm_line or "tecrube" in norm_line)
                and any(k in norm_line for k in ("en az", "yıl", "yil", "mesleki", "alanında", "alaninda", "sahip bulunmak", "sahip olmak", "tecrübesi", "deneyimi"))
            ):
                parsed.experience.append(line)
                line_categorized = True

            # Yabancı Dil şartı
            if any(k in norm_line for k in ("yds", "e-yds", "yabancı dil", "yabanci dil", "toefl", "kpds", "ingilizce bildiğini", "ingilizce bildigini", "dil puanı", "dil puani")):
                parsed.foreign_lang.append(line)
                line_categorized = True

            # ALES şartı (strict word boundary to avoid matching "müdahalesi")
            if (
                re.search(r"\bales\b", norm_line)
                or "akademik personel ve lisansüstü" in norm_line
                or "akademik personel ve lisansustu" in norm_line
            ):
                parsed.ales.append(line)
                line_categorized = True

            # Güvenlik soruşturması
            if "güvenlik soruşturması" in norm_line or "guvenlik sorusturmasi" in norm_line or "arşiv araştırması" in norm_line or "arsiv arastirmasi" in norm_line:
                parsed.security_investigation.append(line)
                line_categorized = True

            # "Yükseköğretim mezunu olmamak" / "Üst öğrenim mezunu olmamak" condition
            if (
                "yükseköğretim kurumlarının herhangi bir programından mezun olmamak" in norm_line
                or "üst öğrenim mezunu olmamak" in norm_line
                or "üst öğrenimden mezun olmamak" in norm_line
                or "ust ogrenim mezunu olmamak" in norm_line
                or (
                    "yükseköğretim" in norm_line
                    and ("mezun olmamak" in norm_line or "mezuniyeti bulunmamak" in norm_line)
                )
            ):
                parsed.no_higher_education = True
                parsed.field_statuses["no_higher_education"] = FieldStatus.VERIFIED.value
                parsed.source_evidences.append(
                    SourceEvidence(
                        field_name="no_higher_education",
                        text_ref=f"line_{idx}",
                        hash=compute_text_hash(line),
                        snippet=line,
                    )
                )
                continue

            # A3: "Örgün öğretim öğrencisi olmamak"
            if ("örgün öğretim" in norm_line or "örgün öğretime" in norm_line) and any(k in norm_line for k in ("öğrenci olmamak", "öğrencisi olmamak", "kaydı bulunmamak")):
                parsed.no_formal_student = True
                line_categorized = True
                continue

            # A3: Yaş Şartı
            age_limit = _extract_age_limit(norm_line)
            if age_limit:
                parsed.age_limit = age_limit
                line_categorized = True

            # A3: Askerlik Şartı
            if "askerlik" in norm_line and any(k in norm_line for k in ("ilişiği bulunmamak", "ilişiği olmamak", "muvazzaf", "askerlik çağı", "askerlikle ilgisi")):
                parsed.military = line
                line_categorized = True

            # A3: Dövme Şartı
            if "dövme" in norm_line or "dovme" in norm_line:
                parsed.tattoo = line
                line_categorized = True

            # A3: Özel Güvenlik (5188) Şartları
            if "5188" in norm_line:
                parsed.security_law_5188 = line
                line_categorized = True

            # Gender condition
            if "cinsiyeti erkek olmak" in norm_line or "erkek olmak" in norm_line:
                parsed.gender = "ERKEK"
                parsed.field_statuses["gender"] = FieldStatus.VERIFIED.value
                line_categorized = True
            elif "cinsiyeti kadın olmak" in norm_line or "kadın olmak" in norm_line:
                parsed.gender = "KADIN"
                parsed.field_statuses["gender"] = FieldStatus.VERIFIED.value
                line_categorized = True

            # Height & Weight
            if "boyunun 17" in norm_line or "boy uzunluğu" in norm_line or "beden kitle endeksi" in norm_line:
                parsed.height_weight = line
                line_categorized = True

            # Certificates
            if (
                "belgesi" in norm_line
                or "kimlik kartı" in norm_line
                or "sertifika" in norm_line
                or "ruhsatname" in norm_line
                or "avukatlık ruhsatı" in norm_line
            ):
                parsed.certificates.append(line)
                line_categorized = True

            # A3: Shift & Health
            if any(k in norm_line for k in ("vardiyalı", "vardiya", "tehlikeli ve çok tehlikeli", "sağlık ve benzeri engelleri bulunmamak", "akıl hastalığı", "sağlık kurulu raporu", "sağlık problemi", "sağlık durumu", "seyahate ve arazide")):
                parsed.shift_health.append(line)
                line_categorized = True

            # Education requirement candidate lines
            if (
                "mezun" in norm_line
                or "bitirmiş olmak" in norm_line
                or "doktora derecesine sahip" in norm_line
                or "yüksek lisans derecesine sahip" in norm_line
                or "öğrenim dalı" in norm_line
                or "ogrenim dali" in norm_line
                or "öğrenim düzeyi" in norm_line
                or "ogrenim duzeyi" in norm_line
            ) and not _is_non_education_line(line, norm_line):
                edu_lines.append(line)
                line_categorized = True
                if re.search(r"aşağıda\s+(?:belirtilen|yer\s+alan)\s+(?:bölümlerden|bölümlerinden|programlardan|alanlardan)", norm_line):
                    in_edu_continuation = True
            elif in_edu_continuation and not _is_non_education_line(line, norm_line):
                if any(k in norm_line for k in ("bölüm", "program", "fakülte", "alan", "iibf", "mühendislik")):
                    edu_lines.append(line)
                    line_categorized = True

            # If not matching any known category, check whether it is informative or an unclassified condition
            if not line_categorized:
                if not is_informative_line(norm_line):
                    parsed.other_conditions.append(line)

        # Supplement from preview_text if not present in sub-position
        kpss_types_from_preview = False
        if preview_text:
            prev_norm = normalize_tr(preview_text)
            if not parsed.age_limit:
                prev_age = _extract_age_limit(prev_norm)
                if prev_age:
                    parsed.age_limit = prev_age
            if not parsed.foreign_lang:
                yds_m = re.search(r"\b(?:YDS|e-YDS|Yabancı Dil Bilgisi Seviye Tespit Sınavı)[^\n\r\.]+", preview_text, re.IGNORECASE)
                if yds_m:
                    parsed.foreign_lang.append(yds_m.group(0).strip())
            if not parsed.experience:
                exp_m = re.search(r"en az\s+\d+\s+yıl\s+mesleki\s+tecrübeye\s+sahip\s+bulunmak", preview_text, re.IGNORECASE)
                if exp_m:
                    parsed.experience.append(exp_m.group(0).strip())

            # Check for weighted formula in preview
            if not parsed.has_weighted_kpss_formula:
                if is_weighted_kpss_formula(preview_text):
                    parsed.has_weighted_kpss_formula = True
                    parsed.kpss_formula_desc = "%70 KPSS + %30 Yabancı Dil ağırlıklı sıralama"
                    parsed.kpss_min_score = None

            # Multi-year or single year in preview
            if not parsed.kpss_years:
                multi_year_m = re.search(r"\b(202[4-6])\s*(?:veya|ve|,|/|-|–)\s*(202[4-6])\b", preview_text, re.IGNORECASE)
                if multi_year_m and ("kpss" in prev_norm or "kamu personel" in prev_norm):
                    for y in (int(multi_year_m.group(1)), int(multi_year_m.group(2))):
                        if y not in parsed.kpss_years:
                            parsed.kpss_years.append(y)
                    parsed.kpss_years.sort()
                    if parsed.kpss_year is None:
                        parsed.kpss_year = parsed.kpss_years[0]
                        parsed.field_statuses["kpss_year"] = FieldStatus.VERIFIED.value
                else:
                    single_year_m = re.search(r"\b(202[4-6])\s*(?:yılı|yıllarında)?.*kpss|\bkpss.*\b(202[4-6])\b", preview_text, re.IGNORECASE)
                    if single_year_m:
                        y_val = int(single_year_m.group(1) or single_year_m.group(2))
                        parsed.kpss_years = [y_val]
                        if parsed.kpss_year is None:
                            parsed.kpss_year = y_val
                            parsed.field_statuses["kpss_year"] = FieldStatus.VERIFIED.value

            # Types in preview
            if not parsed.kpss_types:
                types_found = _extract_kpss_types(preview_text)
                if types_found and "kpss" in prev_norm:
                    kpss_types_from_preview = True
                    for t in types_found:
                        if t not in parsed.kpss_types:
                            parsed.kpss_types.append(t)
                    if parsed.kpss_type is None and parsed.kpss_types:
                        parsed.kpss_type = parsed.kpss_types[0]
                        parsed.field_statuses["kpss_type"] = FieldStatus.VERIFIED.value

        # Always evaluate text-based special clauses across both preview and sub-position lines
        full_to_check = f"{preview_text or ''} {' '.join(lines)}".strip()
        if full_to_check:
            if not parsed.has_weighted_kpss_formula and is_weighted_kpss_formula(full_to_check):
                parsed.has_weighted_kpss_formula = True
                parsed.kpss_formula_desc = "%70 KPSS + %30 Yabancı Dil ağırlıklı sıralama"
                parsed.kpss_min_score = None

            if is_ranking_only_kpss(full_to_check):
                parsed.kpss_is_ranking_only = True
                parsed.kpss_ranking_desc = "Sıralama puanı: KPSS P3 %70 + YDS %30 (KPSS yoksa 70 sayılır)"
                if parsed.kpss_ranking_desc not in parsed.uncontrolled_conditions:
                    parsed.uncontrolled_conditions.insert(0, parsed.kpss_ranking_desc)

            if has_c_clause_education(full_to_check):
                parsed.has_c_clause = True

            if has_c_clause_2x_limit_check(full_to_check):
                parsed.has_c_clause_2x_limit = True

        # Supplement KPSS min score from preview_text (KPSS lines only, never YDS/ALES) if absent in sub-position
        if (
            preview_text
            and parsed.kpss_required
            and not parsed.has_weighted_kpss_formula
            and not parsed.kpss_is_ranking_only
            and parsed.kpss_min_score is None
        ):
            for pl in preview_text.split("\n"):
                pl_norm = normalize_tr(pl)
                if "kpss" not in pl_norm:
                    continue
                if any(k in pl_norm for k in ("yds", "e-yds", "yabancı dil", "ales")):
                    continue
                asgari_m = re.search(r"(?:asgari\s*kpss\s*puanı|kpss\s*taban\s*puanı)\s*:\s*(\d+(?:[.,]\d+)?)", pl, re.IGNORECASE)
                min_m = (
                    asgari_m
                    or KPSS_MIN_SCORE_PREFIX_REGEX.search(pl)
                    or KPSS_MIN_SCORE_POSTFIX_REGEX.search(pl)
                    or KPSS_MIN_SCORE_POSTFIX2_REGEX.search(pl)
                    or KPSS_MIN_SCORE_AZ_OLMAMAK_REGEX.search(pl)
                    or KPSS_MIN_SCORE_WORD_PAREN_REGEX.search(pl)
                )
                if min_m:
                    parsed.kpss_min_score = float(min_m.group(1).replace(",", "."))
                    parsed.field_statuses["kpss_min_score"] = FieldStatus.VERIFIED.value
                    break

        # Resolve educational requirements from collected candidate lines
        self._resolve_education(edu_lines, parsed, position_index, preview_text=preview_text, adv_title=adv_title)

        # Filter preview-sourced KPSS types by resolved education level so P3/P93/P94 never leak across levels
        if kpss_types_from_preview and parsed.kpss_types and parsed.education_level:
            eff_levels = set(parsed.accepted_education_levels or [parsed.education_level])
            filtered_types: list[str] = []
            for t in parsed.kpss_types:
                if t == "P94":
                    if "ortaogretim" in eff_levels:
                        filtered_types.append(t)
                elif t == "P93":
                    if "onlisans" in eff_levels:
                        filtered_types.append(t)
                else:
                    if eff_levels & {"lisans", "yuksek_lisans", "doktora"}:
                        filtered_types.append(t)
            if filtered_types:
                parsed.kpss_types = filtered_types
                parsed.kpss_type = filtered_types[0]
                parsed.field_statuses["kpss_type"] = FieldStatus.VERIFIED.value

    def _resolve_education(
        self,
        edu_lines: list[str],
        parsed: ParsedJobPosition,
        position_index: int,
        preview_text: str | None = None,
        adv_title: str | None = None,
    ) -> None:
        if not edu_lines and preview_text:
            prev_lines = [l.strip(" \t\r") for l in preview_text.split("\n") if l.strip(" \t\r")]
            for pl in prev_lines:
                pl_norm = normalize_tr(pl)
                if (
                    ("mezun" in pl_norm or "bitirmiş olmak" in pl_norm or "fakülte" in pl_norm or "fakulte" in pl_norm)
                    and any(
                        k in pl_norm
                        for k in (
                            "lisans",
                            "dört yıllık",
                            "dort yillik",
                            "önlisans",
                            "ön lisans",
                            "ortaöğretim",
                            "lise",
                            "bölümlerinden",
                            "bölümlerden",
                            "programlarından",
                            "programlardan",
                            "alanlarından",
                            "alanlardan",
                        )
                    )
                    and not _is_non_education_line(pl, pl_norm)
                ):
                    edu_lines.append(pl)

        if not edu_lines:
            parsed.field_statuses["education"] = FieldStatus.NOT_IN_SOURCE.value
            return

        combined = " ".join(edu_lines)
        if preview_text:
            combined += " " + preview_text
        comb_norm = normalize_tr(combined)

        # Prefer concrete program/department lines over generic "Tablo I / Ek-1" pointer lines
        concrete_edu_lines = [l for l in edu_lines if not _is_generic_table_reference(normalize_tr(l))]
        primary_edu_line = concrete_edu_lines[0] if concrete_edu_lines else edu_lines[0]
        parsed.education_condition_raw = primary_edu_line
        norm_line = normalize_tr(primary_edu_line)

        # 1. Determine level
        if "yüksek lisans" in norm_line and "doktora" in norm_line:
            parsed.education_level = "yuksek_lisans"
            parsed.accepted_education_levels = ["yuksek_lisans", "doktora"]
        elif "ortaöğretim" in norm_line or "lise" in norm_line:
            parsed.education_level = "ortaogretim"
        elif "önlisans" in norm_line or "ön lisans" in norm_line:
            parsed.education_level = "onlisans"
        elif "doktora" in norm_line:
            parsed.education_level = "doktora"
        elif "yüksek lisans" in norm_line:
            parsed.education_level = "yuksek_lisans"
        elif any(k in norm_line for k in ("lisans", "dört yıllık", "dort yillik", "4 yıllık", "4 yillik", "fakülte", "fakulte")):
            parsed.education_level = "lisans"
        elif any(k in comb_norm for k in ("lisans", "dört yıllık", "dort yillik", "4 yıllık", "4 yillik", "fakülte", "fakulte", "fakültelerin")):
            parsed.education_level = "lisans"

        parsed.field_statuses["education_level"] = (
            FieldStatus.VERIFIED.value if parsed.education_level else FieldStatus.UNCERTAIN.value
        )

        # Check dedicated "Öğrenim Dalı: <program>" line (e.g. TAK Uzman Yrd)
        dali_line = next(
            (l for l in edu_lines if re.search(r"(?:öğrenim|ogrenim)\s*dal[ıi]\s*:", normalize_tr(l))),
            None,
        )
        if dali_line:
            prog_name = re.sub(r"^.*?öğrenim\s*dalı\s*:\s*", "", dali_line, flags=re.I).strip()
            codes, tree, is_unres = self._match_against_db(prog_name, parsed.education_level, position_index)
            parsed.qualification_codes = codes
            parsed.education_condition_tree = tree
            if is_unres:
                parsed.field_statuses["education_code"] = FieldStatus.IN_SOURCE_UNPARSED.value
            elif codes:
                parsed.field_statuses["education_code"] = FieldStatus.VERIFIED.value
            return

        clean_edu = re.sub(
            r"^(?:[-•*]\s*|\(\s*\d+\s*\)\s*|[a-zçğıöşü]{1,2}\s*[\)\.]\s*|\d+(?:\.\d+)*\s*[\)\.\-]\s*)",
            "",
            primary_edu_line,
            flags=re.IGNORECASE,
        ).strip()
        norm_edu = normalize_tr(clean_edu)
        without_parens = " ".join(re.sub(r"\([^)]*\)", "", norm_edu).split()).strip()
        without_generic_any = re.sub(
            r"herhangi\s+bir\s+(?:alan[ıi]ndan|alan[ıi]|dal[ıi]ndan|dal[ıi]|bölümünden|bölümü|program[ıi]ndan|program[ıi])",
            "",
            without_parens,
        )

        has_specific_field = any(
            k in without_generic_any
            for k in (
                "alanı", "alani", "dalları", "dallari",
                "alanından", "alanindan", "alanlarından", "alanlarindan",
                "dalından", "dalindan", "dallarından", "dallarindan",
                "bölümü", "bolumu", "bölümünden", "bolumunden",
                "programı", "programi", "programından", "programindan",
                "meslek lisesi",
            )
        )

        # 2. Check special rules:
        # Rule a0-1: Multi-level "en az lise ve dengi okul mezunu" (e.g. HSK VHKİ with certificate alternative)
        if re.search(r"\ben\s+az\s+(?:lise|ortaöğretim)(?:\s+(?:ve|veya)\s+dengi)?\s*(?:okul\s+)?mezun", without_parens):
            parsed.education_level = "ortaogretim"
            parsed.accepted_education_levels = ["ortaogretim", "onlisans", "lisans"]
            parsed.qualification_codes = ["2001", "3001", "4001"]
            parsed.education_condition_tree = ConditionNode(
                node_id=f"pos_{position_index}_multi_lvl",
                node_type=ConditionNodeType.ANY_OF,
                children=[
                    ConditionNode(node_id=f"pos_{position_index}_c_2001", node_type=ConditionNodeType.QUALIFICATION_CODE, value="2001"),
                    ConditionNode(node_id=f"pos_{position_index}_c_3001", node_type=ConditionNodeType.QUALIFICATION_CODE, value="3001"),
                    ConditionNode(node_id=f"pos_{position_index}_c_4001", node_type=ConditionNodeType.QUALIFICATION_CODE, value="4001"),
                ],
                description="En az ortaöğretim (lise/önlisans/lisans) mezunu olmak (2001/3001/4001)",
            ).to_dict()
            parsed.field_statuses["education_level"] = FieldStatus.VERIFIED.value
            parsed.field_statuses["education_code"] = FieldStatus.VERIFIED.value
            return

        # Rule a0-2: Multi-level general "Ortaöğretim veya ön lisans mezunu olmak" (e.g. AB Bşk. Şoför)
        if not has_specific_field and re.search(
            r"\b(?:ortaöğretim|lise)\b(?:\s*(?:veya|ve|,|/)\s*)\b(?:ön\s*lisans|önlisans)\b",
            without_parens,
        ):
            accepted_lvls = ["ortaogretim", "onlisans"]
            gen_codes = ["2001", "3001"]
            if re.search(r"(?:veya|ve|,|/)\s*lisans\b", without_parens):
                accepted_lvls.append("lisans")
                gen_codes.append("4001")
            parsed.education_level = "ortaogretim"
            parsed.accepted_education_levels = accepted_lvls
            parsed.qualification_codes = gen_codes
            parsed.education_condition_tree = ConditionNode(
                node_id=f"pos_{position_index}_multi_lvl",
                node_type=ConditionNodeType.ANY_OF,
                children=[
                    ConditionNode(node_id=f"pos_{position_index}_c_{c}", node_type=ConditionNodeType.QUALIFICATION_CODE, value=c)
                    for c in gen_codes
                ],
                description=f"Çok düzeyli genel öğrenim şartı ({'/'.join(gen_codes)})",
            ).to_dict()
            parsed.field_statuses["education_level"] = FieldStatus.VERIFIED.value
            parsed.field_statuses["education_code"] = FieldStatus.VERIFIED.value
            return
        # Rule a: "Herhangi bir ortaöğretim" / "Lise veya dengi" -> 2001 (A1 & A2)
        is_general_lise = any(
            p in without_parens
            for p in (
                "herhangi bir ortaöğretim",
                "herhangi bir ortaogretim",
                "ortaöğretim kurumlarının herhangi bir",
                "ortaogretim kurumlarinin herhangi bir",
                "herhangi bir lise",
                "lise veya dengi okul",
                "lise ve dengi okul",
                "lise veya dengi",
                "lise ve dengi",
                "lise mezunu",
                "ortaöğretim mezunu",
                "ortaogretim mezunu",
            )
        ) or bool(
            re.match(
                r"^(?:en\s+az\s+)?(?:ortaöğretim|ortaogretim|lise)\s+(?:düzeyinde\s+eğitim\s+veren\s+)?"
                r"(?:kurum\w*|okul\w*|program\w*|bölüm\w*)\s+herhangi\s+bir\w*\s+mezun",
                without_parens,
            )
        )
        if is_general_lise and not has_specific_field:
            parsed.qualification_codes = ["2001"]
            parsed.education_condition_tree = ConditionNode(
                node_id=f"pos_{position_index}_n1",
                node_type=ConditionNodeType.QUALIFICATION_CODE,
                value="2001",
                description="Ortaöğretim (Lise veya dengi) mezunu olmak (2001)",
            ).to_dict()
            parsed.field_statuses["education_code"] = FieldStatus.VERIFIED.value
            return

        # Rule b: "Herhangi bir önlisans" -> 3001 (ONLY when no specific program list precedes it)
        is_general_onlisans = (
            "herhangi bir önlisans" in without_parens
            or "herhangi bir ön lisans" in without_parens
            or bool(
                re.match(
                    r"^(?:(?:yükseköğretim|yükseköğrenim)\s+kurumlar[ıi]n[ıi]n\s+|üniversitelerin\s*;?\s*|meslek\s+yüksekokullar[ıi]n[ıi]n\s+)?"
                    r"(?:herhangi\s+bir\s+)?ön\s*lisans\s+(?:program(?:[ıi]|lar[ıi]n)?(?:[ıi]n)?\s*(?:herhangi\s+)?(?:birinden|dan)|bölüm(?:ü|lerin)?\s*(?:herhangi\s+)?(?:birinden|den)|mezun)",
                    without_parens,
                )
            )
            or (
                "ilgili " not in without_parens
                and not has_specific_field
                and bool(
                    re.match(
                        r"^(?:en\s+az\s+(?:iki|2)\s+yıllık\s+)?"
                        r"ön\s*lisans\s+(?:düzeyinde\s+eğitim\s+veren\s+)?"
                        r"(?:yükseköğretim\s+|yükseköğrenim\s+|meslek\s+yüksekokul\w*\s+)?"
                        r"(?:kurum\w*|okul\w*|program\w*|bölüm\w*)\s+herhangi\s+bir\w*\s+mezun",
                        without_parens,
                    )
                )
            )
        )
        if is_general_onlisans:
            parsed.qualification_codes = ["3001"]
            parsed.education_condition_tree = ConditionNode(
                node_id=f"pos_{position_index}_n1",
                node_type=ConditionNodeType.QUALIFICATION_CODE,
                value="3001",
                description="Herhangi bir önlisans mezunu olmak (3001)",
            ).to_dict()
            parsed.field_statuses["education_code"] = FieldStatus.VERIFIED.value
            return

        # Rule c: "Herhangi bir lisans" / open "üniversitelerin lisans düzeyinde eğitim veren bölümlerinden" -> 4001
        is_general_lisans = (
            "herhangi bir lisans" in without_parens
            or "fakültelerin herhangi bir" in without_parens
            or (
                "ilgili " not in without_parens
                and "tablo" not in without_parens
                and "ekteki" not in without_parens
                and (
                    bool(
                        re.match(
                            r"^(?:(?:yurt\s+içi\s+(?:veya|ve)\s+yurt\s+dışındaki|türkiye(?:'|’)?de\s+yerleşik)\s+)?"
                            r"(?:en\s+az\s+(?:dört|dort|4)\s+yıllık\s+)?"
                            r"(?:(?:yükseköğretim|yüksek\s+öğretim|yükseköğrenim)\s+kurumlar[ıi]n[ıi]n\s+|üniversitelerin\s*;?\s*|fakültelerin\s+)?"
                            r"(?:herhangi\s+bir\s+)?lisans\s+"
                            r"(?:düzeyinde\s+eğitim\s+veren\s+)?"
                            r"(?:program(?:[ıi]|lar[ıi]n)?(?:[ıi]n)?\s*(?:herhangi\s+)?(?:birinden|dan)|bölüm(?:ü|leri|lerin)?(?:den)?\s*(?:herhangi\s+)?(?:birinden)?|mezun)",
                            without_parens,
                        )
                    )
                    or (
                        not has_specific_field
                        and bool(
                            re.match(
                                r"^(?:(?:yurt\s+içi\s+(?:veya|ve)\s+yurt\s+dışındaki|türkiye(?:'|’)?de\s+yerleşik)\s+)?"
                                r"(?:en\s+az\s+(?:dört|dort|4)\s+yıllık\s+)?"
                                r"lisans\s+(?:düzeyinde\s+eğitim\s+veren\s+)?"
                                r"(?:yükseköğretim\s+|yüksek\s+öğretim\s+|yükseköğrenim\s+)?"
                                r"(?:kurum\w*|okul\w*|fakülte\w*|program\w*|bölüm\w*)\s+herhangi\s+bir\w*\s+mezun",
                                without_parens,
                            )
                        )
                    )
                )
            )
        )
        if is_general_lisans:
            parsed.qualification_codes = ["4001"]
            parsed.education_condition_tree = ConditionNode(
                node_id=f"pos_{position_index}_n1",
                node_type=ConditionNodeType.QUALIFICATION_CODE,
                value="4001",
                description="Herhangi bir lisans mezunu olmak (4001)",
            ).to_dict()
            parsed.field_statuses["education_code"] = FieldStatus.VERIFIED.value
            return

        # Rule d: "İmam Hatip" -> 2049
        if "imam hatip" in norm_line:
            parsed.qualification_codes = ["2049"]
            parsed.education_condition_tree = ConditionNode(
                node_id=f"pos_{position_index}_n1",
                node_type=ConditionNodeType.QUALIFICATION_CODE,
                value="2049",
                description="İmam Hatip Alanı (2049)",
            ).to_dict()
            parsed.field_statuses["education_code"] = FieldStatus.VERIFIED.value
            return

        # Rule e: External regulation/table reference without an inline closed program list
        if _is_external_education_reference(norm_edu):
            # Before leaving as external reference, check if advertisement_title specifies verified concrete programs
            if self.q_repo and adv_title:
                db_empty = hasattr(self.q_repo, "count") and self.q_repo.count() == 0
                for title_cand in _extract_title_program_candidates(adv_title, require_academic_suffix=False):
                    t_codes, t_tree, t_unres = self._match_against_db(title_cand, parsed.education_level, position_index)
                    t_progs = (t_tree or {}).get("programs") or []
                    if t_codes or (db_empty and t_progs and ("," in title_cand or bool(_ACADEMIC_SCOPE_SUFFIX_RE.search(adv_title)))):
                        parsed.qualification_codes = t_codes
                        parsed.education_condition_tree = t_tree
                        parsed.field_statuses["education_code"] = (
                            FieldStatus.IN_SOURCE_UNPARSED.value if t_unres else FieldStatus.VERIFIED.value
                        )
                        return

            tree = ConditionNode(
                node_id=f"pos_{position_index}_ext_ref",
                node_type=ConditionNodeType.UNRESOLVED,
                value=primary_edu_line,
                description=f"Dış yönetmelik/tablo atfı: {primary_edu_line[:120]}",
            ).to_dict()
            tree["is_external_reference"] = True
            parsed.qualification_codes = []
            parsed.education_condition_tree = tree
            parsed.field_statuses["education_code"] = FieldStatus.IN_SOURCE_UNPARSED.value
            return

        # 3. Match against qualifications table via exact matching
        if self.q_repo:
            codes, tree, is_unresolved = self._match_against_db(primary_edu_line, parsed.education_level, position_index)

            # Shared-body scope narrowing: when body lists multiple faculties/programs AND advertisement_title specifies
            # a parenthesized academic scope (Fakültesi/Fakülteleri/Programı/Programları/Bölümü/Bölümleri) that resolves
            # to a strict subset of the body's codes/programs, prefer the narrower title scope to prevent cross-matching.
            if adv_title and codes:
                for title_scope in _extract_title_program_candidates(adv_title, require_academic_suffix=True):
                    t_codes, t_tree, t_unres = self._match_against_db(title_scope, parsed.education_level, position_index)
                    body_progs = (tree or {}).get("programs") or []
                    title_progs = (t_tree or {}).get("programs") or []
                    if (
                        t_codes
                        and (is_unresolved or not t_unres)
                        and set(t_codes) <= set(codes)
                        and (set(t_codes) < set(codes) or (body_progs and len(title_progs) < len(body_progs)))
                    ):
                        codes, tree, is_unresolved = t_codes, t_tree, t_unres
                        break

            parsed.qualification_codes = codes
            parsed.education_condition_tree = tree
            if is_unresolved:
                parsed.field_statuses["education_code"] = FieldStatus.IN_SOURCE_UNPARSED.value
            elif codes:
                parsed.field_statuses["education_code"] = FieldStatus.VERIFIED.value
            else:
                parsed.field_statuses["education_code"] = FieldStatus.UNCERTAIN.value

    def _match_against_db(
        self,
        raw_text: str,
        level: str | None,
        position_index: int,
    ) -> tuple[list[str], dict[str, Any] | None, bool]:
        """
        Check match against qualification tables.
        Returns:
            (codes: list[str], condition_tree: dict, is_unresolved: bool)
        """
        # 1. Detect multiple quoted programs in single condition (e.g. Position 0 / İlan 1)
        quoted_programs = re.findall(r'"([^"]+)"', raw_text)
        if len(quoted_programs) > 1:
            unique_progs = list(dict.fromkeys(quoted_programs))
            tree = ConditionNode(
                node_id=f"pos_{position_index}_unres",
                node_type=ConditionNodeType.UNRESOLVED,
                value=unique_progs,
                description=f"Birden fazla program kombinasyonu: {', '.join(unique_progs[:5])}",
            ).to_dict()
            tree["programs"] = unique_progs
            return [], tree, True

        # 2. Normalize and strip prefixes/suffixes to extract candidate programs
        norm = normalize_tr(raw_text)
        # Strip leading list markers (e.g. "- ", "-Yükseköğretim", "(3) ", "a) ", "1. ", "1.2-", "1- ") without breaking hyphenated names
        norm = re.sub(
            r"^(?:[-•*]\s*|\(\s*\d+\s*\)\s*|[a-zçğıöşü]{1,2}\s*[\)\.]\s*|\d+(?:\.\d+)*\s*[\)\.\-]\s*)",
            "",
            norm,
        ).strip()
        # Strip alphanumeric cadre/announcement code prefixes (e.g. "ktu.yrd.1- ", "a1 ilan kodundan; ... ve ", "(15 kişilik) ... kadrosu için; ")
        norm = re.sub(r"^[a-zçğıöşü0-9]+(?:\.[a-zçğıöşü0-9]+)+\s*[-–]\s*", "", norm).strip()
        norm = re.sub(r"^[a-z]\d+\s+ilan\s+kodundan\s*;\s*.*?\bve\s+", "", norm).strip()
        norm = re.sub(r"^(?:\(\s*\d+\s*kişilik\s*\)\s*)?[^;\n]{0,110}kadrosu\s+için\s*;\s*", "", norm).strip()
        norm = re.sub(r"\(\s*lise\s+(?:ve|veya)\s+dengi\s*\)", "", norm).strip()

        norm_clean = (
            norm.replace("ön lisans", "önlisans")
            .replace(" ya da ", " veya ")
            .replace(" mezunu olmak", " mezun olmak")
        )

        # Strip legal / institutional preamble prefixes (including multi-part KGM, SGK, Dicle, Selçuk, İÜ-C phrasings)
        norm_clean = re.sub(
            r"^(?:yükseköğrenim|yüksek\s+öğrenim)\s+kurumlar[ıi]na\s+bağl[ıi]\s+(?:lisans|önlisans|ortaöğretim)\s+programlar[ıi]ndan\s*;?\s*",
            "",
            norm_clean,
        )
        norm_clean = re.sub(r"^(?:fakültelerin|üniversitelerin|meslek\s+liselerinin)\s*;?\s*", "", norm_clean)
        norm_clean = re.sub(
            r"^(?:en\s+az\s+)?(?:dört|dort|4)\s+yıllık\s+(?:(?:lisans\s+)?eğitimi?\s+veren\s+)?(?:bir\s+)?",
            "",
            norm_clean,
        )
        norm_clean = re.sub(
            r"^(?:yükseköğretim|yüksek\s+öğretim|yükseköğrenim|yüksek\s+öğrenim|ortaöğretim)\s+kurumlar[ıi]n[ıi]n\s+",
            "",
            norm_clean,
        )
        # Strip pre-list YÖK equivalency clause (e.g. Dicle "... kurumlarının veya bunlara denkliği ... kurumlarının İktisat, ...")
        norm_clean = re.sub(
            r"^(?:veya|ya da)\s+(?:buna|bunlara)\s+denkliği\s+.*?(?:yükseköğretim|yüksek\s+öğretim|öğretim)\s+kurumlar[ıi]n[ıi]n\s+",
            "",
            norm_clean,
        )
        norm_clean = re.sub(
            r"^(?:lisans|önlisans|ortaöğretim)\s+düzeyinde\s+eğitim\s+veren\s+",
            "",
            norm_clean,
        )
        norm_clean = re.sub(r"^(?:ilgili\s+)?(?:fakültelerin(?:in)?|üniversitelerin)\s*;?\s*", "", norm_clean)
        norm_clean = re.sub(r"^iibf\s+için\s+", "", norm_clean)

        # Normalize explicit "hukuk fakültesini bitirmiş olmak" / "hukuk fakültesi mezunu" -> "hukuk"
        norm_clean = re.sub(
            r"\bhukuk\s+fakültesi(?:ni|nden)?\s+(?:bitirmiş|mezun)\s+olmak.*",
            "hukuk",
            norm_clean,
        )

        # Strip YÖK / yetkili makam equivalency tails BEFORE suffix stripping
        norm_clean = re.sub(
            r"\s+(?:ya da|veya|ile)\s+(?:buna|bunlara)\s+denkliği.*",
            "",
            norm_clean,
        )
        # Preserve dual-group clauses like "... fakültelerinden veya sosyal hizmetler, ... bölümlerinden" (SGK)
        norm_clean = re.sub(r"\s+fakültelerinden\s+(?:veya|ve|ile)\s+", ", ", norm_clean)
        norm_clean = re.sub(
            r"\s+(?:bölüm(?:ü|leri)\s+mezunları\s+için|bölümleri\s+için|bölümlerinin\s+(?:herhangi\s+)?birinden|bölümlerinden|fakültelerinden).*",
            "",
            norm_clean,
        )

        core = re.sub(
            r"\s+(?:lisans|önlisans|ortaöğretim)?\s*programlar(?:[ıi]n)?[ıi]n\s+(?:herhangi\s+)?birinden(?:\s+mezun\s+olmak)?.*",
            "",
            norm_clean,
        )
        core = re.sub(
            r"\s+(?:lisans|önlisans|ortaöğretim)?\s*program(?:[ıi]n)?dan(?:\s+mezun\s+olmak)?.*",
            "",
            core,
        )
        core = re.sub(
            r"\s+(?:lisans|önlisans|ortaöğretim)\s+(?:düzeyinde\s+)?mezun\s+olmak.*",
            "",
            core,
        )
        core = re.sub(
            r"\s+(?:alan[ıi]\s+ve\s+dallar[ıi]n[ıi]n\s+(?:herhangi\s+)?birinden|alanlar[ıi]n[ıi]n\s+(?:herhangi\s+)?birinden|alan[ıi]ndan|alan[ıi]\s+ve\s+dallar[ıi]ndan|bölümünden)\s+mezun\s+olmak.*",
            "",
            core,
        )
        core = re.sub(
            r"\s+(?:alan[ıi]\s+ve\s+dallar[ıi]n[ıi]n|alanlar[ıi]n[ıi]n)\s+(?:herhangi\s+)?birinden.*",
            "",
            core,
        )
        core = re.sub(r"\s+(?:mezun|bitirmiş)\s+olmak.*", "", core).strip(" \t\r\n,;.")

        raw_candidates = [c.strip() for c in re.split(r",|\s+veya\s+", core) if c.strip()]
        candidates = []
        for rc in raw_candidates:
            # Split "X ile Y" into separate candidates unless it's the official program "internet ile pazarlama"
            ile_parts = [rc] if "internet ile pazarlama" in rc else [p.strip() for p in re.split(r"\s+ile\s+", rc) if p.strip()]
            for ip in ile_parts:
                ip_clean = ip.strip(" \t\r\n,;.\"'“”‘’")
                ip_clean = re.sub(
                    r"\s+(?:alan[ıi]\s+ve\s+dallar[ıi](?:ndan)?|bölümü|fakültesi|fakülteleri)$",
                    "",
                    ip_clean,
                ).strip(" \t\r\n,;.\"'“”‘’")
                sub_parts = re.split(r"(?<=mühendisliği)\s+ve\s+", ip_clean, flags=re.I)
                candidates.extend(sp.strip(" \t\r\n,;.\"'“”‘’") for sp in sub_parts if sp.strip(" \t\r\n,;.\"'“”‘’"))
        if not candidates and core:
            candidates = [core.strip(" \t\r\n,;.\"'“”‘’")]

        if not candidates:
            tree = ConditionNode(
                node_id=f"pos_{position_index}_unres",
                node_type=ConditionNodeType.UNRESOLVED,
                value=raw_text,
                description=raw_text[:100],
            ).to_dict()
            return [], tree, True

        # 3. Query DB and search each candidate program separately
        level_filter = level or "lisans"
        cand_matches: dict[str, set[str]] = {cand: set() for cand in candidates}
        expanded_programs: list[str] = []

        def _fold_diacritics(s: str) -> str:
            return s.replace("â", "a").replace("î", "i").replace("û", "u")

        def _lookup_exact(target_norm: str, db_rows: list[Any], allow_hyphen_space: bool = False) -> set[str]:
            target_folded = _fold_diacritics(target_norm)
            target_hs = target_folded.replace("-", " ") if allow_hyphen_space else target_folded

            def _eq(db_str: str) -> bool:
                d_folded = _fold_diacritics(db_str)
                if d_folded == target_folded:
                    return True
                if allow_hyphen_space and d_folded.replace("-", " ") == target_hs:
                    return True
                return False

            hits: set[str] = set()
            for r in db_rows:
                code = r["code"]
                progs = json.loads(r["program_names_derived"] or "[]")
                if any(_eq(normalize_tr(p)) for p in progs):
                    hits.add(code)
                    continue

                fb = r["field_branch_name"]
                if fb:
                    fb_norm = normalize_tr(fb)
                    fb_core = re.sub(r"\s+alan[iı]\s+(?:ve\s+dallar[iı]|dallar[iı])?", "", fb_norm).strip()
                    if _eq(fb_norm) or _eq(fb_core):
                        hits.add(code)
                        continue

                db_cond = (
                    normalize_tr(r["education_condition_raw"])
                    .replace("ön lisans", "önlisans")
                    .replace(" ya da ", " veya ")
                )
                db_core = re.sub(
                    r"\s+(?:lisans|önlisans|ortaöğretim)\s+programlar(?:[iı]n)?[iı]n\s+birinden\s+mezun\s+olmak.*",
                    "",
                    db_cond,
                )
                db_core = re.sub(
                    r"\s+(?:lisans|önlisans|ortaöğretim)\s+program(?:[iı]n)?dan\s+mezun\s+olmak.*",
                    "",
                    db_core,
                )
                db_core = re.sub(
                    r"\s+(?:lisans|önlisans|ortaöğretim)\s+mezun\s+olmak.*",
                    "",
                    db_core,
                )
                db_core = re.sub(
                    r"\s+(?:alan[iı]ndan|alan[iı]\s+ve\s+dallar[iı]ndan|bölümünden)\s+mezun\s+olmak.*",
                    "",
                    db_core,
                )
                db_core = re.sub(r"\s+mezun\s+olmak.*", "", db_core).strip(" \t\r\n,;.")
                if _eq(db_core):
                    hits.add(code)
            return hits

        try:
            with get_db_connection(
                self.q_repo.db_path,
                read_only=getattr(self.q_repo, "read_only", False),
            ) as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT code, level, field_branch_name, education_condition_raw, program_names_derived FROM qualifications WHERE level = ?",
                    (level_filter,),
                )
                rows = cursor.fetchall()
                for cand in candidates:
                    cand_norm = normalize_tr(cand)
                    direct_hits = _lookup_exact(cand_norm, rows)
                    if not direct_hits:
                        direct_hits = _lookup_exact(cand_norm, rows, allow_hyphen_space=True)
                    if direct_hits:
                        cand_matches[cand].update(direct_hits)
                        expanded_programs.append(cand)
                        continue

                    # Fallback A: Slash-separated variants (e.g. "yönetim bilimleri/yönetim bilimleri programları")
                    if "/" in cand_norm:
                        slash_parts = [p.strip() for p in cand_norm.split("/") if p.strip()]
                        slash_codes: set[str] = set()
                        all_slash_resolved = bool(slash_parts)
                        for sp in slash_parts:
                            sp_hits = _lookup_exact(sp, rows)
                            if not sp_hits:
                                sp_stripped = re.sub(r"\s+program(?:lar[ıi]|[ıi])$", "", sp).strip()
                                if sp_stripped and sp_stripped != sp:
                                    sp_hits = _lookup_exact(sp_stripped, rows)
                            if sp_hits:
                                slash_codes.update(sp_hits)
                            else:
                                all_slash_resolved = False
                        if all_slash_resolved and slash_codes:
                            cand_matches[cand].update(slash_codes)
                            expanded_programs.extend(slash_parts)
                            continue

                    # Fallback B: Parenthetical synonym (e.g. "iktisat (ekonomi)", "kamu yönetimi (siyaset bilimi ve kamu yönetimi)")
                    if "(" in cand_norm and ")" in cand_norm:
                        outer = " ".join(re.sub(r"\([^)]*\)", "", cand_norm).split()).strip()
                        inners = [m.strip() for m in re.findall(r"\(([^)]+)\)", cand_norm) if m.strip()]
                        parts_to_check = [p for p in [outer, *inners] if p]
                        paren_codes: set[str] = set()
                        all_paren_resolved = bool(parts_to_check)
                        for pp in parts_to_check:
                            pp_hits = _lookup_exact(pp, rows)
                            if pp_hits:
                                paren_codes.update(pp_hits)
                            else:
                                all_paren_resolved = False
                        if all_paren_resolved and paren_codes:
                            cand_matches[cand].update(paren_codes)
                            expanded_programs.extend(parts_to_check)
                            continue

                    expanded_programs.append(cand)
        except (sqlite3.Error, FileNotFoundError) as exc:
            logger.warning("DB match error: %s", type(exc).__name__)

        final_programs = list(dict.fromkeys(expanded_programs)) or candidates

        # 4. Analyze candidate match results:
        # If any candidate name was NOT found in the table, do NOT reduce to a single code.
        unfound = [c for c in candidates if not cand_matches[c]]
        if unfound:
            found_codes = set().union(*(cand_matches[c] for c in candidates if cand_matches[c]))
            children = [
                ConditionNode(
                    node_id=f"pos_{position_index}_c_{c}",
                    node_type=ConditionNodeType.QUALIFICATION_CODE,
                    value=c,
                )
                for c in sorted(found_codes)
            ]
            children.append(
                ConditionNode(
                    node_id=f"pos_{position_index}_unres",
                    node_type=ConditionNodeType.UNRESOLVED,
                    value=unfound,
                    description=f"Tabloda bulunamayan programlar: {', '.join(unfound)}",
                )
            )
            tree = ConditionNode(
                node_id=f"pos_{position_index}_any",
                node_type=ConditionNodeType.ANY_OF,
                children=children,
            ).to_dict()
            tree["programs"] = final_programs
            if any(_is_broad_umbrella_candidate(normalize_tr(u)) for u in unfound):
                tree["has_broad_umbrella"] = True
            return sorted(found_codes), tree, True

        # All candidates matched
        all_codes = set().union(*(cand_matches[c] for c in candidates))
        if len(all_codes) == 1:
            code = list(all_codes)[0]
            tree = ConditionNode(
                node_id=f"pos_{position_index}_c_{code}",
                node_type=ConditionNodeType.QUALIFICATION_CODE,
                value=code,
                description=f"Nitelik Kodu: {code}",
            ).to_dict()
            tree["programs"] = final_programs
            return [code], tree, False
        elif len(all_codes) > 1:
            children = [
                ConditionNode(
                    node_id=f"pos_{position_index}_c_{c}",
                    node_type=ConditionNodeType.QUALIFICATION_CODE,
                    value=c,
                )
                for c in sorted(all_codes)
            ]
            tree = ConditionNode(
                node_id=f"pos_{position_index}_any",
                node_type=ConditionNodeType.ANY_OF,
                children=children,
            ).to_dict()
            tree["programs"] = final_programs
            return sorted(all_codes), tree, False

        # No codes found
        tree = ConditionNode(
            node_id=f"pos_{position_index}_unres",
            node_type=ConditionNodeType.UNRESOLVED,
            value=raw_text,
            description=raw_text[:100],
        ).to_dict()
        return [], tree, True
