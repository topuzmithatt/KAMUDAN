"""Matching engine for evaluating suitability of job positions for user profiles."""

from __future__ import annotations

import datetime
import json
import logging
import re
from typing import Any

from kamudan.config import KPSS_YEAR_STRICT_MATCH
from kamudan.education_conditions import (
    ConditionEvaluation,
    ConditionNode,
    ConditionNodeType,
)
from kamudan.models import (
    FieldStatus,
    JobPosition,
    MatchingStatus,
    MatchResult,
    Profile,
)
from kamudan.repositories.qualification_repository import normalize_tr
from kamudan.scrapers.text_parser import (
    has_c_clause_2x_limit_check,
    has_c_clause_education,
    is_ranking_only_kpss,
)

logger = logging.getLogger(__name__)

EDUCATION_HIERARCHY: dict[str, int] = {
    "ortaogretim": 1,
    "onlisans": 2,
    "lisans": 3,
    "yuksek_lisans": 4,
    "doktora": 5,
}

LEVEL_LABELS: dict[str, str] = {
    "ortaogretim": "ortaöğretim",
    "onlisans": "ön lisans",
    "lisans": "lisans",
    "yuksek_lisans": "yüksek lisans",
    "doktora": "doktora",
}


def extract_wage_ceiling_multiplier(title: str | None) -> int | None:
    """Extract wage ceiling multiplier (e.g., 2 or 3 kat) from position title."""
    if not title:
        return None
    m = re.search(r"tavan[ıi]n[ıi]n\s*(\d+)\s*kat", title, re.IGNORECASE)
    if m:
        return int(m.group(1))
    m = re.search(r"(\d+)\s*kat[ıi]na\s*kadar", title, re.IGNORECASE)
    if m:
        return int(m.group(1))
    return None


def _handle_c_clause_candidate(
    has_c_clause_2x_limit: bool,
    wage_multiplier: int | None,
    uncertain_fields: list[str],
    conflicted_fields: list[str],
    evidence_notes: list[str],
) -> None:
    """Evaluate candidate outside clause (b) list against clause (c) and wage ceiling restrictions."""
    if has_c_clause_2x_limit and wage_multiplier == 3:
        conflicted_fields.append("education")
        evidence_notes.append("Bu pozisyon yalnızca (b) bendindeki bölüm mezunlarına açık (3 kat tavan).")
    elif has_c_clause_2x_limit and wage_multiplier == 2:
        uncertain_fields.append("education")
        evidence_notes.append("İlanın (c) bendi kapsamında olabilir (2 kat tavan); ilan metnini okuyun.")
    else:
        uncertain_fields.append("education")
        evidence_notes.append("İlanın (c) bendi kapsamında olabilir; ilan metnini okuyun.")


_YDS_LEVEL_SCORE_MAP = {
    "A": 90.0,
    "B": 80.0,
    "C": 70.0,
    "D": 60.0,
    "E": 50.0,
}

_DRIVER_LICENSE_B_IMPLIED = frozenset({"BE", "C", "CE", "C1", "C1E", "D", "DE", "D1", "D1E", "E"})
_KNOWN_LICENSE_CLASSES = frozenset({"A", "A1", "A2", "B", "BE", "C", "C1", "C1E", "CE", "D", "D1", "D1E", "DE", "E", "F", "G", "M"})


def extract_max_age_requirement(text: str) -> int | None:
    """Extract maximum age threshold (e.g. 35) from Turkish job condition text."""
    if not text:
        return None
    patterns = [
        r"(?:en\s+fazla|azami)\s+(\d{2})\s*yaş",
        r"(\d{2})\s*yaş(?:ını|indan|ından)\s*(?:doldurmamış|gün\s+almamış|bitirmemiş|aşmamış|büyük\s+olmamak)",
        r"(\d{2})\s*yaş\s*(?:sınırı|ve\s+altı|altında)",
    ]
    for pat in patterns:
        m = re.search(pat, text, re.IGNORECASE)
        if m:
            val = int(m.group(1))
            if 18 <= val <= 65:
                return val
    return None


def extract_yds_requirement(text: str) -> tuple[bool, float | None]:
    """Detect whether YDS/YÖKDİL/e-YDS is required and optional minimum score."""
    if not text:
        return False, None
    if not re.search(r"\b(?:YDS|YÖKDİL|e-?YDS|YOKDIL)\b", text, re.IGNORECASE):
        return False, None
    # Ignore explicit "YDS aranmaz / şartı yoktur"
    if re.search(r"\b(?:YDS|YÖKDİL|e-?YDS)\b[^.\n]{0,40}\b(?:aranmaz|aranmamaktadır|şartı\s+yoktur|gerekmemektedir)\b", text, re.IGNORECASE):
        return False, None

    # Numeric minimum score near YDS
    m_num = re.search(
        r"(?:YDS|YÖKDİL|e-?YDS|YOKDIL)[^.\n]{0,80}?(?:en\s+az\s+)?(\d{2,3})(?:[.,](\d+))?\s*(?:puan|ve\s+üzeri|üzerinde|puanından)?",
        text,
        re.IGNORECASE,
    )
    if m_num:
        raw_num = m_num.group(1) + (("." + m_num.group(2)) if m_num.group(2) else "")
        try:
            score = float(raw_num)
            if 30.0 <= score <= 100.0:
                return True, score
        except ValueError:
            pass

    # Letter grade (A/B/C/D/E düzeyi)
    m_lvl = re.search(
        r"(?:YDS|YÖKDİL|e-?YDS|YOKDIL)[^.\n]{0,80}?\(([A-E])\)|\b([A-E])\s*düzey(?:inde|i)\b",
        text,
        re.IGNORECASE,
    )
    if m_lvl:
        grade = (m_lvl.group(1) or m_lvl.group(2) or "").upper()
        if grade in _YDS_LEVEL_SCORE_MAP:
            return True, _YDS_LEVEL_SCORE_MAP[grade]

    return True, None


def extract_driver_license_requirement(title: str, text: str) -> tuple[bool, set[str]]:
    """Detect driver's license requirement and acceptable classes (e.g. {'B'}, {'D', 'E'})."""
    combined = f"{title or ''} {text or ''}"
    classes: set[str] = set()

    # Match phrases like "B sınıfı sürücü belgesi", "D veya E sınıfı ehliyet", "(B) sınıfı sürücü"
    for m in re.finditer(
        r"([A-Z0-9,\s/\(\)veya]+?)\s*sınıfı\s*(?:sürücü\s*belge|ehliyet)",
        combined,
        re.IGNORECASE,
    ):
        snippet = m.group(1)[-35:]
        for tok in re.findall(r"\b([A-GM][12]?E?)\b", snippet.upper()):
            if tok in _KNOWN_LICENSE_CLASSES:
                classes.add(tok)

    if classes:
        return True, classes

    if re.search(r"\b(?:sürücü\s+belge\w*|ehliyet\w*)\b", combined, re.IGNORECASE):
        if not re.search(r"(?:ehliyet|sürücü\s+belge\w*)\s+(?:aranmaz|gerekmez|şartı\s+yok)", combined, re.IGNORECASE):
            return True, set()

    if "şoför" in (title or "").lower() or "sofor" in (title or "").lower():
        return True, {"B"}

    return False, set()


_CERTIFICATE_LABELS: dict[str, str] = {
    "ozel_guvenlik_silahli": "Silahlı Özel Güvenlik Kimlik Kartı (5188)",
    "ozel_guvenlik_silahsiz": "Özel Güvenlik Kimlik Kartı (5188)",
    "meb_bilgisayar": "MEB Onaylı Bilgisayar / Daktilo Sertifikası",
    "src": "SRC / Psikoteknik Belgesi",
    "avukatlik_ruhsati": "Avukatlık Ruhsatnamesi",
}


def extract_gender_requirement(title: str, text: str) -> str | None:
    """Detect single-gender requirement ('erkek' or 'kadin') from title or condition text."""
    t = title or ""
    has_m_title = bool(re.search(r"(?:\(\s*erkek\s*\)|-\s*erkek\b|\berkek\s+aday)", t, re.IGNORECASE))
    has_f_title = bool(re.search(r"(?:\(\s*(?:kadın|bayan)\s*\)|-\s*(?:kadın|bayan)\b|\b(?:kadın|bayan)\s+aday)", t, re.IGNORECASE))
    if has_m_title and not has_f_title:
        return "erkek"
    if has_f_title and not has_m_title:
        return "kadin"

    txt = text or ""
    has_m_txt = bool(re.search(r"(?:cinsiyeti\s+erkek\s+olmak|erkek\s+adaylar\s+başvurabilir|yalnızca\s+erkek)", txt, re.IGNORECASE))
    has_f_txt = bool(re.search(r"(?:cinsiyeti\s+(?:kadın|bayan)\s+olmak|(?:kadın|bayan)\s+adaylar\s+başvurabilir|yalnızca\s+(?:kadın|bayan))", txt, re.IGNORECASE))
    if has_m_txt and not has_f_txt:
        return "erkek"
    if has_f_txt and not has_m_txt:
        return "kadin"
    return None


