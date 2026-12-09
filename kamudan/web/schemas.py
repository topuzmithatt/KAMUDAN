"""Pydantic request/response schemas for the KAMUDAN Web API."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, Field


class KpssRecordInput(BaseModel):
    kpss_year: int = Field(..., ge=2000, le=2035)
    kpss_type: str | None = None
    kpss_score: float | None = Field(default=None, ge=0.0, le=100.0)


class KeywordFiltersInput(BaseModel):
    exclude: list[str] = Field(default_factory=list)
    prefer: list[str] = Field(default_factory=list)


class ProfilePayload(BaseModel):
    education_level: str = "lisans"
    high_school_type: str | None = None
    allow_general: bool = True
    programs: list[Any] = Field(default_factory=list)
    qualification_codes: list[Any] = Field(default_factory=list)
    kpss_records: list[KpssRecordInput] = Field(default_factory=list)
    all_cities: bool = True
    cities: list[str] = Field(default_factory=list)
    birth_year: int | None = Field(default=None, ge=1950, le=2015)
    has_yds: bool | None = None
    yds_score: float | None = Field(default=None, ge=0.0, le=100.0)
    driver_licenses: list[str] | None = None
    gender: str | None = None
    experience_years: int | None = Field(default=None, ge=0, le=50)
    accepts_shift: bool | None = None
    accepts_travel: bool | None = None
    military_status: str | None = None
    is_formal_student: bool | None = None
    height_cm: int | None = Field(default=None, ge=120, le=230)
    weight_kg: int | None = Field(default=None, ge=35, le=200)
    certificates: list[str] | None = None
    is_disabled: bool = False
    is_ex_convict: bool = False
    keyword_filters: KeywordFiltersInput | None = None


class GuestEvaluateRequest(BaseModel):
    profile: ProfilePayload
    tab: str = "matched"
    q: str = ""
    city: str = ""
    source: str = ""
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=20, ge=1, le=100)
    actions: dict[str, list[str]] | None = None


class GuestCalendarRequest(BaseModel):
    profile: ProfilePayload | None = None
    actions: dict[str, list[str]] | None = None


class PositionActionRequest(BaseModel):
    action: Literal["save", "apply", "hide", "clear"]


class PositionNoteRequest(BaseModel):
    note: str = Field(default="", max_length=500)


class NotificationSettingsUpdate(BaseModel):
    enabled: bool | None = None
    include_uncertain: bool | None = None
    remind_deadline: bool | None = None
    digest_mode: Literal["off", "daily", "weekly"] | None = None


class TelegramVerifyRequest(BaseModel):
    code: str = Field(..., min_length=4, max_length=12)
    import_guest_profile: bool = False
    guest_profile: ProfilePayload | None = None

