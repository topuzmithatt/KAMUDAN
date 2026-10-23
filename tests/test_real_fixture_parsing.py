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