def extract_min_experience_years(text: str) -> int | None:
    """Extract minimum required work experience in years (e.g. 'en az 5 (beş) yıl tecrübe')."""
    if not text:
        return None
    matches = re.findall(
        r"en\s+az\s+(\d{1,2})\s*(?:\([^)]+\)\s*)?yıl\s*(?:mesleki\s*|alanında\s*|süre\s*ile\s*)?(?:tecrübe|deneyim|çalışmış|hizmet)",
        text,
        re.IGNORECASE,
    )
    vals = [int(x) for x in matches if 1 <= int(x) <= 20]
    return max(vals) if vals else None


def extract_shift_requirement(text: str) -> bool:
    """Detect shift / night / 7-24 duty requirement."""
    if not text:
        return False
    return bool(re.search(r"\b(?:vardiyalı|vardiya\s+sistem|nöbet\s+usulü|gece\s+çalış|7/24)\b", text, re.IGNORECASE))


def extract_travel_requirement(text: str) -> bool:
    """Detect travel / field / site duty requirement."""
    if not text:
        return False
    return bool(re.search(r"\b(?:seyahate?\s+ve\s+arazi\w*|seyahat\s+etmeye\s+engel|arazide\s+çalışma\w*|şantiye\w*)", text, re.IGNORECASE))


def extract_military_requirement(text: str) -> bool:
    """Detect military service clearance requirement."""
    if not text:
        return False
    return bool(re.search(r"askerlik(?:le|\s+ile)\s+ilişiği\s+bulunmamak|askerliğini\s+yapmış", text, re.IGNORECASE))


def extract_no_formal_student_requirement(text: str) -> bool:
    """Detect prohibition on currently enrolled formal university students."""
    if not text:
        return False
    return bool(re.search(r"örgün\s+öğretim\w*\s+devam\s+eden\s+öğrenci\s+olmamak|örgün\s+öğretim\s+öğrencisi\s+olarak\s+kaydı\s+bulunmamak", text, re.IGNORECASE))


def extract_height_weight_requirement(text: str) -> tuple[int | None, bool]:
    """Detect minimum height (cm) and KGG height-weight ratio rule (-13 / +15)."""
    if not text:
        return None, False
    min_h: int | None = None
    m_h = re.search(r"(?:boyunun|boy\s+uzunluğu|en\s+az)\s*(\d{3})\s*cm", text, re.IGNORECASE)
    if m_h:
        val = int(m_h.group(1))
        if 150 <= val <= 200:
            min_h = val
    has_ratio = bool(re.search(r"son\s+2\s+rakamı\s+ile\s+kilosu\s+arasında", text, re.IGNORECASE))
    return min_h, has_ratio


def extract_certificate_requirements(text: str) -> set[str]:
    """Detect specialized legal/professional certificates required in real DB postings."""
    if not text:
        return set()
    req: set[str] = set()
    if re.search(r"silahlı\s+özel\s+güvenlik", text, re.IGNORECASE):
        req.add("ozel_guvenlik_silahli")
    elif re.search(r"özel\s+güvenlik\s+görevlisi\s+kimlik|5188\s+sayılı\s+özel\s+güvenlik", text, re.IGNORECASE):
        req.add("ozel_guvenlik_silahsiz")
    if re.search(r"\b(?:SRC|psikoteknik)\b", text, re.IGNORECASE):
        req.add("src")
    if re.search(r"avukatlık\s+ruhsat", text, re.IGNORECASE):
        req.add("avukatlik_ruhsati")
    if re.search(r"MEB\s+onaylı\s+bilgisayar|bilgisayar\s+işletmen\w*\s+sertifika|daktilo\s+sertifika", text, re.IGNORECASE):
        req.add("meb_bilgisayar")
    return req


_SPECIAL_QUOTA_BOILERPLATE_RE = re.compile(
    r"(?:engelli\s+personel\s+istihdamına\s+ilişkin\s+hükümler\s+saklı\s+kalmak\s+kaydıyla"
    r"|engelli\s+salonu"
    r"|engelli\s+adaylar(?:ın|a)\s+(?:sınav|erişim|ek\s+süre|salon)"
    r"|engellilerde\s+(?:beden|egzersiz|spor))",
    re.IGNORECASE,
)


def extract_special_quota_requirement(
    title: str,
    full_text: str,
    adv_title: str = "",
) -> tuple[bool, bool]:
    """
    Detect whether a position is restricted to Disabled (Engelli/EKPSS) or
    Ex-Convict/TMY (Eski Hükümlü / TMY) special quotas.

    Checks `title` (position title) first so mixed postings like
    '7 ENGELLİ VE 6 ESKİ HÜKÜMLÜ İŞÇİ ALACAK' don't bleed across sub-positions;
    falls back to `adv_title`, then body text after stripping 657 DMK & exam boilerplate.
    """
    def _scan_title(raw_t: str) -> tuple[bool, bool]:
        tn = normalize_tr(raw_t or "")
        dis = bool(re.search(r"\b(?:engelli|ekpss)\b", tn))
        exc = bool(re.search(r"\b(?:eski\s+h[üu]k[üu]ml[üu]|tmy|ter[öo]rle\s+m[üu]cadelede\s+malul)\b", tn))
        return dis, exc

    pos_dis, pos_exc = _scan_title(title)
    if pos_dis or pos_exc:
        return pos_dis, pos_exc

    adv_dis, adv_exc = _scan_title(adv_title)
    if adv_dis or adv_exc:
        return adv_dis, adv_exc

    cleaned_body = _SPECIAL_QUOTA_BOILERPLATE_RE.sub(" ", normalize_tr(full_text or ""))
    body_disabled = bool(
        re.search(
            r"(?:\bekpss\b"
            r"|en\s+az\s+%\s*40\s*(?:ve\s+[üu]zeri\s*)?engelli"
            r"|engelli\s+(?:i[şs][çc]i|personel|memur|kadro\w*|kontenjan\w*)\s+al[ıi]m"
            r"|engelli\s+stat[üu]s[üu]nde"
            r"|engellilik\s+sa[ğg]l[ıi]k\s+kurulu\s+raporu"
            r"|engelli\s+raporuna\s+sahip)",
            cleaned_body,
        )
    )
    body_ex_convict = bool(
        re.search(
            r"(?:eski\s+h[üu]k[üu]ml[üu]\s+(?:i[şs][çc]i|personel|stat[üu]\w*|belge\w*|kontenjan\w*|olarak|al[ıi]m)"
            r"|eski\s+h[üu]k[üu]ml[üu]\s+veya\s+tmy"
            r"|ter[öo]rle\s+m[üu]cadelede\s+malul\s+say[ıi]lmayacak\s+[şs]ekilde\s+yaralan)",
            cleaned_body,
        )
    )
    return body_disabled, body_ex_convict


def extract_aviation_pilot_requirement(title: str, full_text: str) -> bool:
    """
    Detect explicit civil aviation pilot license / flight-hour requirements from posting text.
    Never triggers on title alone so synthetic title-only fixtures remain unaffected.
    """
    body = normalize_tr(full_text or "")
    if not body:
        return False
    return bool(
        re.search(
            r"(?:pilotluk\s+lisans"
            r"|(?:ticari|havayolu\s+nakliye|hususi)\s+pilot\w*\s+lisans"
            r"|\b(?:atpl|cpl)\b"
            r"|u[çc]u[şs]\s+saati\s+(?:en\s+az|minimum|asgari)"
            r"|minimum\s+\d+\s+saat\s+u[çc]ak\s+u[çc]u[şs])",
            body,
        )
    )


