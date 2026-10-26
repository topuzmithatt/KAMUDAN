"""Tests for real Kariyer Kapısı feed parsing, adapter functions, and matching rules."""

import json
from pathlib import Path
import pytest

from kamudan.matching import MatchingEngine
from kamudan.models import (
    Job,
    JobPosition,
    MatchingStatus,
    Profile,
    UserCity,
    UserKPSS,
    UserProgram,
    UserQualificationCode,
)
from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter, to_iso_date
from kamudan.scrapers.text_parser import PositionTextParser


@pytest.fixture
def adapter() -> KariyerKapisiAdapter:
    return KariyerKapisiAdapter()


@pytest.fixture
def real_fixtures_dir() -> Path:
    return Path(__file__).resolve().parent / "fixtures" / "gercek"


def test_date_iso_normalization():
    """to_iso_date normalizes various date strings to standard ISO 8601."""
    assert to_iso_date("2026-10-14T08:30:00") == "2026-10-14T08:30:00"
    assert to_iso_date("14.10.2026 08:30:00") == "2026-10-14T08:30:00"
    assert to_iso_date("14/10/2026 08:30") == "2026-10-14T08:30:00"
    assert to_iso_date("14.10.2026") == "2026-10-14T00:00:00"
    assert to_iso_date(None) is None
    assert to_iso_date("") is None


def test_parse_list_from_real_fixture(adapter: KariyerKapisiAdapter, real_fixtures_dir: Path):
    """parse_list extracts and cleans job postings from GetIseAlimPage JSON feed."""
    list_file = real_fixtures_dir / "liste_yaniti.json"
    with open(list_file, "r", encoding="utf-8-sig") as f:
        raw_data = json.load(f)

    listings = adapter.parse_list(raw_data)
    assert len(listings) == 29

    # Verify Düzce entry in list
    duzce = next((item for item in listings if "DÜZCE" in item["kurum_adi"]), None)
    assert duzce is not None
    assert duzce["guid"] == "9a12db48-03c8-46f2-8276-adfec8e26efa"
    assert duzce["kurum_adi"] == "DÜZCE ÜNİVERSİTESİ REKTÖRLÜĞÜ"
    assert duzce["ilan_turu"] == "Sözleşmeli Personel İlanları"
    assert duzce["bas_tarih"] == "2026-10-14T08:30:00"
    assert duzce["bit_tarih"] == "2026-10-28T16:00:00"


def test_parse_preview_optional():
    """parse_preview cleans BBCode, extracts ilN_NO and eDevletServisURL."""
    adapter = KariyerKapisiAdapter()
    sample_preview = {
        "ilN_NO": "123456",
        "ilanMetni": "[justify][size=14pt]Test İlan Metni[/size][/justify]",
        "eDevletServisURL": "https://www.turkiye.gov.tr/sample",
        "kontenjan": 10,
    }
    parsed = adapter.parse_preview(sample_preview)
    assert parsed["ilN_NO"] == "123456"
    assert parsed["ilan_metni"] == "Test İlan Metni"
    assert parsed["edevlet_url"] == "https://www.turkiye.gov.tr/sample"
    assert parsed["kontenjan"] == 10


def test_parse_positions_definite_identity_policy(adapter: KariyerKapisiAdapter, real_fixtures_dir: Path):
    """parse_positions builds positions with definite identity '{ilan_guid}:{degerlemeAsamalariGuid}'."""
    altilanlar_file = real_fixtures_dir / "altilanlar_duzce.json"
    with open(altilanlar_file, "r", encoding="utf-8-sig") as f:
        raw_positions = json.load(f)

    ilan_guid = "9a12db48-03c8-46f2-8276-adfec8e26efa"
    positions = adapter.parse_positions(raw_positions, ilan_guid=ilan_guid)

    assert len(positions) == 18
    for pos in positions:
        assert pos.source_position_id is not None
        assert pos.source_position_id.startswith(f"{ilan_guid}:")
        assert pos.advertisement_title is not None
        assert pos.advertisement_title.startswith("202603")

    # Position 1: Büro Personeli
    pos1 = positions[0]
    assert pos1.source_position_id == f"{ilan_guid}:e59e67b4-36c6-4603-ba54-cfa559b80e20"
    assert pos1.title == "BÜRO PERSONELİ"
    assert pos1.education_level == "lisans"
    assert pos1.kpss_year == 2026
    assert pos1.kpss_type == "P3"
    assert pos1.quota == 2


