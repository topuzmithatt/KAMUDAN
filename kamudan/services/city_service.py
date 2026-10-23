"""City normalization and validation service."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Sequence

from kamudan.config import PROVINCES_FILE
from kamudan.repositories.qualification_repository import normalize_tr


class CityService:
    """Service to normalize, validate and manage 81 Turkish provinces."""

    def __init__(self, provinces_file: Path | None = None) -> None:
        self.provinces_file = provinces_file or PROVINCES_FILE
        self._provinces: list[str] = self._load_provinces()
        self._normalized_map: dict[str, str] = {
            normalize_tr(p): p for p in self._provinces
        }

    def _load_provinces(self) -> list[str]:
        if not self.provinces_file.exists():
            raise FileNotFoundError(f"İl listesi dosyası bulunamadı: {self.provinces_file}")
        with open(self.provinces_file, "r", encoding="utf-8") as f:
            data = json.load(f)
            return [str(p).strip().upper() for p in data if str(p).strip()]

    @property
    def all_provinces(self) -> list[str]:
        return list(self._provinces)

    def parse_and_validate(self, raw_input: str) -> tuple[list[str], list[str], bool]:
        """
        Parse and validate user city input.
        Returns:
            (valid_provinces, invalid_names, is_all)
        """
        raw_clean = raw_input.strip()
        norm_input = normalize_tr(raw_clean)

        tumu_variants = (
            "tumu",
            "tümü",
            "tumu (81 il)",
            "tümü (81 il)",
            "hepsi",
            "tum iller",
            "tüm iller",
            "tum sehirler",
            "tüm şehirler",
            "81 il",
            "81",
        )
        if norm_input in tumu_variants:
            return list(self._provinces), [], True

        # Split by comma or semicolon or newline
        delimiters = [",", ";", "\n"]
        normalized_str = raw_clean
        for d in delimiters[1:]:
            normalized_str = normalized_str.replace(d, ",")

        tokens = [t.strip() for t in normalized_str.split(",") if t.strip()]
        valid: list[str] = []
        invalid: list[str] = []

        for token in tokens:
            norm_tok = normalize_tr(token)
            if norm_tok in tumu_variants:
                return list(self._provinces), [], True
            if norm_tok in self._normalized_map:
                canonical = self._normalized_map[norm_tok]
                if canonical not in valid:
                    valid.append(canonical)
            else:
                invalid.append(token)

        is_all = len(valid) == len(self._provinces)
        return valid, invalid, is_all