def _collect_position_clause_text(position: JobPosition, gen_conds: dict[str, Any]) -> str:
    """Collect cleaned text fields from a position for deterministic clause inspection."""
    parts: list[str] = []
    adv_title = getattr(position, "advertisement_title", None)
    if adv_title:
        parts.append(str(adv_title))
    if isinstance(gen_conds, dict) and gen_conds.get("raw_cleaned_text"):
        parts.append(str(gen_conds["raw_cleaned_text"]))
    elif position.general_conditions and not gen_conds:
        # Raw non-JSON general_conditions text provided directly on JobPosition
        parts.append(str(position.general_conditions))
    for item in getattr(position, "uncontrolled_conditions", None) or []:
        if isinstance(item, str) and item.strip():
            parts.append(item)
        elif hasattr(item, "raw_text") and getattr(item, "raw_text", None):
            parts.append(str(item.raw_text))
    return " ".join(parts)


def _is_ranking_only_position(position: JobPosition, gen_conds: dict[str, Any]) -> bool:
    """Determine purely from parsed flags or announcement text if KPSS is ranking-only."""
    if gen_conds.get("kpss_is_ranking_only", False) or getattr(position, "kpss_is_ranking_only", False):
        return True
    return is_ranking_only_kpss(_collect_position_clause_text(position, gen_conds))


def _has_c_clause_position(position: JobPosition, gen_conds: dict[str, Any]) -> bool:
    """Determine purely from parsed flags or announcement text if broad clause (c) applies."""
    if gen_conds.get("has_c_clause", False) or getattr(position, "has_c_clause", False):
        return True
    return has_c_clause_education(_collect_position_clause_text(position, gen_conds))


def _has_c_clause_2x_limit_position(position: JobPosition, gen_conds: dict[str, Any]) -> bool:
    """Determine purely from parsed flags or announcement text if clause (c) is limited to 2x ceiling."""
    if gen_conds.get("has_c_clause_2x_limit", False) or getattr(position, "has_c_clause_2x_limit", False):
        return True
    return has_c_clause_2x_limit_check(_collect_position_clause_text(position, gen_conds))


