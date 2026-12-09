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
class UserKPSS:
    """A user KPSS exam score record."""

    user_id: int
    kpss_year: int
    kpss_type: str | None = None  # e.g. 'P3', 'P93', 'P94'
    kpss_score: float | None = None
    id: int | None = None
    created_at: str | None = None


@dataclass(slots=True)
class Profile:
    """User profile containing educational, exam, and location preferences."""

    user_id: int
    education_level: str  # 'ortaogretim', 'onlisans', 'lisans', 'yuksek_lisans', 'doktora'
    high_school_type: str | None = None  # 'duz', 'meslek' (for ortaogretim)
    kpss_year: int | None = None  # Deprecated legacy field; synced to kpss_records
    kpss_score: float | None = None  # Deprecated legacy field; synced to kpss_records
    allow_general: bool = True
    programs: list[UserProgram] = field(default_factory=list)
    cities: list[UserCity] = field(default_factory=list)
    qualification_codes: list[UserQualificationCode] = field(default_factory=list)
    kpss_records: list[UserKPSS] = field(default_factory=list)
    created_at: str | None = None
    updated_at: str | None = None
    birth_year: int | None = None
    has_yds: bool | None = None  # None=belirtilmedi, False=YDS yok, True=var
    yds_score: float | None = None
    driver_licenses: list[str] | None = None  # None=belirtilmedi, []=ehliyet yok, ["B", ...]=sınıflar
    gender: str | None = None  # None=belirtilmedi, 'erkek', 'kadin'
    experience_years: int | None = None  # None=belirtilmedi, 0, 1, 2, ...
    accepts_shift: bool | None = None  # None=belirtilmedi, True=kabul, False=istemiyor
    accepts_travel: bool | None = None  # None=belirtilmedi, True=kabul, False=istemiyor
    military_status: str | None = None  # None=belirtilmedi, 'yapildi_muaf', 'tecilli', 'yapilmadi'
    is_formal_student: bool | None = None  # None=belirtilmedi, True=örgün öğrenci, False=değil
    height_cm: int | None = None  # None=belirtilmedi, e.g. 175
    weight_kg: int | None = None  # None=belirtilmedi, e.g. 72
    certificates: list[str] | None = None  # None=belirtilmedi, []=yok, ['meb_bilgisayar', 'ozel_guvenlik_silahli', ...]

    def __post_init__(self) -> None:
        if not self.kpss_records and self.kpss_year is not None:
            self.kpss_records = [
                UserKPSS(
                    user_id=self.user_id,
                    kpss_year=self.kpss_year,
                    kpss_type=None,
                    kpss_score=self.kpss_score,
                )
            ]
        elif self.kpss_records:
            if self.kpss_year is None:
                self.kpss_year = self.kpss_records[0].kpss_year
            if self.kpss_score is None:
                self.kpss_score = self.kpss_records[0].kpss_score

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
class UncontrolledCondition:
    """A condition not verified automatically (e.g. gender, physical, certificate, shift)."""

    type: str
    raw_text: str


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
    prohibit_higher_education: bool = False
    is_education_unresolved: bool = False
    kpss_required: bool = True
    uncontrolled_conditions: list[UncontrolledCondition] = field(default_factory=list)
    advertisement_title: str | None = None
    is_external_reference: bool = False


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
    ilan_no: str | None = None
    ilan_turu: str | None = None
    birim_adi: str | None = None
    edevlet_url: str | None = None
    apply_url: str | None = None

    @property
    def source(self) -> str:
        """Canonical source identifier ('sbb_kamuilan' or 'kariyer_kapisi')."""
        if self.raw_data:
            try:
                payload = json.loads(self.raw_data)
                if isinstance(payload, dict) and payload.get("source"):
                    return str(payload["source"])
            except (json.JSONDecodeError, TypeError):
                pass
        if (self.source_job_id or "").startswith("sbb:"):
            return "sbb_kamuilan"
        return "kariyer_kapisi"

    @property
    def external_id(self) -> str:
        return self.source_job_id

    @property
    def source_url(self) -> str | None:
        return self.link

    @property
    def is_active(self) -> bool:
        """Return False if explicitly flagged inactive (e.g. archive) or application_end is in the past."""
        if self.raw_data:
            try:
                payload = json.loads(self.raw_data)
                if isinstance(payload, dict) and payload.get("is_active") is False:
                    return False
            except (json.JSONDecodeError, TypeError):
                pass
        if not self.application_end or not str(self.application_end).strip():
            return True
        import datetime as _dt

        raw = str(self.application_end).strip()
        try:
            if len(raw) == 10 and raw[4] == "-" and raw[7] == "-":
                end_date = _dt.date.fromisoformat(raw)
                return end_date >= _dt.date.today()
            dt = _dt.datetime.fromisoformat(raw.replace("Z", "+00:00")).replace(tzinfo=None)
            return dt.date() >= _dt.date.today()
        except ValueError:
            return True


@dataclass(slots=True)
class MatchResult:
    """Evaluation result comparing a user profile against a job posting."""

    status: MatchingStatus
    position_title: str
    matched_fields: list[str] = field(default_factory=list)
    conflicted_fields: list[str] = field(default_factory=list)
    unverified_fields: list[str] = field(default_factory=list)
    uncontrolled_conditions: list[Any] = field(default_factory=list)
    explanation: str = ""
    is_general_quota_disallowed: bool = False
    evidence_notes: list[str] = field(default_factory=list)
    near_miss_reasons: list[str] = field(default_factory=list)

    @property
    def conflicting_fields(self) -> list[str]:
        return self.conflicted_fields

