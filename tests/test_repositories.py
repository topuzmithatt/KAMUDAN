"""Tests for User, Qualification, and Job repositories."""

from __future__ import annotations

import datetime
from pathlib import Path
import pytest

from kamudan.models import (
    FieldStatus,
    Job,
    JobPosition,
    Profile,
    Qualification,
    SourceEvidence,
    UserCity,
    UserKPSS,
    UserProgram,
    UserQualificationCode,
)
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.repositories.user_repository import UserRepository


def test_user_creation_and_reexecution_safety(user_repo: UserRepository):
    """Re-executing get_or_create_user must never delete or reset an existing profile."""
    telegram_id = 123456789
    user, created = user_repo.get_or_create_user(
        telegram_id=telegram_id,
        username="testuser",
        first_name="Ali",
        last_name="Yılmaz",
    )
    assert created is True
    assert user.telegram_id == telegram_id
    assert user.username == "testuser"

    # Create profile
    profile = Profile(
        user_id=telegram_id,
        education_level="lisans",
        kpss_year=2024,
        kpss_score=85.5,
        allow_general=True,
        programs=[UserProgram(user_id=telegram_id, program_name="Bilgisayar Mühendisliği")],
        cities=[UserCity(user_id=telegram_id, city_name="ANKARA")],
        qualification_codes=[UserQualificationCode(user_id=telegram_id, code="4531", source_type="program")],
    )
    user_repo.save_profile(profile)
    assert user_repo.has_profile(telegram_id) is True

    # Re-execute /start simulation
    user_again, created_again = user_repo.get_or_create_user(
        telegram_id=telegram_id,
        username="new_username",
        first_name="Ali",
        last_name="Yılmaz",
    )
    assert created_again is False
    assert user_again.username == "new_username"

    # Profile must still be 100% intact!
    saved_profile = user_repo.get_profile(telegram_id)
    assert saved_profile is not None
    assert saved_profile.education_level == "lisans"
    assert saved_profile.kpss_score == 85.5
    assert len(saved_profile.programs) == 1
    assert saved_profile.programs[0].program_name == "Bilgisayar Mühendisliği"
    assert len(saved_profile.cities) == 1
    assert saved_profile.cities[0].city_name == "ANKARA"
    assert len(saved_profile.qualification_codes) == 1


def test_profile_atomic_update_and_relational_storage(user_repo: UserRepository):
    """Profile updates must replace relational child records atomically."""
    user_id = 987654321
    prog_adalet = UserProgram(user_id=user_id, program_name="Adalet")
    prog_bilisim = UserProgram(user_id=user_id, program_name="Bilişim")
    profile = Profile(
        user_id=user_id,
        education_level="onlisans",
        kpss_year=2024,
        allow_general=False,
        programs=[prog_adalet, prog_bilisim],
        cities=[
            UserCity(user_id=user_id, city_name="İZMİR"),
            UserCity(user_id=user_id, city_name="İSTANBUL"),
        ],
        qualification_codes=[
            UserQualificationCode(user_id=user_id, code="3003", source_type="program"),
            UserQualificationCode(user_id=user_id, code="3248", source_type="program"),
        ],
    )
    user_repo.save_profile(profile)

    loaded = user_repo.get_profile(user_id)
    assert loaded is not None
    assert loaded.allow_general is False
    assert len(loaded.programs) == 2
    assert len(loaded.cities) == 2
    assert len(loaded.qualification_codes) == 2

    # Update cities to "Tümü"
    loaded.cities = [UserCity(user_id=user_id, city_name="TÜMÜ", is_all=True)]
    user_repo.save_profile(loaded)

    updated = user_repo.get_profile(user_id)
    assert updated is not None
    assert len(updated.cities) == 1
    assert updated.has_all_cities is True


def test_qualification_repository_operations(qualification_repo: QualificationRepository):
    """Test importing and searching official qualification codes."""
    sample_quals = [
        Qualification(
            level="onlisans",
            code="3249",
            education_condition_raw="Bilgisayar Programcılığı önlisans programından mezun olmak.",
            program_names_derived=["Bilgisayar Programcılığı", "Bilgisayar Programlama"],
            source_version="t1d03072026",
        ),
        Qualification(
            level="ortaogretim",
            code="2011",
            education_condition_raw="Ortaöğretim Kurumlarının Bilişim Teknolojileri Alanı ve Dallarından mezun olmak.",
            field_branch_name="BİLİŞİM TEKNOLOJİLERİ ALANI VE DALLARI",
            source_version="t1d03072026",
        ),
    ]
    inserted = qualification_repo.add_qualifications(sample_quals, source_version="t1d03072026")
    assert inserted == 2

    # Program search with Turkish case-insensitivity
    results = qualification_repo.search_programs("onlisans", "bilgisayar programcılığı")
    assert len(results) >= 1
    matched_name, code, _ = results[0]
    assert code == "3249"
    assert "Bilgisayar Programcılığı" in matched_name

    # Vocational search
    voc_results = qualification_repo.search_vocational_field("bilişim teknolojileri")
    assert len(voc_results) == 1
    assert voc_results[0].code == "2011"

    # Similar suggestions
    suggestions = qualification_repo.suggest_similar_programs("onlisans", "bilgisayar prog", limit=2)
    assert any("Bilgisayar Programcılığı" in s for s in suggestions)