class MatchingEngine:
    """Evaluates suitability of job positions for a user profile based on strict specification rules."""

    def __init__(self, kpss_strict_year_match: bool | None = None) -> None:
        self.kpss_strict_year_match = (
            kpss_strict_year_match if kpss_strict_year_match is not None else KPSS_YEAR_STRICT_MATCH
        )

    def match(self, profile: Profile, position: JobPosition) -> MatchResult:
        """Alias for evaluate_position."""
        return self.evaluate_position(profile, position)

    def evaluate_position(self, profile: Profile, position: JobPosition) -> MatchResult:
        """
        Evaluate a single job position against a user profile.
        Returns typed MatchResult with status, field breakdowns, and user summary.
        """
        matched_fields: list[str] = []
        conflicted_fields: list[str] = []
        uncertain_fields: list[str] = []
        evidence_notes: list[str] = []
        is_general_quota_disallowed: bool = False

        # Parse general conditions from JSON
        gen_conds: dict[str, Any] = {}
        if position.general_conditions:
            try:
                gen_conds = json.loads(position.general_conditions)
            except (json.JSONDecodeError, TypeError) as exc:
                logger.warning("general_conditions parse hatası: %s", type(exc).__name__)
                gen_conds = {}

        uncontrolled_conditions = list(
            getattr(position, "uncontrolled_conditions", None)
            or gen_conds.get("uncontrolled_conditions")
            or []
        )

        # Detect ranking-only KPSS announcements purely from parsed flags / text
        ranking_desc = "Sıralama puanı: KPSS P3 %70 + YDS %30 (KPSS yoksa 70 sayılır)"
        is_ranking_only = _is_ranking_only_position(position, gen_conds)
        if is_ranking_only:
            if ranking_desc not in uncontrolled_conditions:
                uncontrolled_conditions.insert(0, ranking_desc)
            if hasattr(position, "uncontrolled_conditions") and position.uncontrolled_conditions is not None:
                if ranking_desc not in position.uncontrolled_conditions:
                    position.uncontrolled_conditions.insert(0, ranking_desc)

        # ---------------- 1. Education Level & Program Evaluation ----------------
        self._evaluate_education(
            profile=profile,
            position=position,
            gen_conds=gen_conds,
            matched_fields=matched_fields,
            conflicted_fields=conflicted_fields,
            uncertain_fields=uncertain_fields,
            evidence_notes=evidence_notes,
        )

        # ---------------- 2. allow_general Check ----------------
        # 2001, 3001, 4001 are general qualification codes ("herhangi bir ... mezunu olmak")
        general_codes = {"2001", "3001", "4001"}
        pos_codes_set = set(position.qualification_codes or [])
        if not profile.allow_general and (pos_codes_set & general_codes):
            is_general_quota_disallowed = True
            conflicted_fields.append("allow_general")
            evidence_notes.append("Genel ilan tercihi: gizli")

        # ---------------- 3. KPSS Evaluation ----------------
        self._evaluate_kpss(
            profile=profile,
            position=position,
            gen_conds=gen_conds,
            matched_fields=matched_fields,
            conflicted_fields=conflicted_fields,
            uncertain_fields=uncertain_fields,
            evidence_notes=evidence_notes,
        )

        # ---------------- 4. City Evaluation ----------------
        self._evaluate_city(
            profile=profile,
            position=position,
            matched_fields=matched_fields,
            conflicted_fields=conflicted_fields,
            uncertain_fields=uncertain_fields,
            evidence_notes=evidence_notes,
        )

        # ---------------- 4b. Optional Extra Profile Fields (Age / YDS / Driver License) ----------------
        near_miss_candidates: list[str] = []
        self._evaluate_extra_requirements(
            profile=profile,
            position=position,
            gen_conds=gen_conds,
            uncontrolled_conditions=uncontrolled_conditions,
            matched_fields=matched_fields,
            conflicted_fields=conflicted_fields,
            evidence_notes=evidence_notes,
            near_miss_candidates=near_miss_candidates,
        )

        # ---------------- 5. Overall Status Decision ----------------
        status = self._decide_overall_status(
            position=position,
            conflicted_fields=conflicted_fields,
            uncertain_fields=uncertain_fields,
            matched_fields=matched_fields,
        )

        # ---------------- 5b. Near-miss ("... olsaydı başvurabilirdin") ----------------
        near_miss_reasons = self._build_near_miss_reasons(
            profile=profile,
            position=position,
            status=status,
            conflicted_fields=conflicted_fields,
            uncertain_fields=uncertain_fields,
            near_miss_candidates=near_miss_candidates,
        )

        # ---------------- 6. User Explanation ("Kesinlikle uygun" ASLA yazılmayacak) ----------------
        explanation = self._build_explanation(
            status=status,
            matched_fields=matched_fields,
            conflicted_fields=conflicted_fields,
            uncertain_fields=uncertain_fields,
            uncontrolled_conditions=uncontrolled_conditions,
            is_general_quota_disallowed=is_general_quota_disallowed,
            evidence_notes=evidence_notes,
        )

        return MatchResult(
            status=status,
            position_title=position.title,
            matched_fields=matched_fields,
            conflicted_fields=conflicted_fields,
            unverified_fields=uncertain_fields,
            uncontrolled_conditions=uncontrolled_conditions,
            explanation=explanation,
            is_general_quota_disallowed=is_general_quota_disallowed,
            evidence_notes=evidence_notes,
            near_miss_reasons=near_miss_reasons,
        )

    def _evaluate_education(
        self,
        profile: Profile,
        position: JobPosition,
        gen_conds: dict[str, Any],
        matched_fields: list[str],
        conflicted_fields: list[str],
        uncertain_fields: list[str],
        evidence_notes: list[str],
    ) -> None:
        user_level = profile.education_level
        pos_level = position.education_level
        no_higher_education = (
            getattr(position, "prohibit_higher_education", False)
            or gen_conds.get("no_higher_education", False)
        )

        # Check "Yükseköğretim mezunu olmamak" condition
        higher_education_levels = {"onlisans", "lisans", "yuksek_lisans", "doktora"}
        if no_higher_education and user_level in higher_education_levels:
            conflicted_fields.append("no_higher_education")
            evidence_notes.append("İlanda yükseköğretim mezunu olmama şartı var; kullanıcı yükseköğretim mezunu.")
            return

        has_c_clause: bool = _has_c_clause_position(position, gen_conds)
        has_c_clause_2x_limit: bool = _has_c_clause_2x_limit_position(position, gen_conds)
        pos_title_full = f"{getattr(position, 'advertisement_title', '')} {getattr(position, 'title', '')}"
        wage_multiplier = extract_wage_ceiling_multiplier(pos_title_full)

        # Education level check (supports multi-level accepted_education_levels in general_conditions)
        accepted_levels = gen_conds.get("accepted_education_levels") or []
        level_matched = (not pos_level) or (user_level == pos_level) or (user_level in accepted_levels)
        if not level_matched:
            user_rank = EDUCATION_HIERARCHY.get(user_level, 0)
            pos_rank = EDUCATION_HIERARCHY.get(pos_level, 0)
            if user_rank < pos_rank:
                conflicted_fields.append("education_level")
                pos_lbl = LEVEL_LABELS.get(pos_level, pos_level)
                user_lbl = LEVEL_LABELS.get(user_level, user_level)
                evidence_notes.append(f"İlan {pos_lbl} düzeyi istiyor, profiliniz {user_lbl}")
                return
            else:
                uncertain_fields.append("education_level")
                evidence_notes.append(f"Düzey farkı: İlan '{pos_level}', kullanıcı '{user_level}' (Üst öğrenim belirsiz).")
                return

        # EK 4b & Aşama 8.1: Program name exact match & elimination check for multi-program / unresolved positions
        pos_programs = self._extract_position_programs(position)

        # External regulation/table reference (only when no concrete inline/title program list exists):
        # never eliminate level-matching candidates; mark cautiously as BELİRSİZ.
        if (
            not pos_programs
            and isinstance(position.education_condition_tree, dict)
            and position.education_condition_tree.get("is_external_reference")
        ):
            uncertain_fields.append("education")
            evidence_notes.append("Öğrenim şartı dış yönetmelik veya ek tablo atfı içeriyor; ilan metnini okuyun.")
            return

        is_multi_named_or_unresolved = getattr(position, "is_education_unresolved", False) or len(pos_programs) > 1
        if is_multi_named_or_unresolved and pos_programs:
            user_programs = [p.program_name for p in profile.programs if p.program_name]
            matched_u_prog = None
            has_partial = False

            for u_prog in user_programs:
                is_exact, is_part = self._check_program_overlap(u_prog, pos_programs)
                if is_exact:
                    matched_u_prog = u_prog
                    break
                if is_part:
                    has_partial = True

            if matched_u_prog:
                matched_fields.append("education")
                evidence_notes.append(f"program adı eşleşti: {matched_u_prog}")
                return

            if user_programs:
                user_non_general_codes = {
                    str(c.code).strip()
                    for c in (profile.qualification_codes or [])
                    if str(c.code).strip()
                } - {"2001", "3001", "4001"}
                allow_partial_uncertain = (
                    getattr(position, "is_education_unresolved", False)
                    or not position.qualification_codes
                    or not user_non_general_codes
                )
                if has_partial and allow_partial_uncertain:
                    uncertain_fields.append("education")
                    evidence_notes.append("Program adı ilandaki program listesiyle kısmen örtüşüyor (Belirsiz).")
                    return
                else:
                    if isinstance(position.education_condition_tree, dict) and position.education_condition_tree.get("has_broad_umbrella"):
                        uncertain_fields.append("education")
                        evidence_notes.append("Öğrenim şartı geniş disiplin/fakülte ifadesi içeriyor; ilan metnini okuyun.")
                        return
                    if user_level == "lisans" and has_c_clause:
                        _handle_c_clause_candidate(
                            has_c_clause_2x_limit=has_c_clause_2x_limit,
                            wage_multiplier=wage_multiplier,
                            uncertain_fields=uncertain_fields,
                            conflicted_fields=conflicted_fields,
                            evidence_notes=evidence_notes,
                        )
                        return
                    conflicted_fields.append("education")
                    evidence_notes.append("Bölümünüz ilandaki program listesinde yok.")
                    return
            else:
                uncertain_fields.append("education_code")
                evidence_notes.append("Kullanıcı profilinde onaylanmış nitelik kodu veya program adı bulunmuyor.")
                return

        if getattr(position, "is_education_unresolved", False):
            uncertain_fields.append("education")
            unres_progs = self._extract_unresolved_programs(position)
            if unres_progs:
                sample = ", ".join(unres_progs[:3])
                evidence_notes.append(f"İlan program listesi nitelik tablosuyla eşleştirilemedi (örn: {sample})")
            else:
                evidence_notes.append("Pozisyon eğitim şartı çözümlenememiştir.")
            return

        # User has no confirmed qualification codes (e.g. skip code, master's/doctorate without codes)
        user_codes = profile.all_codes
        if not user_codes:
            uncertain_fields.append("education_code")
            evidence_notes.append("Kullanıcı profilinde onaylanmış nitelik kodu bulunmuyor.")
            return

        # Evaluate condition tree if present
        if position.education_condition_tree:
            try:
                tree_node = ConditionNode.from_dict(position.education_condition_tree)
                eval_res = tree_node.evaluate(user_codes=user_codes, user_level=user_level)
                if eval_res == ConditionEvaluation.SATISFIED:
                    matched_fields.append("education")
                    evidence_notes.append("Eğitim koşul ağacı sağlandı.")
                elif eval_res == ConditionEvaluation.UNCERTAIN:
                    uncertain_fields.append("education")
                    unres_progs = self._extract_unresolved_programs(position)
                    if unres_progs:
                        sample = ", ".join(unres_progs[:3])
                        evidence_notes.append(f"İlan program listesi nitelik tablosuyla eşleştirilemedi (örn: {sample})")
                    else:
                        evidence_notes.append("Eğitim koşul ağacında belirsiz dallar var.")
                else:
                    # eval_res == ConditionEvaluation.NOT_SATISFIED
                    # If user is Düz Lise (high_school_type == "duz"), they can never satisfy a specific vocational field
                    if user_level == "ortaogretim" and getattr(profile, "high_school_type", None) == "duz" and "2001" not in (position.qualification_codes or []):
                        conflicted_fields.append("education")
                        evidence_notes.append("Düz lise mezuniyeti alan/dal şartını karşılamamaktadır.")
                        return

                    # If position has partially resolved codes, unverified codes, or tree has UNRESOLVED
                    if (
                        tree_node.has_unresolved_nodes()
                        or getattr(position, "is_education_unresolved", False)
                        or position.field_statuses.get("education_code")
                        in (FieldStatus.IN_SOURCE_UNPARSED.value, FieldStatus.UNCERTAIN.value)
                    ):
                        uncertain_fields.append("education")
                        unres_progs = self._extract_unresolved_programs(position)
                        if unres_progs:
                            sample = ", ".join(unres_progs[:3])
                            evidence_notes.append(f"İlan program listesi nitelik tablosuyla eşleştirilemedi (örn: {sample})")
                        else:
                            evidence_notes.append("Pozisyon kodları tam çözülmediği için kod uyuşmazlığı belirsiz kabul edildi.")
                    else:
                        if user_level == "lisans" and has_c_clause:
                            _handle_c_clause_candidate(
                                has_c_clause_2x_limit=has_c_clause_2x_limit,
                                wage_multiplier=wage_multiplier,
                                uncertain_fields=uncertain_fields,
                                conflicted_fields=conflicted_fields,
                                evidence_notes=evidence_notes,
                            )
                            return
                        conflicted_fields.append("education")
                        evidence_notes.append("Eğitim koşul ağacı sağlanmadı.")
                return
            except Exception as exc:
                logger.error("Condition tree evaluation error: %s", type(exc).__name__)
                uncertain_fields.append("education")
                return

        # Fallback to position.qualification_codes
        pos_codes = position.qualification_codes
        if not pos_codes or getattr(position, "is_education_unresolved", False):
            if user_level == "ortaogretim" and getattr(profile, "high_school_type", None) == "duz":
                conflicted_fields.append("education")
                evidence_notes.append("Düz lise mezuniyeti alan/dal şartını karşılamamaktadır.")
                return
            uncertain_fields.append("education")
            unres_progs = self._extract_unresolved_programs(position)
            if unres_progs:
                sample = ", ".join(unres_progs[:3])
                evidence_notes.append(f"İlan program listesi nitelik tablosuyla eşleştirilemedi (örn: {sample})")
            else:
                evidence_notes.append("Pozisyon için nitelik kodu metinden çözülemedi.")
            return

        # Check ANY_OF match with position codes
        # 2001 matches ortaogretim, 3001 matches onlisans, 4001 matches lisans (if allow_general is True)
        matches = False
        for c in pos_codes:
            if c in user_codes:
                matches = True
                break
            if profile.allow_general:
                if c == "2001" and user_level == "ortaogretim":
                    matches = True
                    break
                if c == "3001" and user_level == "onlisans":
                    matches = True
                    break
                if c == "4001" and user_level == "lisans":
                    matches = True
                    break

        if matches:
            matched_fields.append("education")
            evidence_notes.append("Nitelik kodu eşleşti.")
        else:
            if user_level == "ortaogretim" and getattr(profile, "high_school_type", None) == "duz" and "2001" not in pos_codes:
                conflicted_fields.append("education")
                evidence_notes.append("Düz lise mezuniyeti alan/dal şartını karşılamamaktadır.")
            elif (
                getattr(position, "is_education_unresolved", False)
                or position.field_statuses.get("education_code")
                in (FieldStatus.IN_SOURCE_UNPARSED.value, FieldStatus.UNCERTAIN.value)
            ):
                uncertain_fields.append("education")
                evidence_notes.append("Pozisyon kodları tam çözülmediği için uyuşmazlık belirsiz sayıldı.")
            elif user_level == "lisans" and has_c_clause:
                _handle_c_clause_candidate(
                    has_c_clause_2x_limit=has_c_clause_2x_limit,
                    wage_multiplier=wage_multiplier,
                    uncertain_fields=uncertain_fields,
                    conflicted_fields=conflicted_fields,
                    evidence_notes=evidence_notes,
                )
            else:
                conflicted_fields.append("education")
                evidence_notes.append(f"Nitelik kodları uyuşmuyor (İlan: {pos_codes}, Profil: {list(user_codes)}).")

    def _evaluate_kpss(
        self,
        profile: Profile,
        position: JobPosition,
        gen_conds: dict[str, Any],
        matched_fields: list[str],
        conflicted_fields: list[str],
        uncertain_fields: list[str],
        evidence_notes: list[str],
    ) -> None:
        # Check if job requires KPSS
        if not getattr(position, "kpss_required", True) or (
            position.kpss_type is None
            and position.kpss_year is None
            and not gen_conds.get("kpss_years")
            and position.kpss_min_score is None
        ):
            evidence_notes.append("İlanda KPSS şartı aranmamaktadır (KPSS: aranmıyor).")
            return

        pos_year = position.kpss_year
        pos_type = position.kpss_type.upper() if position.kpss_type else None
        pos_min_score = position.kpss_min_score

        allowed_years: list[int] = gen_conds.get("kpss_years") or ([pos_year] if pos_year else [])
        allowed_types: list[str] = [t.upper() for t in (gen_conds.get("kpss_types") or ([pos_type] if pos_type else []))]
        has_weighted_formula: bool = gen_conds.get("has_weighted_kpss_formula", False)
        is_ranking_only: bool = _is_ranking_only_position(position, gen_conds)

        if is_ranking_only:
            matched_fields.append("kpss")
            evidence_notes.append("KPSS sıralama için kullanılmaktadır; başvuru şartı değildir (KPSS yoksa 70 sayılır).")
            return

        # Check user's KPSS records
        if not profile.kpss_records:
            uncertain_fields.append("kpss")
            evidence_notes.append("KPSS kaydınız yok, /profil veya /durum ile ekleyin.")
            return

        # Look for matching record: ANY user record matching ANY accepted (year, type)
        matching_records = []
        has_type_null_record = False

        for rec in profile.kpss_records:
            # Year check
            if allowed_years:
                year_ok = (rec.kpss_year in allowed_years) if self.kpss_strict_year_match else (rec.kpss_year >= min(allowed_years))
            else:
                year_ok = True
            if not year_ok:
                continue

            # Type check
            if rec.kpss_type is None or not str(rec.kpss_type).strip():
                has_type_null_record = True
                continue

            rec_type = rec.kpss_type.upper()
            if not allowed_types or rec_type in allowed_types:
                matching_records.append(rec)

        if not matching_records:
            has_any_type_null = any(rec.kpss_type is None or not str(rec.kpss_type).strip() for rec in profile.kpss_records)
            if has_type_null_record or has_any_type_null:
                # User has an exam record with empty/null type -> UNCERTAIN
                uncertain_fields.append("kpss")
                evidence_notes.append("KPSS puan türünüz kayıtlı değil, /durum ile ekleyin.")
            else:
                # Has records, but none match (year, type) -> INCOMPATIBLE
                years_str = " veya ".join(str(y) for y in sorted(allowed_years)) if allowed_years else ""
                types_str = ", ".join(allowed_types) if allowed_types else ""
                req_str = f"{years_str} {types_str}".strip()
                user_records_list = [f"{r.kpss_year} {r.kpss_type}" for r in profile.kpss_records if r.kpss_type]
                user_str = ", ".join(user_records_list) if user_records_list else ", ".join(str(r.kpss_year) for r in profile.kpss_records)
                conflicted_fields.append("kpss")
                evidence_notes.append(f"İlan {req_str} istiyor, kaydınız {user_str}.")
            return

        # We have matching record(s) for (year, type)
        # Check weighted formula rule (Rule 2c)
        if has_weighted_formula:
            uncertain_fields.append("kpss")
            evidence_notes.append("İlanda bileşik/ağırlıklı puan formülü uygulanmaktadır, puan formülü kontrol edilemedi (Belirsiz).")
            return

        best_rec = max(matching_records, key=lambda r: r.kpss_score if r.kpss_score is not None else -1)
        if pos_min_score is not None:
            if best_rec.kpss_score is None:
                uncertain_fields.append("kpss_score")
                evidence_notes.append(f"İlan en az {pos_min_score} puan istiyor, ancak KPSS puanı girilmemiş (Belirsiz).")
            elif best_rec.kpss_score < pos_min_score:
                conflicted_fields.append("kpss_score")
                evidence_notes.append("KPSS puanınız ilanın aradığı en az puanın altında.")
            else:
                matched_fields.append("kpss")
                evidence_notes.append(f"KPSS puanı ve türü sağlandı ({best_rec.kpss_year} {best_rec.kpss_type}: {best_rec.kpss_score} >= {pos_min_score}).")
        else:
            matched_fields.append("kpss")
            evidence_notes.append(f"KPSS yıl ve türü sağlandı ({best_rec.kpss_year} {best_rec.kpss_type}).")

    def _evaluate_city(
        self,
        profile: Profile,
        position: JobPosition,
        matched_fields: list[str],
        conflicted_fields: list[str],
        uncertain_fields: list[str],
        evidence_notes: list[str],
    ) -> None:
        if profile.has_all_cities:
            matched_fields.append("city")
            evidence_notes.append("Kullanıcı tüm illeri tercih etmiştir.")
            return

        if not position.city or not position.city.strip():
            uncertain_fields.append("city")
            evidence_notes.append("İlanda il bilgisi belirtilmemiştir (Belirsiz).")
            return

        # Nationwide postings ("Türkiye Geneli", "81 İl", "Merkez ve Taşra") satisfy any province preference
        pos_city_norm = normalize_tr(position.city)
        if any(k in pos_city_norm for k in ("türkiye geneli", "81 il", "merkez ve taşra", "tümü")):
            matched_fields.append("city")
            evidence_notes.append(f"İlan ülke genelini kapsamaktadır ({position.city}).")
            return

        # Parse position cities (e.g., "ANKARA, İZMİR", "EYYÜBİYE", "BAKANLIK MERKEZ TEŞKİLATI")
        pos_cities = [normalize_tr(c.strip()) for c in position.city.split(",") if c.strip()]
        try:
            from kamudan.services.location_resolver import get_location_resolver
            for resolved_prov in get_location_resolver().extract_provinces_from_city_text(position.city):
                rp_norm = normalize_tr(resolved_prov)
                if rp_norm not in pos_cities:
                    pos_cities.append(rp_norm)
        except Exception:
            pass
        user_cities = [normalize_tr(c) for c in profile.city_names]

        # Check intersection
        matched_city_list = [c for c in pos_cities if c in user_cities]
        if matched_city_list:
            matched_fields.append("city")
            evidence_notes.append(f"Şehir tercihi eşleşti ({', '.join(matched_city_list)}).")
        else:
            conflicted_fields.append("city")
            evidence_notes.append(f"Şehir tercihi uyuşmuyor (İlan: {position.city}, Profil: {', '.join(profile.city_names)}).")

    def _decide_overall_status(
        self,
        position: JobPosition,
        conflicted_fields: list[str],
        uncertain_fields: list[str],
        matched_fields: list[str],
    ) -> MatchingStatus:
        # Rule: "herhangi bir alan UYUMSUZ ise UYUMSUZ"
        if conflicted_fields:
            return MatchingStatus.UYUMSUZ

        # Rule: "Kaynak metni kanıtı yetersiz veya çelişkili ise İNCELEME GEREKLİ"
        if position.field_statuses.get("education") == FieldStatus.IN_SOURCE_UNPARSED.value and not position.qualification_codes:
            return MatchingStatus.INCELEME_GEREKLI

        # Rule: "Aksi halde herhangi bir kritik alan (eğitim, KPSS) BELİRSİZ ise BELİRSİZ"
        critical_fields = {"education", "education_level", "education_code", "kpss", "kpss_score"}
        if any(f in critical_fields for f in uncertain_fields):
            return MatchingStatus.BELIRSIZ

        # Rule: "Tüm kritik alanlar EŞLEŞİR ise EŞLEŞİYOR"
        return MatchingStatus.ESLESIYOR

    def _extract_unresolved_programs(self, position: JobPosition) -> list[str]:
        """Extract unresolved program names from position education condition tree or position."""
        tree = position.education_condition_tree
        if not tree:
            return []
        if isinstance(tree, str):
            try:
                tree = json.loads(tree)
            except (json.JSONDecodeError, TypeError):
                return []
        if not isinstance(tree, dict):
            return []

        unres: list[str] = []
        def walk(node: Any) -> None:
            if not isinstance(node, dict):
                return
            if node.get("node_type") == "UNRESOLVED":
                val = node.get("value")
                if isinstance(val, list):
                    unres.extend(v.strip() for v in val if isinstance(v, str) and v.strip())
                elif isinstance(val, str) and val.strip():
                    unres.append(val.strip())
            for ch in node.get("children", []):
                walk(ch)

        walk(tree)
        if not unres and tree.get("programs"):
            unres.extend(p.strip() for p in tree["programs"] if isinstance(p, str) and p.strip())
        return unres

    def _extract_position_programs(self, position: JobPosition) -> list[str]:
        """Extract candidate or resolved program names from position education condition tree."""
        tree = position.education_condition_tree
        if not tree:
            return []
        if isinstance(tree, str):
            try:
                tree = json.loads(tree)
            except (json.JSONDecodeError, TypeError) as exc:
                logger.warning("education_condition_tree parse hatası: %s", type(exc).__name__)
                return []
        if not isinstance(tree, dict):
            return []

        progs: list[str] = []
        if "programs" in tree and isinstance(tree["programs"], list):
            progs.extend(tree["programs"])
        elif "value" in tree and isinstance(tree["value"], list):
            progs.extend(tree["value"])
        elif "children" in tree and isinstance(tree["children"], list):
            for child in tree["children"]:
                if isinstance(child, dict):
                    if "programs" in child and isinstance(child["programs"], list):
                        progs.extend(child["programs"])
                    elif "value" in child and isinstance(child["value"], list):
                        progs.extend(child["value"])

        return [p for p in progs if isinstance(p, str) and p.strip()]

    @staticmethod
    def _check_program_overlap(user_prog: str, pos_progs: list[str]) -> tuple[bool, bool]:
        """
        Check exact match and partial overlap between a user program name and position program list.
        Returns: (is_exact_match, is_partial_overlap)
        """
        stop_words = {
            "ve", "veya", "ile", "birinden", "biri",
            "programi", "programlari", "programı", "programları",
            "bolumu", "bolumleri", "bölümü", "bölümleri",
            "fakultesi", "fakültesi", "anabilim", "dali", "dalı",
            "muhendisligi", "muhendislik", "mühendisliği", "mühendislik",
            "ogretmenligi", "ogretmenlik", "öğretmenliği", "öğretmenlik",
            "teknolojisi", "teknolojileri", "destekli",
        }
        def _canon(s: str) -> str:
            folded = s.replace("â", "a").replace("î", "i").replace("û", "u")
            return re.sub(r"[\s\-\u2010\u2011\u2012\u2013\u2014\u2015]+", " ", folded).strip()

        norm_u = normalize_tr(user_prog)
        if not norm_u:
            return False, False
        canon_u = _canon(norm_u)

        # Exact match check (circumflex- and hyphen/space-insensitive)
        for p in pos_progs:
            if canon_u == _canon(normalize_tr(p)):
                return True, True

        # Tokenize user program
        u_tokens = [t for t in re.split(r"[\s_/,\.\"\u2010\u2011\u2012\u2013\u2014\u2015\-']+", norm_u) if t and t not in stop_words]
        if not u_tokens:
            return False, False

        for p in pos_progs:
            norm_p = normalize_tr(p)
            cmp_u = norm_u
            cmp_p = norm_p
            if "bilgisayar destekli" in cmp_p and "destekli" not in cmp_u:
                cmp_p = cmp_p.replace("bilgisayar destekli", " ")
            if "bilgisayar destekli" in cmp_u and "destekli" not in cmp_p:
                cmp_u = cmp_u.replace("bilgisayar destekli", " ")
            cur_u_tokens = [
                t
                for t in re.split(r"[\s_/,\.\"\u2010\u2011\u2012\u2013\u2014\u2015\-']+", cmp_u)
                if t and t not in stop_words
            ]
            p_tokens = [
                t
                for t in re.split(r"[\s_/,\.\"\u2010\u2011\u2012\u2013\u2014\u2015\-']+", cmp_p)
                if t and t not in stop_words
            ]
            for ut in cur_u_tokens:
                for pt in p_tokens:
                    if ut == pt:
                        return False, True
                    # Check prefix/stem overlap with length threshold for morphological inflection
                    short, long = (ut, pt) if len(ut) <= len(pt) else (pt, ut)
                    if len(short) >= 5 and long.startswith(short) and len(long) - len(short) <= 4:
                        # Exclude spurious non-stem substrings (e.g. 'bilgi' vs 'bilgisayar')
                        if short == "bilgi" and long.startswith("bilgisayar"):
                            continue
                        return False, True

        return False, False

    def _evaluate_extra_requirements(
        self,
        profile: Profile,
        position: JobPosition,
        gen_conds: dict[str, Any],
        uncontrolled_conditions: list[Any],
        matched_fields: list[str],
        conflicted_fields: list[str],
        evidence_notes: list[str],
        near_miss_candidates: list[str],
    ) -> None:
        """Evaluate optional profile fields (Age, YDS, License, Gender, Experience, Shift, Travel, Military, Student, Height/Weight, Certificates)."""
        clause_text = _collect_position_clause_text(position, gen_conds)
        extra_chunks = [clause_text]
        for uc in uncontrolled_conditions:
            if isinstance(uc, str):
                extra_chunks.append(uc)
            elif hasattr(uc, "raw_text") and uc.raw_text:
                extra_chunks.append(str(uc.raw_text))
        full_text = " ".join(c for c in extra_chunks if c)
        adv_title = str(getattr(position, "advertisement_title", "") or "").strip()
        pos_title = str(position.title or "").strip()
        full_title = f"{adv_title} {pos_title}".strip()

        # 0. Special Quotas (Disabled / Ex-Convict / TMY) — evaluated ALWAYS (defaults False)
        req_disabled, req_ex_convict = extract_special_quota_requirement(
            pos_title, full_text, adv_title=adv_title
        )
        if req_disabled:
            if not bool(getattr(profile, "is_disabled", False)):
                conflicted_fields.append("disabled_quota")
                evidence_notes.append("Bu pozisyon yalnızca engelli kontenjanına açıktır.")
            else:
                matched_fields.append("disabled_quota")
        if req_ex_convict:
            if not bool(getattr(profile, "is_ex_convict", False)):
                conflicted_fields.append("ex_convict_quota")
                evidence_notes.append("Bu pozisyon yalnızca eski hükümlü / TMY kontenjanına açıktır.")
            else:
                matched_fields.append("ex_convict_quota")

        # 0b. Aviation Pilot License requirement (evaluated unconditionally from body text)
        if extract_aviation_pilot_requirement(pos_title, full_text):
            prog_blob = " ".join(normalize_tr(p.program_name) for p in (profile.programs or []) if p.program_name)
            user_certs = set(getattr(profile, "certificates", None) or [])
            has_pilot = any(k in prog_blob for k in ("pilot", "havacılık", "havacilik")) or ("pilot" in user_certs)
            if not has_pilot:
                conflicted_fields.append("pilot_license")
                evidence_notes.append("Bu pozisyon sivil havacılık pilotluk lisansı / uçuş saati şartı aramaktadır.")
            else:
                matched_fields.append("pilot_license")

        has_any_extra = any(
            getattr(profile, f, None) is not None
            for f in (
                "birth_year",
                "has_yds",
                "driver_licenses",
                "gender",
                "experience_years",
                "accepts_shift",
                "accepts_travel",
                "military_status",
                "is_formal_student",
                "height_cm",
                "weight_kg",
                "certificates",
            )
        )
        if not has_any_extra:
            return

        # 1. Age requirement
        if profile.birth_year is not None:
            max_age = extract_max_age_requirement(full_text)
            if max_age is not None:
                user_age = datetime.date.today().year - int(profile.birth_year)
                if user_age > max_age:
                    conflicted_fields.append("age")
                    evidence_notes.append(f"İlan en fazla {max_age} yaş şartı arıyor (profil yaşı: {user_age}).")
                    near_miss_candidates.append(f"En fazla {max_age} yaş şartını sağlasaydınız başvurabilirdiniz")
                else:
                    matched_fields.append("age")

        # 2. YDS / YÖKDİL requirement
        if profile.has_yds is not None:
            req_yds, min_yds = extract_yds_requirement(full_text)
            if req_yds:
                if profile.has_yds is False:
                    conflicted_fields.append("yds")
                    if min_yds is not None:
                        evidence_notes.append(f"İlan YDS/YÖKDİL en az {min_yds:.0f} puan istiyor, profilinizde YDS yok.")
                        near_miss_candidates.append(
                            f"YDS/YÖKDİL en az {min_yds:.0f} puanınız olsaydı başvurabilirdiniz"
                        )
                    else:
                        evidence_notes.append("İlan YDS/YÖKDİL puanı istiyor, profilinizde YDS yok.")
                        near_miss_candidates.append("YDS/YÖKDİL puanınız olsaydı başvurabilirdiniz")
                else:
                    if min_yds is not None and profile.yds_score is not None and profile.yds_score < min_yds:
                        conflicted_fields.append("yds")
                        evidence_notes.append(
                            f"İlan YDS/YÖKDİL en az {min_yds:.0f} istiyor, puanınız {profile.yds_score:.1f}."
                        )
                        near_miss_candidates.append(
                            f"YDS/YÖKDİL puanınız en az {min_yds:.0f} olsaydı başvurabilirdiniz (mevcut: {profile.yds_score:.1f})"
                        )
                    else:
                        matched_fields.append("yds")

        # 3. Driver's license requirement
        if profile.driver_licenses is not None:
            req_dl, req_classes = extract_driver_license_requirement(full_title, full_text)
            if req_dl:
                user_dl = {c.strip().upper() for c in profile.driver_licenses if c.strip()}
                effective_dl = set(user_dl)
                if user_dl & _DRIVER_LICENSE_B_IMPLIED:
                    effective_dl.add("B")

                satisfied = (not req_classes and bool(effective_dl)) or bool(req_classes & effective_dl)
                if not satisfied:
                    conflicted_fields.append("driver_license")
                    if req_classes:
                        cls_str = " veya ".join(sorted(req_classes))
                        evidence_notes.append(f"İlan {cls_str} sınıfı sürücü belgesi istiyor.")
                        near_miss_candidates.append(f"{cls_str} sınıfı ehliyetiniz olsaydı başvurabilirdiniz")
                    else:
                        evidence_notes.append("İlan sürücü belgesi (ehliyet) şartı arıyor.")
                        near_miss_candidates.append("Sürücü belgeniz (ehliyet) olsaydı başvurabilirdiniz")
                else:
                    matched_fields.append("driver_license")

        # 4. Gender requirement
        if getattr(profile, "gender", None) is not None:
            req_gender = extract_gender_requirement(full_title, full_text)
            if req_gender is not None:
                if profile.gender != req_gender:
                    conflicted_fields.append("gender")
                    g_lbl = "Erkek" if req_gender == "erkek" else "Kadın"
                    evidence_notes.append(f"İlan yalnızca {g_lbl} adaylara açıktır.")
                    near_miss_candidates.append(f"İlan yalnızca {g_lbl} aday şartı arıyor")
                else:
                    matched_fields.append("gender")

        # 5. Minimum work experience (years)
        if getattr(profile, "experience_years", None) is not None:
            req_exp = extract_min_experience_years(full_text)
            if req_exp is not None:
                if int(profile.experience_years) < req_exp:
                    conflicted_fields.append("experience")
                    evidence_notes.append(f"İlan en az {req_exp} yıl deneyim istiyor (profil: {profile.experience_years} yıl).")
                    near_miss_candidates.append(
                        f"En az {req_exp} yıl mesleki deneyiminiz olsaydı başvurabilirdiniz (mevcut: {profile.experience_years} yıl)"
                    )
                else:
                    matched_fields.append("experience")

        # 6. Shift / night work preference
        if getattr(profile, "accepts_shift", None) is False:
            if extract_shift_requirement(full_text):
                conflicted_fields.append("shift")
                evidence_notes.append("İlanda vardiyalı / nöbetli çalışma şartı bulunuyor.")
                near_miss_candidates.append("Vardiyalı / nöbetli çalışmayı kabul etseydiniz başvurabilirdiniz")

        # 7. Travel / field work preference
        if getattr(profile, "accepts_travel", None) is False:
            if extract_travel_requirement(full_text):
                conflicted_fields.append("travel")
                evidence_notes.append("İlanda seyahat / arazi çalışması şartı bulunuyor.")
                near_miss_candidates.append("Seyahat / arazi çalışmasını kabul etseydiniz başvurabilirdiniz")

        # 8. Military status (only blocks when explicitly 'yapilmadi' and not female)
        if getattr(profile, "military_status", None) is not None and getattr(profile, "gender", None) != "kadin":
            if extract_military_requirement(full_text):
                if profile.military_status == "yapilmadi":
                    conflicted_fields.append("military")
                    evidence_notes.append("İlan askerlik ile ilişiği bulunmama şartı arıyor.")
                    near_miss_candidates.append("Askerlik ile ilişiğiniz olmasaydı (yapılmış/muaf/tecilli) başvurabilirdiniz")
                else:
                    matched_fields.append("military")

        # 9. Formal student prohibition
        if getattr(profile, "is_formal_student", None) is not None:
            if extract_no_formal_student_requirement(full_text):
                if profile.is_formal_student is True:
                    conflicted_fields.append("formal_student")
                    evidence_notes.append("İlanda örgün öğretim öğrencisi olmama şartı bulunuyor.")
                    near_miss_candidates.append("Örgün öğretim öğrencisi olmasaydınız başvurabilirdiniz")
                else:
                    matched_fields.append("formal_student")

        # 10. Height & Weight (KGG / Koruma ve Güvenlik)
        if getattr(profile, "height_cm", None) is not None or getattr(profile, "weight_kg", None) is not None:
            min_h, has_ratio = extract_height_weight_requirement(full_text)
            hw_failed = False
            if min_h is not None and getattr(profile, "height_cm", None) is not None:
                if int(profile.height_cm) < min_h:
                    hw_failed = True
                    conflicted_fields.append("height_weight")
                    evidence_notes.append(f"İlan en az {min_h} cm boy şartı arıyor (profil: {profile.height_cm} cm).")
                    near_miss_candidates.append(f"En az {min_h} cm boy şartını sağlasaydınız başvurabilirdiniz")
            if (
                not hw_failed
                and has_ratio
                and getattr(profile, "height_cm", None) is not None
                and getattr(profile, "weight_kg", None) is not None
            ):
                base_w = int(profile.height_cm) - 100
                w = int(profile.weight_kg)
                if not (base_w - 13 <= w <= base_w + 15):
                    hw_failed = True
                    conflicted_fields.append("height_weight")
                    evidence_notes.append(
                        f"Boy-kilo oranı uygun değil (izin verilen aralık: {base_w - 13}–{base_w + 15} kg, profil: {w} kg)."
                    )
                    near_miss_candidates.append(
                        f"Boy-kilo şartını ({base_w - 13}–{base_w + 15} kg) sağlasaydınız başvurabilirdiniz"
                    )
            if not hw_failed and (min_h is not None or has_ratio):
                matched_fields.append("height_weight")

        # 11. Specialized Certificates (Özel Güvenlik 5188, MEB Bilgisayar, SRC, Avukatlık)
        if getattr(profile, "certificates", None) is not None:
            req_certs = extract_certificate_requirements(full_text)
            if req_certs:
                user_certs = set(profile.certificates)
                if "ozel_guvenlik_silahli" in user_certs:
                    user_certs.add("ozel_guvenlik_silahsiz")
                # Computer/IT graduates satisfy MEB computer certificate alternative clause
                prog_str = " ".join(p.program_name.lower() for p in (profile.programs or []))
                if any(k in prog_str for k in ("bilgisayar", "bilişim", "bilisim", "yazılım", "yazilim")):
                    user_certs.add("meb_bilgisayar")

                missing_certs = sorted(req_certs - user_certs)
                if missing_certs:
                    conflicted_fields.append("certificates")
                    missing_labels = [_CERTIFICATE_LABELS.get(c, c) for c in missing_certs]
                    evidence_notes.append(f"Eksik belge/sertifika: {', '.join(missing_labels)}.")
                    near_miss_candidates.append(
                        f"{' ve '.join(missing_labels)} belgeniz olsaydı başvurabilirdiniz"
                    )
                else:
                    matched_fields.append("certificates")

    def _build_near_miss_reasons(
        self,
        profile: Profile,
        position: JobPosition,
        status: MatchingStatus,
        conflicted_fields: list[str],
        uncertain_fields: list[str],
        near_miss_candidates: list[str],
    ) -> list[str]:
        """Build '... olsaydı başvurabilirdin' reasons when only extra requirements or a small KPSS gap failed."""
        if status != MatchingStatus.UYUMSUZ or uncertain_fields:
            return []
        core_blockers = {
            "education",
            "education_level",
            "no_higher_education",
            "city",
            "allow_general",
            "kpss",
            "disabled_quota",
            "ex_convict_quota",
            "pilot_license",
        }
        if set(conflicted_fields) & core_blockers:
            return []

        reasons = list(near_miss_candidates)
        if "kpss_score" in conflicted_fields and position.kpss_min_score is not None:
            best_score: float | None = None
            for rec in profile.kpss_records:
                if rec.kpss_score is not None:
                    if position.kpss_type and rec.kpss_type and rec.kpss_type.upper() != position.kpss_type.upper():
                        continue
                    if best_score is None or rec.kpss_score > best_score:
                        best_score = rec.kpss_score
            if best_score is not None:
                gap = position.kpss_min_score - best_score
                if 0 < gap <= 10.0:
                    reasons.append(
                        f"KPSS puanınız {gap:.2f} puan daha yüksek (en az {position.kpss_min_score:.2f}) olsaydı başvurabilirdiniz"
                    )
        return reasons

    def _build_explanation(
        self,
        status: MatchingStatus,
        matched_fields: list[str],
        conflicted_fields: list[str],
        uncertain_fields: list[str],
        uncontrolled_conditions: list[str],
        is_general_quota_disallowed: bool,
        evidence_notes: list[str] | None = None,
    ) -> str:
        parts: list[str] = []
        prog_match_note = None
        if evidence_notes:
            prog_match_note = next((n for n in evidence_notes if n.startswith("program adı eşleşti: ")), None)

        if status == MatchingStatus.ESLESIYOR:
            base_msg = "Profil bilgilerinize göre eşleşiyor."
            if prog_match_note:
                base_msg = f"Profil bilgilerinize göre eşleşiyor ({prog_match_note})."
            parts.append(base_msg)
            if uncontrolled_conditions:
                parts.append("Kontrol edilmeyen şartlar var.")
        elif status == MatchingStatus.UYUMSUZ:
            reasons = []
            if "no_higher_education" in conflicted_fields:
                reasons.append("Yükseköğretim mezunu olmama şartı karşılanmıyor")
            if "education_level" in conflicted_fields:
                level_note = next((n for n in (evidence_notes or []) if "düzeyi istiyor, profiliniz" in n), None)
                if level_note:
                    reasons.append(f"Eğitim düzeyiniz ilanın istediği düzeyin altında ({level_note})")
                else:
                    reasons.append("Eğitim düzeyiniz ilanın istediği düzeyin altında")
            if "education" in conflicted_fields:
                b_only_note = next((n for n in (evidence_notes or []) if "yalnızca (b) bendindeki" in n), None)
                if b_only_note:
                    reasons.append(b_only_note.rstrip("."))
                elif any("Düz lise mezuniyeti alan/dal şartını karşılamamaktadır" in n for n in (evidence_notes or [])):
                    reasons.append("Düz lise mezuniyeti alan/dal şartını karşılamamaktadır")
                elif any("Bölümünüz ilandaki program listesinde yok" in n for n in (evidence_notes or [])):
                    reasons.append("Bölümünüz ilandaki program listesinde yok")
                else:
                    reasons.append("Öğrenim şartı / nitelik kodu uyuşmuyor")
            if "kpss" in conflicted_fields:
                kpss_note = next((n for n in (evidence_notes or []) if "istiyor, kaydınız" in n), None)
                if kpss_note:
                    reasons.append(kpss_note.rstrip("."))
                else:
                    reasons.append("KPSS yıl veya puan türü uyuşmuyor")
            if "kpss_score" in conflicted_fields:
                reasons.append("KPSS puanınız ilanın aradığı en az puanın altında")
            if "city" in conflicted_fields:
                reasons.append("Şehir tercihleriniz dışındadır")
            if "allow_general" in conflicted_fields:
                reasons.append("Genel ilan tercihi: gizli")
            if "age" in conflicted_fields:
                reasons.append("Yaş şartı karşılanmıyor")
            if "yds" in conflicted_fields:
                reasons.append("YDS/YÖKDİL şartı karşılanmıyor")
            if "driver_license" in conflicted_fields:
                reasons.append("Sürücü belgesi (ehliyet) şartı karşılanmıyor")
            if "gender" in conflicted_fields:
                reasons.append("Cinsiyet şartı karşılanmıyor")
            if "experience" in conflicted_fields:
                reasons.append("Mesleki deneyim süresi yetersiz")
            if "shift" in conflicted_fields:
                reasons.append("Vardiyalı / nöbetli çalışma tercihi uyuşmuyor")
            if "travel" in conflicted_fields:
                reasons.append("Seyahat / arazi çalışması tercihi uyuşmuyor")
            if "military" in conflicted_fields:
                reasons.append("Askerlik şartı karşılanmıyor")
            if "formal_student" in conflicted_fields:
                reasons.append("Örgün öğrenci olmama şartı karşılanmıyor")
            if "height_weight" in conflicted_fields:
                reasons.append("Boy / kilo şartı karşılanmıyor")
            if "certificates" in conflicted_fields:
                reasons.append("Gerekli özel belge / sertifika eksik")
            if "disabled_quota" in conflicted_fields:
                reasons.append("Yalnızca engelli kontenjanına açıktır")
            if "ex_convict_quota" in conflicted_fields:
                reasons.append("Yalnızca eski hükümlü / TMY kontenjanına açıktır")
            if "pilot_license" in conflicted_fields:
                reasons.append("Pilotluk lisansı / uçuş saati şartı karşılanmıyor")
            reason_str = ", ".join(reasons) if reasons else ", ".join(conflicted_fields)
            parts.append(f"Profiliniz bu pozisyonun şartlarıyla uyuşmamaktadır ({reason_str}).")
        elif status == MatchingStatus.BELIRSIZ:
            reasons = []
            if "education" in uncertain_fields or "education_code" in uncertain_fields:
                c_clause_note = next((n for n in (evidence_notes or []) if "İlanın (c) bendi kapsamında olabilir" in n), None)
                unres_note = next((n for n in (evidence_notes or []) if "nitelik tablosuyla eşleştirilemedi" in n), None)
                if c_clause_note:
                    reasons.append(c_clause_note.rstrip("."))
                elif unres_note:
                    reasons.append(unres_note)
                else:
                    reasons.append("Öğrenim şartı ilandaki program listesiyle doğrulanamadı")
            if "education_level" in uncertain_fields:
                reasons.append("Eğitim düzeyi farkı")
            if "kpss" in uncertain_fields:
                kpss_missing = next((n for n in (evidence_notes or []) if "KPSS kaydınız yok" in n), None)
                kpss_null_type = next((n for n in (evidence_notes or []) if "KPSS puan türünüz kayıtlı değil" in n), None)
                if kpss_missing:
                    reasons.append(kpss_missing.rstrip("."))
                elif kpss_null_type:
                    reasons.append(kpss_null_type.rstrip("."))
                else:
                    reasons.append("KPSS kaydı eksik veya puan türü belirsiz")
            if "kpss_score" in uncertain_fields:
                reasons.append("KPSS puanı girilmemiş")
            if "city" in uncertain_fields:
                reasons.append("İl bilgisi belirsiz")
            reason_str = ", ".join(reasons) if reasons else ", ".join(uncertain_fields)
            parts.append(f"Pozisyon şartları profiliniz için belirsiz durumdadır ({reason_str}).")
        else:
            parts.append("İlan koşulları veya kaynak kanıtı inceleme gerektirmektedir.")

        if is_general_quota_disallowed:
            parts.append("⚠️ Genel kontenjan izniniz kapalıdır.")

        return " ".join(parts)
