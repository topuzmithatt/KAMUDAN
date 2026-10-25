"""Tests for CLI status, read-only behavior, and fixture import production protection."""

import io
from pathlib import Path
import sys
import pytest

from kamudan.cli import main, run_import_fixture, show_db_status
from kamudan.config import KAMUDAN_DB
from kamudan.database import init_db
from kamudan.models import Job, JobPosition
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository


def test_status_nonexistent_db_does_not_create_file(tmp_path: Path, capsys: pytest.CaptureFixture):
    """Calling status on a non-existent DB must report missing file without creating it."""
    missing_db = tmp_path / "does_not_exist.sqlite3"
    assert not missing_db.exists()

    show_db_status(str(missing_db))
    out = capsys.readouterr().out

    assert not missing_db.exists()
    assert "Veritaban" in out
    assert str(missing_db) in out
    assert "Toplam Nitelik Kodu: 0" in out
    assert "Toplam Pozisyon: 0" in out


def test_status_initialized_db_reports_schema_and_counts(tmp_path: Path, capsys: pytest.CaptureFixture):
    """Calling status on an initialized DB reports schema version, qualifications, jobs, and positions."""
    test_db = tmp_path / "test_status.sqlite3"
    init_db(str(test_db))

    # Add a mock job and position
    j_repo = JobRepository(str(test_db))
    job = Job(
        source_job_id="CLI-JOB-01",
        title="Test İlanı",
        institution="Test Kurumu",
        source_hash="hash1",
        raw_data="{}",
    )
    pos = JobPosition(
        title="Mühendis",
        advertisement_title="2026001 - MÜHENDİS",
        quota=3,
        city="ANKARA",
    )
    j_repo.upsert_job(job, [pos])

    show_db_status(str(test_db))
    out = capsys.readouterr().out

    assert "=== KAMUDAN DB Durumu ===" in out
    assert f"Veritabanı Yolu: {test_db.resolve()}" in out
    assert "Şema Sürümü: v" in out
    assert "Toplam Nitelik Kodu:" in out
    assert "Toplam Kayıtlı İlan: 1 (Aktif: 1)" in out
    assert "Toplam Pozisyon: 1" in out


def test_import_fixture_refuses_production_db(tmp_path: Path, capsys: pytest.CaptureFixture):
    """run_import_fixture refuses when target db matches configured KAMUDAN_DB, printing real path."""
    dummy_fixture = tmp_path / "dummy.json"
    dummy_fixture.write_text("[]", encoding="utf-8")

    prod_path = str(KAMUDAN_DB)
    exit_code = run_import_fixture(str(dummy_fixture), prod_path, write=False)

    assert exit_code == 1
    err = capsys.readouterr().err
    assert "HATA:" in err
    assert str(Path(prod_path).resolve()) in err
    assert "ile aynıdır" in err
    assert "Üretim veritabanı koruması devrede" in err


def test_cli_main_status_argument_parsing(tmp_path: Path, capsys: pytest.CaptureFixture):
    """CLI status subcommand properly receives --db flag."""
    custom_db = tmp_path / "custom.sqlite3"
    exit_code = main(["status", "--db", str(custom_db)])

    assert exit_code == 0
    out = capsys.readouterr().out
    assert str(custom_db.resolve()) in out
    assert "Veritabanı Yolu:" in out
