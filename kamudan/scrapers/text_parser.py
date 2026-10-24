"""Parser for Kariyer Kapısı job advertisement text and unstructured conditions."""

from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import logging
import re
from typing import Any

from kamudan.education_conditions import ConditionNode, ConditionNodeType
from kamudan.models import FieldStatus, SourceEvidence
from kamudan.repositories.qualification_repository import normalize_tr

logger = logging.getLogger(__name__)

BBCODE_TAGS_REGEX = re.compile(r"\[/?(?:justify|size|b|i|u|center|color|font|quote)(?:=[^\]]+)?\]", re.IGNORECASE)
KPSS_YEAR_TYPE_REGEX = re.compile(r"\b(20\d{2})\s*(?:yılı\s*)?KPSS\s*(P\d+)\b", re.IGNORECASE)
KPSS_MIN_SCORE_REGEX = re.compile(r"(?:en az|asgari|taban)\s*(\d+(?:[.,]\d+)?)\s*puan", re.IGNORECASE)


@dataclass(slots=True)
class ParsedJobPosition:
    """Structured extraction result for a job position."""

    title: str
    education_level: str | None = None
    education_condition_raw: str | None = None
    qualification_codes: list[str] = field(default_factory=list)
    education_condition_tree: dict[str, Any] | None = None
    kpss_year: int | None = None
    kpss_type: str | None = None
    kpss_min_score: float | None = None
    kpss_required: bool = True
    quota: int | None = None
    city: str | None = None
    district: str | None = None
    gender: str | None = None
    no_higher_education: bool = False
    no_formal_student: bool = False
    certificates: list[str] = field(default_factory=list)
    height_weight: str | None = None
    shift_health: list[str] = field(default_factory=list)
    field_statuses: dict[str, str] = field(default_factory=dict)
    source_evidences: list[SourceEvidence] = field(default_factory=list)
    uncontrolled_conditions: list[str] = field(default_factory=list)


