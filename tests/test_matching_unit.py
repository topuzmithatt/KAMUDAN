"""Unit tests for matching engine (kamudan/matching.py)."""

from __future__ import annotations

import pytest
from kamudan.matching import MatchingEngine
from kamudan.models import (
    FieldStatus,
    JobPosition,
    MatchingStatus,
    Profile,
    SourceEvidence,
    UncontrolledCondition,
    UserCity,
    UserKPSS,
    UserProgram,
    UserQualificationCode,
)


@pytest.fixture
def base_profile() -> Profile:
    """Fixture providing a base lisans user profile."""
    return Profile(
        user_id=123,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=123, program_name="Bilgisayar Mühendisliği")],
        qualification_codes=[UserQualificationCode(user_id=123, code="4531", source_type="program")],
        kpss_records=[UserKPSS(user_id=123, kpss_year=2024, kpss_type="P3", kpss_score=85.0)],
        cities=[UserCity(user_id=123, city_name="ANKARA")],
    )


def test_matching_prohibit_higher_education_yields_uyumsuz_for_higher_degrees():
    """Positions prohibiting higher education must yield UYUMSUZ for önlisans, lisans, and graduate users."""
    engine = MatchingEngine()
    pos = JobPosition(
        title="Temizlik Görevlisi",
        education_level="ortaogretim",
        prohibit_higher_education=True,
        qualification_codes=["2001"],
        kpss_type="P94",
        kpss_year=2024,
        city="ANKARA",
    )

    # 1. Önlisans user -> UYUMSUZ
    prof_onlisans = Profile(
        user_id=1,
        education_level="onlisans",
        kpss_records=[UserKPSS(user_id=1, kpss_year=2024, kpss_type="P94", kpss_score=80.0)],
        cities=[UserCity(user_id=1, city_name="ANKARA")],
    )
    res_onlisans = engine.match(prof_onlisans, pos)
    assert res_onlisans.status == MatchingStatus.UYUMSUZ
    assert "no_higher_education" in res_onlisans.conflicted_fields
    assert any("yükseköğretim" in n.lower() for n in res_onlisans.evidence_notes)

    # 2. Lisans user -> UYUMSUZ
    prof_lisans = Profile(
        user_id=2,
        education_level="lisans",
        kpss_records=[UserKPSS(user_id=2, kpss_year=2024, kpss_type="P94", kpss_score=80.0)],
        cities=[UserCity(user_id=2, city_name="ANKARA")],
    )
    res_lisans = engine.match(prof_lisans, pos)
    assert res_lisans.status == MatchingStatus.UYUMSUZ
    assert "no_higher_education" in res_lisans.conflicted_fields

    # 3. Ortaöğretim user -> EŞLEŞİYOR (not prohibited)
    prof_orta = Profile(
        user_id=3,
        education_level="ortaogretim",
        qualification_codes=[UserQualificationCode(user_id=3, code="2001", source_type="general")],
        kpss_records=[UserKPSS(user_id=3, kpss_year=2024, kpss_type="P94", kpss_score=80.0)],
        cities=[UserCity(user_id=3, city_name="ANKARA")],
    )
    res_orta = engine.match(prof_orta, pos)
    assert res_orta.status == MatchingStatus.ESLESIYOR


def test_education_level_difference_without_prohibition_clause_is_belirsiz():
    """Education level hierarchy: user level below position is UYUMSUZ; user level above is BELİRSİZ."""
    engine = MatchingEngine()
    pos_lisans = JobPosition(
        title="Mühendis",
        education_level="lisans",
        qualification_codes=["4531"],
        kpss_type="P3",
        kpss_year=2024,
        city="ANKARA",
    )
    # 1. User is önlisans (below lisans) -> UYUMSUZ
    prof_onlisans = Profile(
        user_id=4,
        education_level="onlisans",
        qualification_codes=[UserQualificationCode(user_id=4, code="3249", source_type="program")],
        kpss_records=[UserKPSS(user_id=4, kpss_year=2024, kpss_type="P3", kpss_score=85.0)],
        cities=[UserCity(user_id=4, city_name="ANKARA")],
    )
    res_below = engine.match(prof_onlisans, pos_lisans)
    assert res_below.status == MatchingStatus.UYUMSUZ
    assert "education_level" in res_below.conflicted_fields
    assert "Eğitim düzeyiniz ilanın istediği düzeyin altında" in res_below.explanation

    # 2. User is lisans, position is önlisans (higher) -> BELİRSİZ
    pos_onlisans = JobPosition(
        title="Tekniker",
        education_level="onlisans",
        qualification_codes=["3249"],
        kpss_type="P93",
        kpss_year=2024,
        city="ANKARA",
    )
    prof_lisans = Profile(
        user_id=5,
        education_level="lisans",
        qualification_codes=[UserQualificationCode(user_id=5, code="4531", source_type="program")],
        kpss_records=[UserKPSS(user_id=5, kpss_year=2024, kpss_type="P93", kpss_score=85.0)],
        cities=[UserCity(user_id=5, city_name="ANKARA")],
    )
    res_above = engine.match(prof_lisans, pos_onlisans)
    assert res_above.status == MatchingStatus.BELIRSIZ
    assert "education_level" in res_above.unverified_fields


