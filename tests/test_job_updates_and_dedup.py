"""Tests verifying job updates, deduplication, quarantine, and synthetic fixture scenarios."""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from kamudan.models import FieldStatus
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter
from kamudan.services.qualification_service import QualificationService

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def load_fixture(filename: str) -> dict:
    with open(FIXTURES_DIR / filename, "r", encoding="utf-8") as f:
        return json.load(f)


@pytest.fixture
def adapter(test_db: Path) -> KariyerKapisiAdapter:
    q_repo = QualificationRepository(test_db)
    service = QualificationService(repo=q_repo)
    service.import_all()
    return KariyerKapisiAdapter(qualification_repo=q_repo)


def test_identical_reprocessing_no_write(adapter: KariyerKapisiAdapter, job_repo: JobRepository):
    """Processing identical payload twice must not trigger redundant database writes."""
    raw_data = load_fixture("sentetik_tek_il.json")
    job1, positions1 = adapter.adapt_job(raw_data)

    # First write
    saved1, was_written1 = job_repo.upsert_job(job1, positions1)
    assert was_written1 is True
    assert saved1.id is not None
    assert saved1.is_quarantined is False

    # Second write with identical data
    job2, positions2 = adapter.adapt_job(raw_data)
    saved2, was_written2 = job_repo.upsert_job(job2, positions2)
    assert was_written2 is False
    assert saved2.id == saved1.id


def test_metadata_only_change_no_write(adapter: KariyerKapisiAdapter, job_repo: JobRepository):
    """Changes purely in volatile metadata (e.g. closestIlanStartDate, crawlTimestamp) must not trigger writes."""
    initial_data = load_fixture("sentetik_tek_il.json")
    job1, positions1 = adapter.adapt_job(initial_data)
    _, was_written1 = job_repo.upsert_job(job1, positions1)
    assert was_written1 is True

    # Incoming payload with volatile crawl metadata
    meta_data = load_fixture("sentetik_metadata_only.json")
    job2, positions2 = adapter.adapt_job(meta_data)
    _, was_written2 = job_repo.upsert_job(job2, positions2)
    assert was_written2 is False


def test_quota_change_detected(adapter: KariyerKapisiAdapter, job_repo: JobRepository):
    """Modification of position quota must be detected as a semantic change and written to DB."""
    initial_data = load_fixture("sentetik_tek_il.json")
    job1, positions1 = adapter.adapt_job(initial_data)
    job_repo.upsert_job(job1, positions1)

    # Quota changed from 3 to 7
    updated_data = load_fixture("sentetik_kontenjan_degisimi.json")
    job2, positions2 = adapter.adapt_job(updated_data)
    _, was_written = job_repo.upsert_job(job2, positions2)
    assert was_written is True

    # Verify updated value in database
    fetched = job_repo.get_job_by_source_id("SENTETIK-2026-001")
    assert fetched is not None
    assert len(fetched.positions) == 1
    assert fetched.positions[0].quota == 7


def test_kpss_condition_change_detected(adapter: KariyerKapisiAdapter, job_repo: JobRepository):
    """Modification of KPSS minimum score (70 -> 80) must be detected and updated."""
    initial_data = load_fixture("sentetik_tek_il.json")
    job1, positions1 = adapter.adapt_job(initial_data)
    job_repo.upsert_job(job1, positions1)

    # KPSS min score changed to 80
    updated_data = load_fixture("sentetik_kpss_degisimi.json")
    job2, positions2 = adapter.adapt_job(updated_data)
    _, was_written = job_repo.upsert_job(job2, positions2)
    assert was_written is True

    fetched = job_repo.get_job_by_source_id("SENTETIK-2026-001")
    assert fetched is not None
    assert fetched.positions[0].kpss_min_score == 80.0


def test_application_date_change_detected(adapter: KariyerKapisiAdapter, job_repo: JobRepository):
    """Extension of application deadline must trigger a database update."""
    initial_data = load_fixture("sentetik_tek_il.json")
    job1, positions1 = adapter.adapt_job(initial_data)
    job_repo.upsert_job(job1, positions1)

    # Deadline extended to 2026-11-30
    updated_data = load_fixture("sentetik_tarih_degisimi.json")
    job2, positions2 = adapter.adapt_job(updated_data)
    _, was_written = job_repo.upsert_job(job2, positions2)
    assert was_written is True

    fetched = job_repo.get_job_by_source_id("SENTETIK-2026-001")
    assert fetched is not None
    assert fetched.application_end == "2026-11-30T17:00:00Z"