def test_job_repository_upsert_idempotency_and_quarantine(job_repo: JobRepository):
    """Test job semantic hashing, deduplication, and quarantine handling."""
    future_date = (datetime.datetime.now(datetime.timezone.utc) + datetime.timedelta(days=10)).isoformat()
    evidence = SourceEvidence(
        field_name="kontenjan",
        text_ref="Tablo 1",
        hash="abc123hash",
        snippet="5 Mühendis alınacaktır.",
    )
    position = JobPosition(
        title="Mühendis",
        education_level="lisans",
        kpss_type="P3",
        kpss_min_score=70.0,
        quota=5,
        city="ANKARA",
        field_statuses={"quota": FieldStatus.VERIFIED.value},
        source_evidences=[evidence],
        qualification_codes=["4531"],
    )
    job = Job(
        source_job_id="KK-2026-001",
        title="Bilişim Personeli Alımı",
        institution="Adalet Bakanlığı",
        application_end=future_date,
        source_hash="",
        raw_data='{"raw": "test"}',
    )

    # 1. Initial insert
    saved_job, was_written = job_repo.upsert_job(job, [position])
    assert was_written is True
    assert saved_job.id is not None
    assert saved_job.is_quarantined is False

    # 2. Re-insert identical data -> semantic hash matches, no write
    _, was_written_again = job_repo.upsert_job(job, [position])
    assert was_written_again is False

    # 3. Conflicting data arrives with same source ID but contradictory institution/title -> quarantine
    conflicting_job = Job(
        source_job_id="KK-2026-001",
        title="Müfettiş Yardımcısı Alımı",
        institution="Dışişleri Bakanlığı",
        application_end=future_date,
        source_hash="",
        raw_data='{"raw": "conflict"}',
    )
    quarantined_job, was_written_conflict = job_repo.upsert_job(conflicting_job, [position])
    assert was_written_conflict is True
    assert quarantined_job.is_quarantined is True
    assert "collision conflict" in (quarantined_job.quarantine_reason or "")


def test_job_repository_active_sorting(job_repo: JobRepository):
    """Active jobs must be sorted by deadline ascending and exclude expired ones."""
    now = datetime.datetime.now(datetime.timezone.utc)
    past_date = (now - datetime.timedelta(days=2)).isoformat()
    soon_date = (now + datetime.timedelta(days=1)).isoformat()
    later_date = (now + datetime.timedelta(days=5)).isoformat()

    def make_job(job_id: str, title: str, end_date: str) -> tuple[Job, list[JobPosition]]:
        return (
            Job(
                source_job_id=job_id,
                title=title,
                institution="Kurum A",
                application_end=end_date,
                source_hash="",
                raw_data="{}",
            ),
            [JobPosition(title="Kadro", education_level="lisans")],
        )

    j_expired, p_expired = make_job("J-EXP", "Expired Job", past_date)
    j_soon, p_soon = make_job("J-SOON", "Soon Job", soon_date)
    j_later, p_later = make_job("J-LATER", "Later Job", later_date)

    job_repo.upsert_job(j_expired, p_expired)
    job_repo.upsert_job(j_soon, p_soon)
    job_repo.upsert_job(j_later, p_later)

    active = job_repo.list_active_jobs()
    # Expired job should not appear in active jobs
    source_ids = [j.source_job_id for j in active]
    assert "J-EXP" not in source_ids
    assert source_ids == ["J-SOON", "J-LATER"]


def test_user_kpss_crud_operations(user_repo: UserRepository):
    """Test saving, loading, updating, and clearing user_kpss records via UserRepository."""
    user_id = 888777666
    user_repo.get_or_create_user(telegram_id=user_id, username="kpss_crud_user")

    profile = Profile(
        user_id=user_id,
        education_level="lisans",
        allow_general=True,
        kpss_records=[
            UserKPSS(user_id=user_id, kpss_year=2024, kpss_type="P3", kpss_score=85.0),
            UserKPSS(user_id=user_id, kpss_year=2026, kpss_type="P1", kpss_score=None),
        ],
    )
    user_repo.save_profile(profile)

    loaded = user_repo.get_profile(user_id)
    assert loaded is not None
    assert len(loaded.kpss_records) == 2
    assert loaded.kpss_records[0].kpss_year == 2024
    assert loaded.kpss_records[0].kpss_type == "P3"
    assert loaded.kpss_records[0].kpss_score == 85.0
    assert loaded.kpss_records[1].kpss_year == 2026
    assert loaded.kpss_records[1].kpss_type == "P1"
    assert loaded.kpss_records[1].kpss_score is None

    # Test adding single record helper
    rec = user_repo.add_kpss_record(user_id, 2025, "P93", 78.20)
    assert rec.id is not None
    loaded2 = user_repo.get_profile(user_id)
    assert len(loaded2.kpss_records) == 3

    # Test updating single record helper
    updated_ok = user_repo.update_kpss_record(rec.id, user_id, 2025, "P93", 81.0)
    assert updated_ok is True
    loaded3 = user_repo.get_profile(user_id)
    rec3 = next(r for r in loaded3.kpss_records if r.id == rec.id)
    assert rec3.kpss_score == 81.0

    # Test deleting single record helper
    deleted_ok = user_repo.delete_kpss_record(rec.id, user_id)
    assert deleted_ok is True
    loaded4 = user_repo.get_profile(user_id)
    assert len(loaded4.kpss_records) == 2

    # Test clearing all records
    user_repo.clear_kpss_records(user_id)
    loaded5 = user_repo.get_profile(user_id)
    assert len(loaded5.kpss_records) == 0
    assert loaded5.kpss_year is None
    assert loaded5.kpss_score is None