def test_adapt_real_job(adapter: KariyerKapisiAdapter, real_fixtures_dir: Path):
    """adapt_real_job unites list item and positions into a complete Job entity."""
    with open(real_fixtures_dir / "liste_yaniti.json", "r", encoding="utf-8-sig") as f:
        raw_list = json.load(f)
    with open(real_fixtures_dir / "altilanlar_duzce.json", "r", encoding="utf-8-sig") as f:
        raw_positions = json.load(f)

    duzce_item = next(item for item in raw_list["searchIlan"] if "DÜZCE" in item["kurumAdi"])
    job, positions = adapter.adapt_real_job(
        list_item=duzce_item,
        positions_data=raw_positions,
        preview_data=None,
    )

    assert job.source_job_id == "9a12db48-03c8-46f2-8276-adfec8e26efa"
    assert job.institution == "DÜZCE ÜNİVERSİTESİ REKTÖRLÜĞÜ"
    assert job.application_start == "2026-10-14T08:30:00"
    assert job.application_end == "2026-10-28T16:00:00"
    assert len(positions) == 18


def test_no_higher_education_condition_matching(adapter: KariyerKapisiAdapter, real_fixtures_dir: Path):
    """
    Position with 'yükseköğretim mezunu olmamak' must result in UYUMSUZ for higher-ed candidates,
    and EŞLEŞİYOR for secondary-school candidates with matching KPSS.
    """
    with open(real_fixtures_dir / "altilanlar_duzce.json", "r", encoding="utf-8-sig") as f:
        raw_positions = json.load(f)

    # Position 5: Destek Personeli (Temizlik - Erkek)
    positions = adapter.parse_positions(raw_positions, ilan_guid="KK-DUZCE")
    pos5 = positions[4]
    assert pos5.advertisement_title.startswith("20260305")
    assert pos5.education_level == "ortaogretim"
    assert pos5.prohibit_higher_education is True
    assert pos5.kpss_year == 2024
    assert pos5.kpss_type == "P94"

    engine = MatchingEngine()

    # Candidate 1: Lisans graduate
    prof_lisans = Profile(
        user_id=1,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=1, program_name="İşletme")],
        qualification_codes=[UserQualificationCode(user_id=1, code="4431", source_type="program")],
        kpss_records=[UserKPSS(user_id=1, kpss_year=2024, kpss_type="P94", kpss_score=80.0)],
        cities=[UserCity(user_id=1, city_name="DÜZCE")],
    )
    res_lisans = engine.match(prof_lisans, pos5)
    assert res_lisans.status == MatchingStatus.UYUMSUZ
    assert "no_higher_education" in res_lisans.conflicted_fields
    assert "Yükseköğretim mezunu olmama şartı" in res_lisans.explanation

    # Candidate 2: Önlisans graduate
    prof_onlisans = Profile(
        user_id=2,
        education_level="onlisans",
        allow_general=True,
        programs=[UserProgram(user_id=2, program_name="İnşaat")],
        qualification_codes=[UserQualificationCode(user_id=2, code="3001", source_type="general_2001_3001_4001")],
        kpss_records=[UserKPSS(user_id=2, kpss_year=2024, kpss_type="P94", kpss_score=80.0)],
        cities=[UserCity(user_id=2, city_name="DÜZCE")],
    )
    res_onlisans = engine.match(prof_onlisans, pos5)
    assert res_onlisans.status == MatchingStatus.UYUMSUZ
    assert "no_higher_education" in res_onlisans.conflicted_fields

    # Candidate 3: Ortaöğretim graduate (pure high school)
    prof_ortaogretim = Profile(
        user_id=3,
        education_level="ortaogretim",
        allow_general=True,
        programs=[],
        qualification_codes=[UserQualificationCode(user_id=3, code="2001", source_type="general_2001_3001_4001")],
        kpss_records=[UserKPSS(user_id=3, kpss_year=2024, kpss_type="P94", kpss_score=75.0)],
        cities=[UserCity(user_id=3, city_name="DÜZCE")],
    )
    res_ortaogretim = engine.match(prof_ortaogretim, pos5)
    assert res_ortaogretim.status == MatchingStatus.ESLESIYOR
    assert "no_higher_education" not in res_ortaogretim.conflicted_fields


def test_eczaci_position_sinavsiz_asama_matching(adapter: KariyerKapisiAdapter, real_fixtures_dir: Path):
    """Position 10 (Eczacı) has sinavsizAsama=1, requiring pharmacy degree without KPSS."""
    with open(real_fixtures_dir / "altilanlar_duzce.json", "r", encoding="utf-8-sig") as f:
        raw_positions = json.load(f)

    positions = adapter.parse_positions(raw_positions, ilan_guid="KK-DUZCE")
    pos_eczaci = positions[9]
    assert "ECZACI" in pos_eczaci.advertisement_title
    assert pos_eczaci.education_level == "lisans"
    assert pos_eczaci.kpss_required is False
    assert "4591" in pos_eczaci.qualification_codes

    engine = MatchingEngine()

    # Eczacılık graduate WITHOUT any KPSS record
    prof_eczaci = Profile(
        user_id=10,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=10, program_name="Eczacılık")],
        qualification_codes=[UserQualificationCode(user_id=10, code="4591", source_type="program")],
        kpss_records=[],
        cities=[UserCity(user_id=10, city_name="TÜMÜ", is_all=True)],
    )

    res = engine.match(prof_eczaci, pos_eczaci)
    assert res.status == MatchingStatus.ESLESIYOR
    assert "kpss" not in res.unverified_fields
    assert "kpss" not in res.conflicted_fields