def test_unresolved_position_programs_can_never_be_eslesiyor(base_profile: Profile):
    """If a position's educational requirements are UNRESOLVED, match status can at best be BELİRSİZ."""
    engine = MatchingEngine()
    pos = JobPosition(
        title="Uzman Yardımcısı",
        education_level="lisans",
        is_education_unresolved=True,
        qualification_codes=[],
        kpss_type="P3",
        kpss_year=2024,
        city="ANKARA",
    )
    res = engine.match(base_profile, pos)
    assert res.status == MatchingStatus.BELIRSIZ
    assert res.status != MatchingStatus.ESLESIYOR
    assert "education" in res.unverified_fields


def test_kpss_year_and_type_matching(base_profile: Profile):
    """KPSS year and type matching with strict and mismatch cases."""
    engine = MatchingEngine()

    # 1. Matching (2024 P3) -> ESLESIYOR
    pos_match = JobPosition(
        title="Yazılımcı",
        education_level="lisans",
        qualification_codes=["4531"],
        kpss_type="P3",
        kpss_year=2024,
        kpss_min_score=70.0,
        city="ANKARA",
    )
    res_match = engine.match(base_profile, pos_match)
    assert res_match.status == MatchingStatus.ESLESIYOR

    # 2. Year mismatch (Position requires 2022 P3, strict mode) -> UYUMSUZ
    pos_year_diff = JobPosition(
        title="Yazılımcı",
        education_level="lisans",
        qualification_codes=["4531"],
        kpss_type="P3",
        kpss_year=2022,
        city="ANKARA",
    )
    res_year = engine.match(base_profile, pos_year_diff)
    assert res_year.status == MatchingStatus.UYUMSUZ
    assert "kpss" in res_year.conflicted_fields

    # 3. Type mismatch (Position requires P1, user has P3) -> UYUMSUZ
    pos_type_diff = JobPosition(
        title="Yazılımcı",
        education_level="lisans",
        qualification_codes=["4531"],
        kpss_type="P1",
        kpss_year=2024,
        city="ANKARA",
    )
    res_type = engine.match(base_profile, pos_type_diff)
    assert res_type.status == MatchingStatus.UYUMSUZ
    assert "kpss" in res_type.conflicted_fields


def test_kpss_min_score_threshold(base_profile: Profile):
    """KPSS minimum score threshold checks: higher matches, lower is UYUMSUZ, missing score is BELİRSİZ."""
    engine = MatchingEngine()

    # 1. User score (85.0) < position required (90.0) -> UYUMSUZ
    pos_high_score = JobPosition(
        title="Mühendis",
        education_level="lisans",
        qualification_codes=["4531"],
        kpss_type="P3",
        kpss_year=2024,
        kpss_min_score=90.0,
        city="ANKARA",
    )
    res_low = engine.match(base_profile, pos_high_score)
    assert res_low.status == MatchingStatus.UYUMSUZ
    assert "kpss_score" in res_low.conflicted_fields

    # 2. User has no score (puansız) -> BELİRSİZ
    prof_no_score = Profile(
        user_id=124,
        education_level="lisans",
        qualification_codes=[UserQualificationCode(user_id=124, code="4531", source_type="program")],
        kpss_records=[UserKPSS(user_id=124, kpss_year=2024, kpss_type="P3", kpss_score=None)],
        cities=[UserCity(user_id=124, city_name="ANKARA")],
    )
    res_no_score = engine.match(prof_no_score, pos_high_score)
    assert res_no_score.status == MatchingStatus.BELIRSIZ
    assert "kpss_score" in res_no_score.unverified_fields


def test_kpss_not_required_is_neutral(base_profile: Profile):
    """Positions without KPSS requirement (e.g. Eczacı) must evaluate KPSS as neutral."""
    engine = MatchingEngine()
    pos_no_kpss = JobPosition(
        title="Eczacı",
        education_level="lisans",
        qualification_codes=["4531"],  # Test with user code
        kpss_required=False,
        city="ANKARA",
    )
    # User with NO KPSS records at all
    prof_empty_kpss = Profile(
        user_id=125,
        education_level="lisans",
        qualification_codes=[UserQualificationCode(user_id=125, code="4531", source_type="program")],
        kpss_records=[],
        cities=[UserCity(user_id=125, city_name="ANKARA")],
    )
    res = engine.match(prof_empty_kpss, pos_no_kpss)
    assert res.status == MatchingStatus.ESLESIYOR
    assert "kpss" not in res.matched_fields