def test_sparse_or_empty_incoming_fields_preserve_reliable_data(adapter: KariyerKapisiAdapter, job_repo: JobRepository):
    """Empty incoming fields (null link, null application_start) must never wipe existing reliable DB values."""
    initial_data = load_fixture("sentetik_tek_il.json")
    job1, positions1 = adapter.adapt_job(initial_data)
    job_repo.upsert_job(job1, positions1)

    # Sparse payload with null link and null application_start
    sparse_data = load_fixture("sentetik_bos_alan.json")
    job2, positions2 = adapter.adapt_job(sparse_data)
    _, was_written = job_repo.upsert_job(job2, positions2)

    # Since positions & effective fields match, no unnecessary write
    assert was_written is False

    # Verify existing verified data remains intact
    fetched = job_repo.get_job_by_source_id("SENTETIK-2026-001")
    assert fetched is not None
    assert fetched.application_start == "2026-11-01T09:00:00Z"
    assert fetched.link == "https://isealimkariyerkapisi.cbiko.gov.tr/sentetik-001"

    # Now simulate a semantic change arriving with empty link
    sparse_data["positions"][0]["kontenjanList"][0]["kontenjan"] = 99
    job3, positions3 = adapter.adapt_job(sparse_data)
    _, was_written3 = job_repo.upsert_job(job3, positions3)
    assert was_written3 is True

    fetched_after_update = job_repo.get_job_by_source_id("SENTETIK-2026-001")
    assert fetched_after_update is not None
    assert fetched_after_update.positions[0].quota == 99
    # The link MUST STILL be preserved, not wiped to None/null!
    assert fetched_after_update.link == "https://isealimkariyerkapisi.cbiko.gov.tr/sentetik-001"
    assert fetched_after_update.application_start == "2026-11-01T09:00:00Z"


def test_job_id_collision_quarantine(adapter: KariyerKapisiAdapter, job_repo: JobRepository):
    """Conflicting jobs sharing the same ID must be placed into quarantine rather than merged silently."""
    collision_data = load_fixture("sentetik_cakisma.json")
    orig_job, orig_positions = adapter.adapt_job(collision_data["original"])
    conf_job, conf_positions = adapter.adapt_job(collision_data["conflicting"])

    # Insert original
    saved_orig, was_written1 = job_repo.upsert_job(orig_job, orig_positions)
    assert was_written1 is True
    assert saved_orig.is_quarantined is False

    # Insert conflicting record
    saved_conf, was_written2 = job_repo.upsert_job(conf_job, conf_positions)
    assert was_written2 is True
    assert saved_conf.is_quarantined is True
    assert "ID collision conflict" in (saved_conf.quarantine_reason or "")

    # In DB, record is marked quarantined
    fetched = job_repo.get_job_by_source_id("SENTETIK-COLLISION-99")
    assert fetched is not None
    assert fetched.is_quarantined is True


def test_multi_city_synthetic_parsing(adapter: KariyerKapisiAdapter):
    """Positions with multiple cities and districts must extract and normalize all locations and sum quotas."""
    data = load_fixture("sentetik_cok_il.json")
    job, positions = adapter.adapt_job(data)

    assert len(positions) == 1
    pos = positions[0]
    assert pos.quota == 19  # 5 + 10 + 4
    assert pos.education_level == "onlisans"
    assert pos.qualification_codes == ["3001"]
    assert pos.kpss_type == "P93"
    assert pos.kpss_year == 2024
    assert "ANKARA" in (pos.city or "")
    assert "İSTANBUL" in (pos.city or "")
    assert "İZMİR" in (pos.city or "")
    assert pos.field_statuses.get("city") == FieldStatus.VERIFIED.value
    assert pos.field_statuses.get("quota") == FieldStatus.VERIFIED.value


def test_ortaogretim_synthetic_parsing(adapter: KariyerKapisiAdapter):
    """Ortaöğretim position with height/weight and no_higher_education condition."""
    data = load_fixture("sentetik_ortaogretim.json")
    job, positions = adapter.adapt_job(data)

    pos = positions[0]
    assert pos.education_level == "ortaogretim"
    assert pos.qualification_codes == ["2001"]
    assert pos.kpss_type == "P94"
    assert pos.kpss_year == 2024

    gen = json.loads(pos.general_conditions or "{}")
    assert gen["gender"] == "ERKEK"
    assert gen["no_higher_education"] is True
    assert gen["height_weight"] is not None


def test_sinavsiz_kpss_yok_synthetic_parsing(adapter: KariyerKapisiAdapter):
    """Position with sinavsizAsama=1 must correctly record that KPSS is not required."""
    data = load_fixture("sentetik_sinavsiz_kpss_yok.json")
    job, positions = adapter.adapt_job(data)

    pos = positions[0]
    assert pos.title == "ECZACI"
    assert pos.education_level == "lisans"
    assert pos.qualification_codes == ["4591"]
    assert pos.kpss_type is None
    assert pos.kpss_year is None
    assert pos.kpss_min_score is None
    assert pos.field_statuses.get("kpss") == FieldStatus.VERIFIED.value


def test_corrupted_bbcode_text_parsing(adapter: KariyerKapisiAdapter):
    """Corrupted BBCode and incomplete text must parse gracefully without crashing."""
    data = load_fixture("sentetik_bozuk_metin.json")
    job, positions = adapter.adapt_job(data)

    pos = positions[0]
    assert pos.title == "UZMAN YARDIMCISI"
    assert pos.education_level == "lisans"
    assert pos.kpss_type == "P3"
    assert pos.kpss_year == 2026
    assert pos.kpss_min_score == 75.0