def clean_bbcode(text: str) -> str:
    """Remove BBCode tags, replace non-breaking spaces, and normalize spacing."""
    if not text:
        return ""
    cleaned = text.replace("\u00A0", " ")
    cleaned = BBCODE_TAGS_REGEX.sub("", cleaned)
    return cleaned.strip()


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
    ) -> ParsedJobPosition:
        """Parse raw position JSON into structured ParsedJobPosition."""
        unvan = (raw_position.get("unvan") or raw_position.get("ilanBaslik") or "Kadro").strip()
        raw_metin = raw_position.get("ilanMetni") or ""
        cleaned_metin = clean_bbcode(raw_metin)

        # Break text into separate lines/clauses
        raw_lines = [line.strip(" \t\r") for line in cleaned_metin.split("\n") if line.strip(" \t\r")]
        lines = [line.rstrip(" ,;") for line in raw_lines]

        parsed = ParsedJobPosition(title=unvan)

        # 1. Parse Kontenjan and City from kontenjanList
        self._parse_kontenjan_and_city(raw_position, parsed)

        # 2. Parse Evaluation stages (degerlemeAsamaList) for KPSS requirement
        self._parse_evaluation_stages(raw_position, parsed)

        # 3. Parse lines of text for education, KPSS, and general conditions
        self._parse_condition_lines(lines, parsed, position_index)

        # Build uncontrolled conditions summary list for user transparency
        uncontrolled: list[str] = []
        if parsed.gender:
            uncontrolled.append(f"Cinsiyet: {parsed.gender}")
        if parsed.height_weight:
            uncontrolled.append("Boy-Kilo Şartı")
        if parsed.certificates:
            uncontrolled.append(f"Belge/Sertifika: {', '.join(parsed.certificates)}")
        if parsed.shift_health:
            uncontrolled.append("Vardiya / Sağlık Koşulları")
        if parsed.no_formal_student:
            uncontrolled.append("Örgün Öğrenci Olmama Şartı")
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
    ) -> None:
        edu_lines: list[str] = []

        for idx, line in enumerate(lines):
            norm_line = normalize_tr(line)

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
                else:
                    kpss_m = KPSS_YEAR_TYPE_REGEX.search(line)
                    if kpss_m:
                        parsed.kpss_year = int(kpss_m.group(1))
                        parsed.kpss_type = kpss_m.group(2).upper()
                        parsed.field_statuses["kpss_year"] = FieldStatus.VERIFIED.value
                        parsed.field_statuses["kpss_type"] = FieldStatus.VERIFIED.value
                        parsed.source_evidences.append(
                            SourceEvidence(
                                field_name="kpss",
                                text_ref=f"line_{idx}",
                                hash=compute_text_hash(line),
                                snippet=line,
                            )
                        )
                        # Check min score in same line
                        min_m = KPSS_MIN_SCORE_REGEX.search(line)
                        if min_m:
                            score_val = float(min_m.group(1).replace(",", "."))
                            parsed.kpss_min_score = score_val
                            parsed.field_statuses["kpss_min_score"] = FieldStatus.VERIFIED.value

            # "Yükseköğretim mezunu olmamak" condition
            if "yükseköğretim kurumlarının herhangi bir programından mezun olmamak" in norm_line or (
                "yükseköğretim" in norm_line and "mezun olmamak" in norm_line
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

            # "Örgün öğretim öğrencisi olmamak"
            if "örgün öğretim öğrencisi" in norm_line and "kaydı bulunmamak" in norm_line:
                parsed.no_formal_student = True
                continue

            # Gender condition
            if "cinsiyeti erkek olmak" in norm_line or "erkek olmak" in norm_line:
                parsed.gender = "ERKEK"
                parsed.field_statuses["gender"] = FieldStatus.VERIFIED.value
            elif "cinsiyeti kadın olmak" in norm_line or "kadın olmak" in norm_line:
                parsed.gender = "KADIN"
                parsed.field_statuses["gender"] = FieldStatus.VERIFIED.value

            # Height & Weight
            if "boyunun 17" in norm_line or "boy uzunluğu" in norm_line or "beden kitle endeksi" in norm_line:
                parsed.height_weight = line

            # Certificates
            if "belgesi" in norm_line or "kimlik kartı" in norm_line or "sertifika" in norm_line:
                parsed.certificates.append(line)

            # Shift & Health
            if any(k in norm_line for k in ("vardiyalı", "tehlikeli ve çok tehlikeli", "sağlık problemi bulunmamak")):
                parsed.shift_health.append(line)

            # Education requirement candidate lines
            if "mezun" in norm_line:
                edu_lines.append(line)

        # Resolve educational requirements from collected candidate lines
        self._resolve_education(edu_lines, parsed, position_index)

    def _resolve_education(
        self,
        edu_lines: list[str],
        parsed: ParsedJobPosition,
        position_index: int,
    ) -> None:
        if not edu_lines:
            parsed.field_statuses["education"] = FieldStatus.NOT_IN_SOURCE.value
            return

        primary_edu_line = edu_lines[0]
        parsed.education_condition_raw = primary_edu_line
        norm_line = normalize_tr(primary_edu_line)

        # 1. Determine level
        if "ortaöğretim" in norm_line or "lise" in norm_line:
            parsed.education_level = "ortaogretim"
        elif "önlisans" in norm_line or "ön lisans" in norm_line:
            parsed.education_level = "onlisans"
        elif "lisans" in norm_line:
            parsed.education_level = "lisans"
        elif "yüksek lisans" in norm_line:
            parsed.education_level = "yuksek_lisans"
        elif "doktora" in norm_line:
            parsed.education_level = "doktora"

        parsed.field_statuses["education_level"] = (
            FieldStatus.VERIFIED.value if parsed.education_level else FieldStatus.UNCERTAIN.value
        )

        # 2. Check special rules:
        # Rule a: "Herhangi bir ortaöğretim" -> 2001
        if "herhangi bir ortaöğretim" in norm_line:
            parsed.qualification_codes = ["2001"]
            parsed.education_condition_tree = ConditionNode(
                node_id=f"pos_{position_index}_n1",
                node_type=ConditionNodeType.QUALIFICATION_CODE,
                value="2001",
                description="Herhangi bir ortaöğretim mezunu olmak (2001)",
            ).to_dict()
            parsed.field_statuses["education_code"] = FieldStatus.VERIFIED.value
            return

        # Rule b: "Herhangi bir önlisans" -> 3001
        if "herhangi bir önlisans" in norm_line or "herhangi bir ön lisans" in norm_line:
            parsed.qualification_codes = ["3001"]
            parsed.education_condition_tree = ConditionNode(
                node_id=f"pos_{position_index}_n1",
                node_type=ConditionNodeType.QUALIFICATION_CODE,
                value="3001",
                description="Herhangi bir önlisans mezunu olmak (3001)",
            ).to_dict()
            parsed.field_statuses["education_code"] = FieldStatus.VERIFIED.value
            return

        # Rule c: "İmam Hatip" -> 2049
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

        # 3. Match against qualifications table via exact matching
        if self.q_repo:
            codes, tree, is_unresolved = self._match_against_db(primary_edu_line, parsed.education_level, position_index)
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
        Check exact match against qualification tables.
        Returns:
            (codes: list[str], condition_tree: dict, is_unresolved: bool)
        """
        norm_line = normalize_tr(raw_text)

        # Detect multiple quoted programs in single condition (e.g. Position 0 / İlan 1)
        quoted_programs = re.findall(r'"([^"]+)"', raw_text)
        if len(quoted_programs) > 1:
            # Deduplicate preserving order
            unique_progs = list(dict.fromkeys(quoted_programs))
            # Multiple distinct programs combined in one text -> specification mandates UNRESOLVED!
            tree = ConditionNode(
                node_id=f"pos_{position_index}_unres",
                node_type=ConditionNodeType.UNRESOLVED,
                value=unique_progs,
                description=f"Birden fazla program kombinasyonu: {', '.join(unique_progs[:5])}",
            ).to_dict()
            return [], tree, True

        # Search exact match in qualifications database
        level_filter = level or "lisans"
        norm_clean = norm_line.replace("ön lisans", "önlisans")
        for prefix in ("yükseköğretim kurumlarının ", "ortaöğretim kurumlarının "):
            if norm_clean.startswith(prefix):
                norm_clean = norm_clean[len(prefix):]
        norm_clean = norm_clean.replace(" mezunu olmak", " mezun olmak")
        norm_clean = norm_clean.replace(" ya da ", " veya ")
        norm_clean = norm_clean.strip(" ,.")
        suffix_clean = re.sub(
            r"\b(lisans|önlisans|ortaöğretim)\s+programlar(?:ın)?ın\s+birinden\s+mezun\s+olmak",
            r"\1 programından mezun olmak",
            norm_clean,
        )

        # Try exact matching with education_condition_raw in DB
        matching_codes: list[str] = []
        try:
            with self.q_repo.get_connection() if hasattr(self.q_repo, "get_connection") else self._get_db_ctx():
                from kamudan.database import get_db_connection
                with get_db_connection(self.q_repo.db_path) as conn:
                    cursor = conn.cursor()
                    cursor.execute(
                        "SELECT code, education_condition_raw, field_branch_name FROM qualifications WHERE level = ?",
                        (level_filter,),
                    )
                    rows = cursor.fetchall()
                    for r in rows:
                        db_cond = normalize_tr(r["education_condition_raw"])
                        db_clean = db_cond.replace("ön lisans", "önlisans")
                        for prefix in ("yükseköğretim kurumlarının ", "ortaöğretim kurumlarının "):
                            if db_clean.startswith(prefix):
                                db_clean = db_clean[len(prefix):]
                        db_clean = db_clean.replace(" mezunu olmak", " mezun olmak")
                        db_clean = db_clean.replace(" ya da ", " veya ").strip(" ,.")
                        db_suffix = re.sub(
                            r"\b(lisans|önlisans|ortaöğretim)\s+programlar(?:ın)?ın\s+birinden\s+mezun\s+olmak",
                            r"\1 programından mezun olmak",
                            db_clean,
                        )

                        if norm_clean == db_clean or suffix_clean == db_suffix:
                            matching_codes.append(r["code"])
                        elif level_filter == "ortaogretim" and r["field_branch_name"]:
                            fb = normalize_tr(r["field_branch_name"])
                            if fb in norm_line:
                                matching_codes.append(r["code"])
        except Exception as exc:
            logger.error("DB match error: %s", exc)

        unique_codes = sorted(set(matching_codes))
        if len(unique_codes) == 1:
            code = unique_codes[0]
            tree = ConditionNode(
                node_id=f"pos_{position_index}_c_{code}",
                node_type=ConditionNodeType.QUALIFICATION_CODE,
                value=code,
                description=f"Nitelik Kodu: {code}",
            ).to_dict()
            return unique_codes, tree, False
        elif len(unique_codes) > 1:
            # If multiple codes match (e.g. meslek lisesi alan has multiple dal codes)
            tree = ConditionNode(
                node_id=f"pos_{position_index}_any",
                node_type=ConditionNodeType.ANY_OF,
                children=[
                    ConditionNode(
                        node_id=f"pos_{position_index}_c_{c}",
                        node_type=ConditionNodeType.QUALIFICATION_CODE,
                        value=c,
                    )
                    for c in unique_codes
                ],
            ).to_dict()
            return unique_codes, tree, False

        # No single exact match -> mark UNRESOLVED without guessing
        tree = ConditionNode(
            node_id=f"pos_{position_index}_unres",
            node_type=ConditionNodeType.UNRESOLVED,
            value=raw_text,
            description=raw_text[:100],
        ).to_dict()
        return [], tree, True

    def _get_db_ctx(self):
        class _Ctx:
            def __enter__(self): return self
            def __exit__(self, *args): pass
        return _Ctx()