def test_kpss_year_type_mismatch_real_positions(adapter: KariyerKapisiAdapter, real_fixtures_dir: Path):
    """Position 1 (2026 P3) mismatches with user holding 2024 P93."""
    with open(real_fixtures_dir / "altilanlar_duzce.json", "r", encoding="utf-8-sig") as f:
        raw_positions = json.load(f)

    positions = adapter.parse_positions(raw_positions, ilan_guid="KK-DUZCE")
    pos1 = positions[0]
    assert pos1.kpss_year == 2026
    assert pos1.kpss_type == "P3"

    engine = MatchingEngine()
    prof_mismatch = Profile(
        user_id=20,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=20, program_name="İşletme")],
        qualification_codes=[UserQualificationCode(user_id=20, code="4431", source_type="program")],
        kpss_records=[UserKPSS(user_id=20, kpss_year=2024, kpss_type="P93", kpss_score=80.0)],
        cities=[UserCity(user_id=20, city_name="TÜMÜ", is_all=True)],
    )

    res = engine.match(prof_mismatch, pos1)
    assert res.status == MatchingStatus.UYUMSUZ
    assert "kpss" in res.conflicted_fields
    assert any("İlan 2026 P3 istiyor, kaydınız 2024 P93" in n for n in res.evidence_notes)


def test_hemsire_and_anestezi_matching(adapter: KariyerKapisiAdapter, real_fixtures_dir: Path):
    """Position 11 (Hemşire) and 12 (Anestezi) match eligible candidates."""
    with open(real_fixtures_dir / "altilanlar_duzce.json", "r", encoding="utf-8-sig") as f:
        raw_positions = json.load(f)

    positions = adapter.parse_positions(raw_positions, ilan_guid="KK-DUZCE")
    pos_hemsire = positions[10]
    pos_anestezi = positions[11]

    engine = MatchingEngine()

    # Hemşire candidate
    prof_hemsire = Profile(
        user_id=30,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=30, program_name="Hemşirelik")],
        qualification_codes=[UserQualificationCode(user_id=30, code="4605", source_type="program")],
        kpss_records=[UserKPSS(user_id=30, kpss_year=2026, kpss_type="P3", kpss_score=78.5)],
        cities=[UserCity(user_id=30, city_name="DÜZCE")],
    )
    res_h = engine.match(prof_hemsire, pos_hemsire)
    assert res_h.status == MatchingStatus.ESLESIYOR

    # Anestezi candidate
    prof_anestezi = Profile(
        user_id=31,
        education_level="onlisans",
        allow_general=True,
        programs=[UserProgram(user_id=31, program_name="Anestezi")],
        qualification_codes=[UserQualificationCode(user_id=31, code="3007", source_type="program")],
        kpss_records=[UserKPSS(user_id=31, kpss_year=2024, kpss_type="P93", kpss_score=81.0)],
        cities=[UserCity(user_id=31, city_name="DÜZCE")],
    )
    res_a = engine.match(prof_anestezi, pos_anestezi)
    assert res_a.status == MatchingStatus.ESLESIYOR


def test_synthetic_no_higher_education_fixture():
    """Verify synthetic fixture sentetik_no_higher_education.json parses and matches correctly."""
    fixture_path = Path(__file__).resolve().parent / "fixtures" / "sentetik_no_higher_education.json"
    assert fixture_path.exists()

    with open(fixture_path, "r", encoding="utf-8") as f:
        data = json.load(f)

    adapter = KariyerKapisiAdapter()
    positions = adapter.parse_positions(data, ilan_guid="SENTETIK-NO-HIGHER")
    assert len(positions) == 1
    pos = positions[0]

    assert pos.prohibit_higher_education is True
    assert pos.education_level == "ortaogretim"
    assert "2001" in pos.qualification_codes

    engine = MatchingEngine()
    prof_lisans = Profile(
        user_id=50,
        education_level="lisans",
        allow_general=True,
        programs=[],
        kpss_records=[UserKPSS(user_id=50, kpss_year=2024, kpss_type="P94")],
        cities=[UserCity(user_id=50, city_name="ANKARA")],
    )
    res = engine.match(prof_lisans, pos)
    assert res.status == MatchingStatus.UYUMSUZ
    assert "no_higher_education" in res.conflicted_fields
