"""Tests verifying full parsing of the 18 real Kariyer Kapısı positions."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from kamudan.education_conditions import ConditionNodeType
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter
from kamudan.services.qualification_service import QualificationService

REAL_FIXTURE_PATH = Path(__file__).parent / "fixtures" / "ornek_ilan_pozisyonlari.json"


@pytest.fixture(scope="module")
def real_positions_data() -> list[dict]:
    with open(REAL_FIXTURE_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def adapter(test_db: Path) -> KariyerKapisiAdapter:
    q_repo = QualificationRepository(test_db)
    service = QualificationService(repo=q_repo)
    service.import_all()
    return KariyerKapisiAdapter(qualification_repo=q_repo)


def test_parse_all_18_positions(real_positions_data: list[dict], adapter: KariyerKapisiAdapter):
    """The adapter must successfully parse all 18 positions without dropping any."""
    job, positions = adapter.adapt_job(real_positions_data, fallback_job_id="KK-DUZCE-01")

    assert len(positions) == 18
    assert job.source_job_id == "KK-DUZCE-01"

    # Total quota across all 18 positions must equal 153
    total_quota = sum(p.quota or 0 for p in positions)
    assert total_quota == 153


def test_position_0_multiple_programs_is_unresolved(real_positions_data: list[dict], adapter: KariyerKapisiAdapter):
    """
    Position 0 (Büro Personeli) combines multiple distinct programs (İşletme, İktisat, Muhasebe)
    that span multiple qualification codes. The specification mandates it must be UNRESOLVED.
    """
    _, positions = adapter.adapt_job(real_positions_data)
    pos0 = positions[0]

    assert pos0.title == "BÜRO PERSONELİ"
    assert pos0.education_level == "lisans"
    assert pos0.kpss_type == "P3"
    assert pos0.kpss_year == 2026
    assert pos0.quota == 2

    # Must be UNRESOLVED and must NOT have invented qualification codes
    tree = pos0.education_condition_tree
    assert tree is not None
    assert tree["node_type"] == ConditionNodeType.UNRESOLVED.value
    assert pos0.qualification_codes == []


def test_destek_personeli_2001(real_positions_data: list[dict], adapter: KariyerKapisiAdapter):
    """Positions 4 and 5 ('herhangi bir ortaöğretim') must assign code 2001."""
    _, positions = adapter.adapt_job(real_positions_data)

    for idx in (4, 5):
        pos = positions[idx]
        assert pos.education_level == "ortaogretim"
        assert pos.qualification_codes == ["2001"]
        assert pos.kpss_type == "P94"
        assert pos.kpss_year == 2024
        # Structured condition: Yükseköğretim mezunu olmamak
        gen = json.loads(pos.general_conditions or "{}")
        assert gen["no_higher_education"] is True


def test_imam_hatip_2049(real_positions_data: list[dict], adapter: KariyerKapisiAdapter):
    """Position 6 ('İmam Hatip Bölümü') must assign code 2049."""
    _, positions = adapter.adapt_job(real_positions_data)
    pos6 = positions[6]

    assert pos6.education_level == "ortaogretim"
    assert pos6.qualification_codes == ["2049"]
    assert pos6.kpss_type == "P94"
    assert pos6.kpss_year == 2024
    gen = json.loads(pos6.general_conditions or "{}")
    assert gen["gender"] == "ERKEK"
    assert gen["no_higher_education"] is True


def test_koruma_guvenlik_3001(real_positions_data: list[dict], adapter: KariyerKapisiAdapter):
    """Positions 7 and 8 ('herhangi bir önlisans') must assign code 3001."""
    _, positions = adapter.adapt_job(real_positions_data)

    for idx in (7, 8):
        pos = positions[idx]
        assert pos.education_level == "onlisans"
        assert pos.qualification_codes == ["3001"]
        assert pos.kpss_type == "P93"
        assert pos.kpss_year == 2024
        gen = json.loads(pos.general_conditions or "{}")
        assert gen["gender"] == "ERKEK"
        assert gen["height_weight"] is not None


def test_eczaci_no_kpss(real_positions_data: list[dict], adapter: KariyerKapisiAdapter):
    """Position 9 (Eczacı) has sinavsizAsama=1 and 'KPSS şartı aranmamaktadır', so KPSS is not required."""
    _, positions = adapter.adapt_job(real_positions_data)
    pos9 = positions[9]

    assert pos9.title == "ECZACI"
    assert pos9.education_level == "lisans"
    assert pos9.qualification_codes == ["4591"]
    assert pos9.kpss_type is None
    assert pos9.kpss_year is None


def test_no_higher_education_condition(real_positions_data: list[dict], adapter: KariyerKapisiAdapter):
    """Technicians and support personnel must have structured 'no_higher_education' condition flag set."""
    _, positions = adapter.adapt_job(real_positions_data)

    # Positions 2, 3 (Teknisyen) and 4, 5, 6 (Destek Personeli)
    for idx in (2, 3, 4, 5, 6):
        pos = positions[idx]
        gen = json.loads(pos.general_conditions or "{}")
        assert gen["no_higher_education"] is True


def test_all_18_positions_titles_and_quotas_explicit_values(
    real_positions_data: list[dict],
    adapter: KariyerKapisiAdapter,
):
    """
    Explicitly test each position's title and quota against the hardcoded expected values
    specified directly by the user (NOT loaded from the JSON).
    Titles in order:
      BÜRO PERSONELİ, MÜHENDİS, TEKNİSYEN, TEKNİSYEN, DESTEK PERSONELİ, DESTEK PERSONELİ,
      DESTEK PERSONELİ, KORUMA VE GÜVENLİK GÖREVLİSİ, KORUMA VE GÜVENLİK GÖREVLİSİ, ECZACI,
      HEMŞİRE, SAĞLIK TEKNİKERİ (7 adet).
    Quotas in order:
      [2, 1, 1, 1, 17, 22, 1, 2, 3, 1, 86, 5, 3, 2, 2, 2, 1, 1]
    """
    expected_titles = [
        "BÜRO PERSONELİ",
        "MÜHENDİS",
        "TEKNİSYEN",
        "TEKNİSYEN",
        "DESTEK PERSONELİ",
        "DESTEK PERSONELİ",
        "DESTEK PERSONELİ",
        "KORUMA VE GÜVENLİK GÖREVLİSİ",
        "KORUMA VE GÜVENLİK GÖREVLİSİ",
        "ECZACI",
        "HEMŞİRE",
        "SAĞLIK TEKNİKERİ",
        "SAĞLIK TEKNİKERİ",
        "SAĞLIK TEKNİKERİ",
        "SAĞLIK TEKNİKERİ",
        "SAĞLIK TEKNİKERİ",
        "SAĞLIK TEKNİKERİ",
        "SAĞLIK TEKNİKERİ",
    ]
    expected_quotas = [2, 1, 1, 1, 17, 22, 1, 2, 3, 1, 86, 5, 3, 2, 2, 2, 1, 1]

    _, positions = adapter.adapt_job(real_positions_data)

    assert len(positions) == 18
    actual_titles = [p.title for p in positions]
    actual_quotas = [p.quota for p in positions]

    assert actual_titles == expected_titles
    assert actual_quotas == expected_quotas


def test_hemsire_three_programs_resolution(
    real_positions_data: list[dict],
    adapter: KariyerKapisiAdapter,
):
    """
    Position 11 (Hemşire) has three program names in its condition:
      1. Hemşirelik
      2. Hemşirelik ve Sağlık Hizmetleri
      3. Sağlık Memurluğu
    Each candidate must be searched individually in qualifications table.
    Since all three map to 4605, it cleanly resolves to code 4605.
    """
    _, positions = adapter.adapt_job(real_positions_data)
    pos11 = positions[10]

    assert pos11.title == "HEMŞİRE"
    assert pos11.quota == 86
    assert pos11.education_level == "lisans"
    assert pos11.kpss_type == "P3"
    assert pos11.kpss_year == 2026
    assert pos11.qualification_codes == ["4605"]
    assert pos11.field_statuses.get("education_code") == "verified"


def test_all_18_positions_qualification_codes(
    real_positions_data: list[dict],
    adapter: KariyerKapisiAdapter,
):
    """Verify that all parsed codes match actual ÖSYM codes without dropping or hallucinating."""
    _, positions = adapter.adapt_job(real_positions_data)

    # Pos 1: UNRESOLVED disparate programs
    assert positions[0].qualification_codes == []
    assert positions[0].education_condition_tree["node_type"] == "UNRESOLVED"

    # Pos 2: Makine Mühendisliği -> 4639
    assert positions[1].qualification_codes == ["4639"]

    # Pos 3: İnşaat Teknolojisi -> 2051
    assert positions[2].qualification_codes == ["2051"]

    # Pos 4: Tesisat Teknolojisi -> 2111
    assert positions[3].qualification_codes == ["2111"]

    # Pos 5, 6: Herhangi bir ortaöğretim -> 2001
    assert positions[4].qualification_codes == ["2001"]
    assert positions[5].qualification_codes == ["2001"]

    # Pos 7: İmam Hatip -> 2049
    assert positions[6].qualification_codes == ["2049"]

    # Pos 8, 9: Herhangi bir önlisans -> 3001
    assert positions[7].qualification_codes == ["3001"]
    assert positions[8].qualification_codes == ["3001"]

    # Pos 10: Eczacılık -> 4591
    assert positions[9].qualification_codes == ["4591"]

    # Pos 11: Hemşirelik -> 4605
    assert positions[10].qualification_codes == ["4605"]

    # Pos 12-18: Sağlık Teknikerleri
    assert positions[11].qualification_codes == ["3007"]  # Anestezi
    assert positions[12].qualification_codes == ["3008"]  # Eczane
    assert positions[13].qualification_codes == ["3041"]  # Elektronörofizyoloji
    assert positions[14].qualification_codes == ["3037"]  # Tıbbi Görüntüleme / Radyoloji
    assert positions[15].qualification_codes == ["3023"]  # Tıbbi Laboratuvar
    assert positions[16].qualification_codes == ["3057"]  # Diyaliz
    assert positions[17].qualification_codes == ["3005"]  # İlk ve Acil Yardım
