"""Source adapter converting raw Kariyer Kapısı JSON structures into internal domain models."""

from __future__ import annotations

import hashlib
import json
import logging
from typing import Any, Sequence

from kamudan.models import (
    FieldStatus,
    Job,
    JobPosition,
    SourceEvidence,
)
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.scrapers.text_parser import PositionTextParser, clean_bbcode, compute_text_hash

logger = logging.getLogger(__name__)


def generate_position_id(source_job_id: str, raw_pos: dict[str, Any], index: int) -> str:
    """
    Generate deterministic, collision-safe position ID without relying on ilanBaslik.
    1. If source contains a GUID (e.g., in degerlemeAsamaList), uses that GUID.
    2. Otherwise, combines source_job_id, sequence index, and a deterministic hash of stable attributes
       (unvan, hizmetSinifi, kadroDerecesi, and initial content).
    """
    stages = raw_pos.get("degerlemeAsamaList") or []
    if stages and isinstance(stages, list) and stages[0].get("degerlemeAsamalariGuid"):
        guid = str(stages[0]["degerlemeAsamalariGuid"]).strip()
        return f"{source_job_id}:{guid}"

    # Fallback deterministic fingerprint
    sig_payload = f"{raw_pos.get('unvan')}|{raw_pos.get('hizmetSinifi')}|{raw_pos.get('kadroDerecesi')}|{clean_bbcode(raw_pos.get('ilanMetni', ''))[:60]}"
    sig_hash = hashlib.sha256(sig_payload.encode("utf-8")).hexdigest()[:8]
    return f"{source_job_id}:p{index}_{sig_hash}"


class KariyerKapisiAdapter:
    """Adapter translating raw Kariyer Kapısı JSON feeds into Job and JobPosition entities."""

    def __init__(self, qualification_repo: QualificationRepository | None = None) -> None:
        self.q_repo = qualification_repo or QualificationRepository()
        self.parser = PositionTextParser(qualification_repo=self.q_repo)

    def adapt_job(
        self,
        raw_input: dict[str, Any] | list[dict[str, Any]],
        fallback_job_id: str = "KK-ANON",
        fallback_title: str = "Kamu Personeli Alımı",
        fallback_institution: str = "Kamu Kurumu",
    ) -> tuple[Job, list[JobPosition]]:
        """
        Convert raw JSON input into typed Job entity and sub-positions.
        Handles both:
          1. Full job payload dict containing top-level fields + position list.
          2. Raw sub-position list (like ornek_ilan_pozisyonlari.json) with fallback top-level metadata.
        """
        raw_json_str = json.dumps(raw_input, ensure_ascii=False)

        if isinstance(raw_input, dict):
            source_job_id = str(raw_input.get("source_job_id") or raw_input.get("ilanId") or fallback_job_id).strip()
            title = str(raw_input.get("title") or raw_input.get("ilanBaslik") or fallback_title).strip()
            institution = str(raw_input.get("institution") or raw_input.get("kurumAdi") or fallback_institution).strip()
            app_start = raw_input.get("application_start") or raw_input.get("basvuruBaslangicTarihi")
            app_end = raw_input.get("application_end") or raw_input.get("basvuruBitisTarihi")
            link = raw_input.get("link") or raw_input.get("ilanUrl")
            raw_positions = raw_input.get("positions") or raw_input.get("pozisyonlar") or []
        else:
            source_job_id = fallback_job_id
            title = fallback_title
            institution = fallback_institution
            app_start = None
            app_end = None
            link = None
            raw_positions = raw_input

        positions: list[JobPosition] = []

        for idx, pos_dict in enumerate(raw_positions):
            pos_id = generate_position_id(source_job_id, pos_dict, idx)
            parsed = self.parser.parse(pos_dict, position_index=idx, source_job_id=source_job_id)

            # Structured conditions JSON
            structured_gen_conditions = {
                "gender": parsed.gender,
                "no_higher_education": parsed.no_higher_education,
                "no_formal_student": parsed.no_formal_student,
                "certificates": parsed.certificates,
                "height_weight": parsed.height_weight,
                "shift_health": parsed.shift_health,
                "uncontrolled_conditions": parsed.uncontrolled_conditions,
                "raw_cleaned_text": clean_bbcode(pos_dict.get("ilanMetni") or ""),
            }

            advertisement_title = (
                pos_dict.get("ilanBaslik")
                or pos_dict.get("title")
                or parsed.title
                or ""
            ).strip()

            job_pos = JobPosition(
                title=parsed.title,
                source_position_id=pos_id,
                education_level=parsed.education_level,
                education_condition_tree=parsed.education_condition_tree,
                kpss_type=parsed.kpss_type,
                kpss_min_score=parsed.kpss_min_score,
                kpss_year=parsed.kpss_year,
                quota=parsed.quota,
                city=parsed.city,
                general_conditions=json.dumps(structured_gen_conditions, ensure_ascii=False),
                field_statuses=parsed.field_statuses,
                source_evidences=parsed.source_evidences,
                qualification_codes=parsed.qualification_codes,
                prohibit_higher_education=parsed.no_higher_education,
                is_education_unresolved=(parsed.field_statuses.get("education_code") == FieldStatus.IN_SOURCE_UNPARSED.value),
                kpss_required=parsed.kpss_required,
                uncontrolled_conditions=parsed.uncontrolled_conditions,
                advertisement_title=advertisement_title if advertisement_title else None,
            )
            positions.append(job_pos)

        # Create Job entity
        job = Job(
            source_job_id=source_job_id,
            title=title,
            institution=institution,
            application_start=app_start,
            application_end=app_end,
            link=link,
            source_hash=compute_text_hash(raw_json_str),
            raw_data=raw_json_str,
            positions=positions,
        )

        return job, positions