def test_city_matching_rules(base_profile: Profile):
    """City matching: matches if any city overlaps, UYUMSUZ if none, BELİRSİZ if missing."""
    engine = MatchingEngine()

    # 1. Matching city
    pos_ankara = JobPosition(
        title="Mühendis",
        education_level="lisans",
        qualification_codes=["4531"],
        kpss_type="P3",
        kpss_year=2024,
        city="ANKARA, İZMİR",
    )
    res_city = engine.match(base_profile, pos_ankara)
    assert res_city.status == MatchingStatus.ESLESIYOR

    # 2. Conflicting city -> UYUMSUZ
    pos_bursa = JobPosition(
        title="Mühendis",
        education_level="lisans",
        qualification_codes=["4531"],
        kpss_type="P3",
        kpss_year=2024,
        city="BURSA",
    )
    res_mismatch = engine.match(base_profile, pos_bursa)
    assert res_mismatch.status == MatchingStatus.UYUMSUZ
    assert "city" in res_mismatch.conflicting_fields

    # 3. Missing city -> city field is BELİRSİZ (in unverified_fields)
    pos_no_city = JobPosition(
        title="Mühendis",
        education_level="lisans",
        qualification_codes=["4531"],
        kpss_type="P3",
        kpss_year=2024,
        city=None,
    )
    res_no_city = engine.match(base_profile, pos_no_city)
    assert "city" in res_no_city.unverified_fields
    # Since education and KPSS (critical fields) match, overall status is ESLESIYOR (Rule 6)
    assert res_no_city.status == MatchingStatus.ESLESIYOR

    # 4. User with "Tümü" matches any city
    prof_all_cities = Profile(
        user_id=126,
        education_level="lisans",
        qualification_codes=[UserQualificationCode(user_id=126, code="4531", source_type="program")],
        kpss_records=[UserKPSS(user_id=126, kpss_year=2024, kpss_type="P3", kpss_score=85.0)],
        cities=[UserCity(user_id=126, city_name="TÜMÜ", is_all=True)],
    )
    res_all = engine.match(prof_all_cities, pos_bursa)
    assert res_all.status == MatchingStatus.ESLESIYOR


def test_allow_general_flag_disallows_general_quotas(base_profile: Profile):
    """When allow_general=False, positions with general codes 2001/3001/4001 are marked with is_general_quota_disallowed."""
    engine = MatchingEngine()
    pos_gen = JobPosition(
        title="Büro Personeli",
        education_level="lisans",
        qualification_codes=["4001"],
        kpss_type="P3",
        kpss_year=2024,
        city="ANKARA",
    )

    # 1. User with allow_general = False
    base_profile.allow_general = False
    res = engine.match(base_profile, pos_gen)
    assert res.is_general_quota_disallowed is True

    # 2. User with allow_general = True
    base_profile.allow_general = True
    res2 = engine.match(base_profile, pos_gen)
    assert res2.is_general_quota_disallowed is False


def test_uncontrolled_conditions_never_alter_match_status(base_profile: Profile):
    """
    Uncontrolled conditions (gender, height/weight, shift, documents, health, age)
    MUST NEVER alter the match status; they must be structured in uncontrolled_conditions.
    """
    engine = MatchingEngine()
    pos = JobPosition(
        title="Güvenlik Görevlisi",
        education_level="lisans",
        qualification_codes=["4531"],
        kpss_type="P3",
        kpss_year=2024,
        city="ANKARA",
        uncontrolled_conditions=[
            UncontrolledCondition(type="gender", raw_text="Erkek olmak"),
            UncontrolledCondition(type="height_weight", raw_text="170 cm boyunda olmak"),
            UncontrolledCondition(type="document_or_certificate", raw_text="Silahlı özel güvenlik kartı"),
            UncontrolledCondition(type="shift", raw_text="Vardiyalı çalışmaya engel hali bulunmamak"),
        ],
    )
    res = engine.match(base_profile, pos)
    assert res.status == MatchingStatus.ESLESIYOR
    assert len(res.uncontrolled_conditions) == 4
    cond_types = {c.type for c in res.uncontrolled_conditions}
    assert "gender" in cond_types
    assert "height_weight" in cond_types


def test_match_explanation_never_uses_forbidden_phrase(base_profile: Profile):
    """The forbidden phrase 'Kesinlikle uygun' must NEVER appear anywhere in MatchResult explanation."""
    engine = MatchingEngine()
    pos = JobPosition(
        title="Mühendis",
        education_level="lisans",
        qualification_codes=["4531"],
        kpss_type="P3",
        kpss_year=2024,
        city="ANKARA",
    )
    res = engine.match(base_profile, pos)
    assert "kesinlikle uygun" not in res.explanation.lower()
    assert "profil bilgilerinize göre eşleşiyor" in res.explanation.lower()
