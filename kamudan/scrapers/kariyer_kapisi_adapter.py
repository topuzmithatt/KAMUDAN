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


def to_iso_date(val: Any) -> str | None:
    """Normalize date value to ISO 8601 string (YYYY-MM-DDTHH:MM:SS)."""
    if not val:
        return None
    val_str = str(val).strip()
    if not val_str:
        return None
    # Already ISO like 2026-10-14T08:30:00 or 2026-10-14
    if "T" in val_str or (len(val_str) == 10 and val_str[4] == "-" and val_str[7] == "-"):
        return val_str
    import re

    m = re.match(
        r"^(\d{1,2})[./](\d{1,2})[./](\d{4})(?:\s+(\d{1,2}):(\d{1,2})(?::(\d{1,2}))?)?$",
        val_str,
    )
    if m:
        d, mth, y = m.group(1).zfill(2), m.group(2).zfill(2), m.group(3)
        hr = (m.group(4) or "00").zfill(2)
        mn = (m.group(5) or "00").zfill(2)
        sc = (m.group(6) or "00").zfill(2)
        return f"{y}-{mth}-{d}T{hr}:{mn}:{sc}"
    return val_str


def generate_position_id(source_job_id: str, raw_pos: dict[str, Any], index: int) -> str:
    """
    Generate deterministic, collision-safe position ID.
    1. If source contains a GUID (e.g. in degerlemeAsamaList), uses that GUID: f"{source_job_id}:{guid}".
    2. Otherwise, combines source_job_id, sequence index, and a deterministic hash of stable attributes.
    """
    stages = raw_pos.get("degerlemeAsamaList") or []
    if stages and isinstance(stages, list):
        for stage in stages:
            if stage.get("degerlemeAsamalariGuid"):
                guid = str(stage["degerlemeAsamalariGuid"]).strip()
                if guid:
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

    def parse_list(self, data: dict[str, Any] | list[dict[str, Any]]) -> list[dict[str, Any]]:
        """
        Parse response from GetIseAlimPage.
        Accepts dict with 'searchIlan' key or list directly.
        """
        if isinstance(data, dict):
            items = data.get("searchIlan") or data.get("searchIlans") or []
        elif isinstance(data, list):
            items = data
        else:
            items = []

        parsed_items: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict):
                continue
            ilan_turu = (item.get("ilanTuru") or "").rstrip(", ").strip()
            parsed_items.append(
                {
                    "guid": str(item.get("guid") or "").strip(),
                    "kurum_adi": clean_bbcode(str(item.get("kurumAdi") or "")).strip(),
                    "birim_adi": clean_bbcode(str(item.get("birimAdi") or "")).strip(),
                    "ilan_baslik": clean_bbcode(str(item.get("ilanBaslik") or "")).strip(),
                    "ilan_turu": ilan_turu,
                    "bas_tarih": to_iso_date(item.get("basTarih")),
                    "bit_tarih": to_iso_date(item.get("bitTarih")),
                    "basvuru_linki": str(item.get("basvuruLinki") or "").strip(),
                    "closest_date": to_iso_date(item.get("closestIlanStartDate")),
                    "raw": item,
                }
            )
        return parsed_items

    def parse_preview(self, data: dict[str, Any]) -> dict[str, Any]:
        """
        Parse response from GetIlanPreviewPublic.
        Extracts ilN_NO, ilanMetni, eDevletServisURL, kontenjan.
        """
        if not isinstance(data, dict):
            return {}

        ilan_no = data.get("ilN_NO") or data.get("ilanNo") or data.get("ilnNo")
        if ilan_no is not None:
            ilan_no = str(ilan_no).strip()

        return {
            "ilN_NO": ilan_no,
            "ilan_metni": clean_bbcode(str(data.get("ilanMetni") or "")),
            "edevlet_url": str(data.get("eDevletServisURL") or "").strip(),
            "kontenjan": data.get("kontenjan"),
            "raw": data,
        }

    def parse_positions(
        self,
        data: list[dict[str, Any]] | dict[str, Any],
        ilan_guid: str = "KK-ANON",
        preview_data: dict[str, Any] | None = None,
    ) -> list[JobPosition]:
        """
        Parse array of sub-positions from GetAltIlanInfoByIlanIdPublic into typed JobPosition domain entities.
        Ensures position ID is '{ilan_guid}:{degerlemeAsamalariGuid}'.
        """
        if isinstance(data, dict):
            raw_positions = data.get("altIlanlar") or data.get("positions") or [data]
        elif isinstance(data, list):
            raw_positions = data
        else:
            raw_positions = []

        preview_text = clean_bbcode(preview_data.get("ilanMetni") or "") if preview_data else None

        positions: list[JobPosition] = []
        for idx, pos_dict in enumerate(raw_positions):
            pos_id = generate_position_id(ilan_guid, pos_dict, idx)
            parsed = self.parser.parse(
                pos_dict, position_index=idx, source_job_id=ilan_guid, preview_text=preview_text
            )

            structured_gen_conditions = {
                "gender": parsed.gender,
                "no_higher_education": parsed.no_higher_education,
                "no_formal_student": parsed.no_formal_student,
                "certificates": parsed.certificates,
                "height_weight": parsed.height_weight,
                "shift_health": parsed.shift_health,
                "uncontrolled_conditions": parsed.uncontrolled_conditions,
                "raw_cleaned_text": clean_bbcode(pos_dict.get("ilanMetni") or ""),
                "kpss_years": parsed.kpss_years,
                "kpss_types": parsed.kpss_types,
                "has_weighted_kpss_formula": parsed.has_weighted_kpss_formula,
                "kpss_is_ranking_only": parsed.kpss_is_ranking_only,
                "kpss_ranking_desc": parsed.kpss_ranking_desc,
                "has_c_clause": parsed.has_c_clause,
                "has_c_clause_2x_limit": parsed.has_c_clause_2x_limit,
                "accepted_education_levels": parsed.accepted_education_levels,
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
                is_education_unresolved=(
                    parsed.field_statuses.get("education_code") == FieldStatus.IN_SOURCE_UNPARSED.value
                ),
                kpss_required=parsed.kpss_required,
                uncontrolled_conditions=parsed.uncontrolled_conditions,
                advertisement_title=advertisement_title if advertisement_title else None,
            )
            positions.append(job_pos)

        return positions

    def adapt_real_job(
        self,
        list_item: dict[str, Any] | None,
        positions_data: list[dict[str, Any]] | dict[str, Any],
        preview_data: dict[str, Any] | None = None,
        fallback_job_id: str = "KK-ANON",
    ) -> tuple[Job, list[JobPosition]]:
        """
        Combine real Kariyer Kapısı list entry, sub-positions, and optional preview into Job and JobPosition models.
        """
        parsed_preview = self.parse_preview(preview_data) if preview_data else {}

        if list_item:
            guid = str(list_item.get("guid") or fallback_job_id).strip()
            title = clean_bbcode(
                str(list_item.get("ilanBaslik") or list_item.get("title") or "Kamu Personeli Alımı")
            ).strip()
            institution = clean_bbcode(
                str(list_item.get("kurumAdi") or list_item.get("institution") or "Kamu Kurumu")
            ).strip()
            app_start = to_iso_date(list_item.get("basTarih") or list_item.get("application_start"))
            app_end = to_iso_date(list_item.get("bitTarih") or list_item.get("application_end"))
            link = str(list_item.get("basvuruLinki") or parsed_preview.get("edevlet_url") or "").strip() or None
            ilan_turu = (list_item.get("ilanTuru") or "").rstrip(", ").strip() or None
            birim_adi = clean_bbcode(str(list_item.get("birimAdi") or "")).strip() or None
            apply_url = str(list_item.get("basvuruLinki") or "").strip() or None
        else:
            guid = fallback_job_id
            title = "Kamu Personeli Alımı"
            institution = "Kamu Kurumu"
            app_start = None
            app_end = None
            link = parsed_preview.get("edevlet_url") or None
            ilan_turu = None
            birim_adi = None
            apply_url = None

        ilan_no = str(parsed_preview.get("ilN_NO") or "").strip() or None
        edevlet_url = str(parsed_preview.get("edevlet_url") or "").strip() or None

        positions = self.parse_positions(positions_data, ilan_guid=guid, preview_data=preview_data)

        meta_payload = {
            "ilanTuru": ilan_turu,
            "ilN_NO": ilan_no,
            "list_item": list_item,
            "preview": preview_data,
        }
        raw_json_str = json.dumps(meta_payload, ensure_ascii=False)

        # Fill missing position city from unified Turkey LocationResolver (973 districts, 26 dev agencies, universities, central bodies)
        if institution:
            from kamudan.services.location_resolver import get_location_resolver
            preview_txt = str((preview_data or {}).get("ilanMetni") or "")
            fallback_city = get_location_resolver().resolve_city_string(
                institution=institution,
                text=preview_txt,
            )
            if fallback_city:
                for p in positions:
                    if not p.city or not p.city.strip():
                        p.city = fallback_city

        job = Job(
            source_job_id=guid,
            title=title,
            institution=institution,
            application_start=app_start,
            application_end=app_end,
            link=link,
            source_hash=compute_text_hash(json.dumps(positions_data, ensure_ascii=False)),
            raw_data=raw_json_str,
            positions=positions,
            ilan_no=ilan_no,
            ilan_turu=ilan_turu,
            birim_adi=birim_adi,
            edevlet_url=edevlet_url,
            apply_url=apply_url,
        )

        return job, positions

    def adapt_job(
        self,
        raw_input: dict[str, Any] | list[dict[str, Any]],
        fallback_job_id: str = "KK-ANON",
        fallback_title: str = "Kamu Personeli Alımı",
        fallback_institution: str = "Kamu Kurumu",
    ) -> tuple[Job, list[JobPosition]]:
        """
        Convert raw JSON input into typed Job entity and sub-positions.
        Maintains full backward compatibility with legacy fixture structures.
        """
        ilan_no = None
        ilan_turu = None
        birim_adi = None
        edevlet_url = None
        apply_url = None

        if isinstance(raw_input, dict):
            source_job_id = str(raw_input.get("source_job_id") or raw_input.get("ilanId") or fallback_job_id).strip()
            title = str(raw_input.get("title") or raw_input.get("ilanBaslik") or fallback_title).strip()
            institution = str(raw_input.get("institution") or raw_input.get("kurumAdi") or fallback_institution).strip()
            app_start = to_iso_date(raw_input.get("application_start") or raw_input.get("basvuruBaslangicTarihi"))
            app_end = to_iso_date(raw_input.get("application_end") or raw_input.get("basvuruBitisTarihi"))
            link = raw_input.get("link") or raw_input.get("ilanUrl")
            raw_positions = raw_input.get("positions") or raw_input.get("pozisyonlar") or []

            raw_ilan_no = raw_input.get("ilan_no") or raw_input.get("ilanNo") or raw_input.get("ilN_NO")
            if raw_ilan_no:
                ilan_no = str(raw_ilan_no).strip() or None
            raw_turu = raw_input.get("ilan_turu") or raw_input.get("ilanTuru")
            if raw_turu:
                ilan_turu = str(raw_turu).rstrip(", ").strip() or None
            raw_birim = raw_input.get("birim_adi") or raw_input.get("birimAdi")
            if raw_birim:
                birim_adi = clean_bbcode(str(raw_birim)).strip() or None
            raw_edevlet = raw_input.get("edevlet_url") or raw_input.get("eDevletServisURL")
            if raw_edevlet:
                edevlet_url = str(raw_edevlet).strip() or None
            raw_apply = raw_input.get("apply_url") or raw_input.get("basvuruLinki")
            if raw_apply:
                apply_url = str(raw_apply).strip() or None
        else:
            source_job_id = fallback_job_id
            title = fallback_title
            institution = fallback_institution
            app_start = None
            app_end = None
            link = None
            raw_positions = raw_input

        positions = self.parse_positions(raw_positions, ilan_guid=source_job_id)
        raw_json_str = json.dumps(raw_input, ensure_ascii=False)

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
            ilan_no=ilan_no,
            ilan_turu=ilan_turu,
            birim_adi=birim_adi,
            edevlet_url=edevlet_url,
            apply_url=apply_url,
        )

        return job, positions
