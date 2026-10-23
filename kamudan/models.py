"""Domain data models and enums for the KAMUDAN application."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import json
from typing import Any


class FieldStatus(str, Enum):
    """Status of an extracted or verified field from a job ad."""

    VERIFIED = "verified"
    IN_SOURCE_UNPARSED = "in_source_unparsed"
    NOT_IN_SOURCE = "not_in_source"
    UNCERTAIN = "uncertain"


class MatchingStatus(str, Enum):
    """The four core matching states strictly defined in specification."""

    ESLESIYOR = "EŞLEŞİYOR"
    BELIRSIZ = "BELİRSİZ"
    UYUMSUZ = "UYUMSUZ"
    INCELEME_GEREKLI = "İNCELEME GEREKLİ"


@dataclass(slots=True)
class SourceEvidence:
    """Provenance and audit evidence for an extracted field."""

    field_name: str
    text_ref: str
    hash: str
    snippet: str

    def to_dict(self) -> dict[str, str]:
        return {
            "field_name": self.field_name,
            "text_ref": self.text_ref,
            "hash": self.hash,
            "snippet": self.snippet,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SourceEvidence:
        return cls(
            field_name=data.get("field_name", ""),
            text_ref=data.get("text_ref", ""),
            hash=data.get("hash", ""),
            snippet=data.get("snippet", ""),
        )


@dataclass(slots=True)
class User:
    """Telegram user model."""

    telegram_id: int
    username: str | None = None
    first_name: str | None = None
    last_name: str | None = None
    created_at: str | None = None
    updated_at: str | None = None
    is_active: bool = True


@dataclass(slots=True)
class UserProgram:
    """A degree or vocational program entered by a user."""

    user_id: int
    program_name: str
    status: str = "confirmed"  # 'confirmed', 'custom', 'unresolved'
    id: int | None = None


@dataclass(slots=True)
class UserCity:
    """A city preference entered by a user."""

    user_id: int
    city_name: str
    is_all: bool = False
    id: int | None = None


@dataclass(slots=True)
class UserQualificationCode:
    """A qualification code associated with a user profile or degree program."""

    user_id: int
    code: str
    source_type: str  # 'program', 'high_school', 'general_2001_3001_4001', 'imam_hatip_2049'
    program_id: int | None = None
    id: int | None = None


@dataclass(slots=True)
class Profile:
    """User profile containing educational, exam, and location preferences."""

    user_id: int
    education_level: str  # 'ortaogretim', 'onlisans', 'lisans', 'yuksek_lisans', 'doktora'
    high_school_type: str | None = None  # 'duz', 'meslek' (for ortaogretim)
    kpss_year: int | None = None
    kpss_score: float | None = None
    allow_general: bool = True
    programs: list[UserProgram] = field(default_factory=list)
    cities: list[UserCity] = field(default_factory=list)
    qualification_codes: list[UserQualificationCode] = field(default_factory=list)
    created_at: str | None = None
    updated_at: str | None = None

    @property
    def city_names(self) -> set[str]:
        return {c.city_name for c in self.cities}

    @property
    def has_all_cities(self) -> bool:
        return any(c.is_all for c in self.cities) or len(self.cities) >= 81

    @property
    def all_codes(self) -> set[str]:
        return {c.code for c in self.qualification_codes}


@dataclass(slots=True)
class Qualification:
    """Official qualification code entry from OSYM/government tables."""

    level: str  # 'ortaogretim', 'onlisans', 'lisans'
    code: str
    education_condition_raw: str
    field_code: str | None = None
    branch_no: str | None = None
    field_branch_name: str | None = None
    program_names_derived: list[str] = field(default_factory=list)
    graduate_field_codes: list[str] = field(default_factory=list)
    source_version: str = "t1d03072026"
    id: int | None = None


@dataclass(slots=True)
class JobPosition:
    """Sub-position / quota within a job posting."""

    title: str
    id: int | None = None
    job_id: int | None = None
    source_position_id: str | None = None
    education_level: str | None = None
    education_condition_tree: dict[str, Any] | None = None
    kpss_type: str | None = None
    kpss_min_score: float | None = None
    kpss_year: int | None = None
    quota: int | None = None
    city: str | None = None
    general_conditions: str | None = None
    field_statuses: dict[str, str] = field(default_factory=dict)
    source_evidences: list[SourceEvidence] = field(default_factory=list)
    qualification_codes: list[str] = field(default_factory=list)


@dataclass(slots=True)
class Job:
    """Job recruitment advertisement model."""

    source_job_id: str
    title: str
    institution: str
    source_hash: str
    raw_data: str
    application_start: str | None = None
    application_end: str | None = None
    link: str | None = None
    is_quarantined: bool = False
    quarantine_reason: str | None = None
    id: int | None = None
    created_at: str | None = None
    updated_at: str | None = None
    positions: list[JobPosition] = field(default_factory=list)


@dataclass(slots=True)
class MatchResult:
    """Evaluation result comparing a user profile against a job posting."""

    status: MatchingStatus
    position_title: str
    matched_fields: list[str] = field(default_factory=list)
    conflicted_fields: list[str] = field(default_factory=list)
    unverified_fields: list[str] = field(default_factory=list)
    uncontrolled_conditions: list[str] = field(default_factory=list)
    explanation: str = ""
