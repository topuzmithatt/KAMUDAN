"""Unit tests for Stage 12.3: Controlled transfer to production database with backups and safeguards."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
import sqlite3
from typing import Any

import pytest

from kamudan.cli import main
from kamudan.database import MIGRATION_V1_SQL, init_db
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.services.qualification_service import QualificationService


@pytest.fixture
def mock_fixtures_dir() -> Path:
    return Path(__file__).parent / "fixtures" / "gercek"


@pytest.fixture
def sample_preview_json(mock_fixtures_dir: Path) -> dict[str, Any]:
    with open(mock_fixtures_dir / "onizleme_duzce.json", "r", encoding="utf-8-sig") as f:
        return json.load(f)


@pytest.fixture
def sample_altilanlar_json(mock_fixtures_dir: Path) -> list[dict[str, Any]]:
    with open(mock_fixtures_dir / "altilanlar_duzce.json", "r", encoding="utf-8-sig") as f:
        return json.load(f)


@pytest.fixture
def mock_cache_dir(tmp_path: Path, sample_preview_json: dict[str, Any], sample_altilanlar_json: list[dict[str, Any]]) -> Path:
    """Prepare a temporary cache directory with 1 job and positions."""
    target_guid = "9a12db48-4cb1-447d-8153-62ef4fef3bcf"
    duzce_item = {
        "guid": target_guid,
        "kurumAdi": "DÜZCE ÜNİVERSİTESİ REKTÖRLÜĞÜ",
        "birimAdi": "PERSONEL DAİRE BAŞKANLIĞI",
        "ilanBaslik": "DÜZCE ÜNİVERSİTESİ REKTÖRLÜĞÜ - 2026 / 3 SÖZLEŞMELİ PERSONEL ALIM İLANI",
        "ilanTuru": "Sözleşmeli Personel İlanları, ",
        "basTarih": "2026-10-14T08:30:00",
        "bitTarih": (datetime.datetime.now() + datetime.timedelta(days=10)).isoformat(),
        "basvuruLinki": "",
    }
    mock_list_payload = {"searchIlan": [duzce_item]}

    cache_dir = tmp_path / "mock_session_cache"
    cache_dir.mkdir(parents=True)

    with open(cache_dir / "liste.json", "w", encoding="utf-8") as f:
        json.dump(mock_list_payload, f, ensure_ascii=False)
    with open(cache_dir / f"{target_guid}_onizleme.json", "w", encoding="utf-8") as f:
        json.dump(sample_preview_json, f, ensure_ascii=False)
    with open(cache_dir / f"{target_guid}_altilanlar.json", "w", encoding="utf-8") as f:
        json.dump(sample_altilanlar_json, f, ensure_ascii=False)

    return cache_dir


def test_production_write_rejected_without_flag(tmp_path: Path, mock_cache_dir: Path, capsys):
    """Test 12.3: Writing to production DB without --allow-production is strictly rejected."""
    prod_db = tmp_path / "kamudan.sqlite3"
    prod_db.touch()

    ret = main([
        "fetch-live",
        "--from-cache",
        str(mock_cache_dir),
        "--write",
        "--db",
        str(prod_db),
    ])

    assert ret == 1
    err = capsys.readouterr().err
    assert "--allow-production" in err
    assert "Üretim veritabanı koruması devrede" in err


def test_production_write_rejected_on_v4_schema(tmp_path: Path, mock_cache_dir: Path, capsys):
    """Test 12.3: Writing to production DB with schema version != 5 is rejected."""
    prod_db = tmp_path / "kamudan.sqlite3"
    with sqlite3.connect(str(prod_db)) as conn:
        conn.execute(
            """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL,
                name TEXT NOT NULL
            );
            """
        )
        conn.executescript(MIGRATION_V1_SQL)
        conn.execute("INSERT INTO schema_migrations (version, applied_at, name) VALUES (1, datetime('now'), 'v1');")
        conn.execute("INSERT INTO schema_migrations (version, applied_at, name) VALUES (2, datetime('now'), 'v2');")
        conn.execute("INSERT INTO schema_migrations (version, applied_at, name) VALUES (3, datetime('now'), 'v3');")
        conn.execute("INSERT INTO schema_migrations (version, applied_at, name) VALUES (4, datetime('now'), 'v4');")

    ret = main([
        "fetch-live",
        "--from-cache",
        str(mock_cache_dir),
        "--write",
        "--db",
        str(prod_db),
        "--allow-production",
    ])

    assert ret == 1
    err = capsys.readouterr().err
    assert "Önce botu bir kez çalıştırıp şemayı v5'e geçirin" in err

    # Ensure schema remains v4 (unmodified)
    with sqlite3.connect(str(prod_db)) as conn:
        cur = conn.cursor()
        cur.execute("SELECT MAX(version) FROM schema_migrations")
        assert cur.fetchone()[0] == 4


def test_production_write_v5_backup_confirmation_and_write(tmp_path: Path, mock_cache_dir: Path, monkeypatch, capsys):
    """Test 12.3: On v5 DB with --allow-production, backup is created, confirmation requested, and data written."""
    prod_db = tmp_path / "kamudan.sqlite3"
    init_db(str(prod_db))
    q_repo = QualificationRepository(str(prod_db))
    QualificationService(repo=q_repo).import_all()
    orig_size = prod_db.stat().st_size
    assert orig_size > 0

    # User confirms with 'EVET'
    monkeypatch.setattr("builtins.input", lambda prompt: "EVET")

    ret = main([
        "fetch-live",
        "--from-cache",
        str(mock_cache_dir),
        "--write",
        "--db",
        str(prod_db),
        "--allow-production",
    ])

    assert ret == 0
    out = capsys.readouterr().out

    # 1. Backup created and verified
    backups = list(tmp_path.glob("kamudan.sqlite3.yedek-*"))
    assert len(backups) == 1
    backup_file = backups[0]
    assert backup_file.stat().st_size == orig_size
    assert f"Veritabanı yedeği alındı: {backup_file.name}" in out

    # 2. Summary printed
    assert "1 yeni ilan, 18 pozisyon eklenecek." in out

    # 3. Status counters printed
    assert "--- Güncel Veritabanı Durumu ---" in out
    assert "Toplam Kayıtlı İlan: 1" in out
    assert "Toplam Pozisyon: 18" in out

    # 4. DB contents verified
    j_repo = JobRepository(str(prod_db))
    assert j_repo.count_positions() == 18


def test_production_write_user_cancel(tmp_path: Path, mock_cache_dir: Path, monkeypatch, capsys):
    """Test 12.3: If user does not confirm with EVET, write is aborted."""
    prod_db = tmp_path / "kamudan.sqlite3"
    init_db(str(prod_db))
    q_repo = QualificationRepository(str(prod_db))
    QualificationService(repo=q_repo).import_all()

    # User cancels with 'HAYIR'
    monkeypatch.setattr("builtins.input", lambda prompt: "HAYIR")

    ret = main([
        "fetch-live",
        "--from-cache",
        str(mock_cache_dir),
        "--write",
        "--db",
        str(prod_db),
        "--allow-production",
    ])

    assert ret == 1
    err = capsys.readouterr().err
    assert "İşlem kullanıcı tarafından iptal edildi." in err

    # Ensure no jobs were written
    j_repo = JobRepository(str(prod_db))
    assert j_repo.count_positions() == 0


def test_production_write_backup_failure_aborts_write(tmp_path: Path, mock_cache_dir: Path, monkeypatch, capsys):
    """Test 12.3: If backup copy or size verification fails, writing is refused."""
    prod_db = tmp_path / "kamudan.sqlite3"
    init_db(str(prod_db))
    q_repo = QualificationRepository(str(prod_db))
    QualificationService(repo=q_repo).import_all()

    import shutil

    def mock_copy2_failure(src, dst):
        raise OSError("Disk failure simulation during backup")

    monkeypatch.setattr(shutil, "copy2", mock_copy2_failure)

    ret = main([
        "fetch-live",
        "--from-cache",
        str(mock_cache_dir),
        "--write",
        "--db",
        str(prod_db),
        "--allow-production",
        "--yes",
    ])

    assert ret == 1
    err = capsys.readouterr().err
    assert "HATA: Veritabanı yedeği alınamadı veya doğrulanamadı" in err
    assert "Güvenlik nedeniyle üretim veritabanına yazma iptal edildi." in err

    # Ensure no jobs were written
    j_repo = JobRepository(str(prod_db))
    assert j_repo.count_positions() == 0
