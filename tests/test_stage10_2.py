"""Stage 10.2 unit tests: explain command (read-only, schema v5 check, temporary in-memory profile evaluation)."""

import io
import json
from pathlib import Path
import sqlite3
import pytest

from kamudan.cli import run_explain
from kamudan.database import init_db
from kamudan.models import (
    Profile,
    UserCity,
    UserKPSS,
    UserProgram,
    UserQualificationCode,
)
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.user_repository import UserRepository
from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter


@pytest.fixture
def tmp_real_db(tmp_path: Path):
    """Create a temporary sqlite3 database with schema v5 and 25 positions from the 3 real announcements."""
    db_file = tmp_path / "test_explain.sqlite3"
    init_db(db_file)

    adapter = KariyerKapisiAdapter()
    job_repo = JobRepository(str(db_file))

    # 1. Düzce
    alt_d = json.loads(Path("tests/fixtures/gercek/altilanlar_duzce.json").read_text(encoding="utf-8"))
    prev_d = json.loads(Path("tests/fixtures/gercek/onizleme_duzce.json").read_text(encoding="utf-8"))
    job_d, pos_d = adapter.adapt_real_job(
        list_item={"kurumAdi": "Düzce Üniversitesi Rektörlüğü", "basvuruLinki": None},
        positions_data=alt_d,
        preview_data=prev_d,
        fallback_job_id="9a12db48-03c8-46f2-8276-adfec8e26efa",
    )
    job_repo.upsert_job_detailed(job_d, pos_d)

    # 2. İTÜ
    alt_i = json.loads(Path("tests/fixtures/gercek/altilanlar_itu.json").read_text(encoding="utf-8"))
    prev_i = json.loads(Path("tests/fixtures/gercek/onizleme_itu.json").read_text(encoding="utf-8"))
    job_i, pos_i = adapter.adapt_real_job(
        list_item={"kurumAdi": "İstanbul Teknik Üniversitesi", "basvuruLinki": None},
        positions_data=alt_i,
        preview_data=prev_i,
        fallback_job_id="cb266bf7-8022-4349-b285-053be1f91922",
    )
    job_repo.upsert_job_detailed(job_i, pos_i)

    # 3. MARKA
    alt_m = json.loads(Path("tests/fixtures/gercek/altilanlar_marka.json").read_text(encoding="utf-8"))
    prev_m = json.loads(Path("tests/fixtures/gercek/onizleme_marka.json").read_text(encoding="utf-8"))
    job_m, pos_m = adapter.adapt_real_job(
        list_item={"kurumAdi": "Doğu Marmara Kalkınma Ajansı", "basvuruLinki": None},
        positions_data=alt_m,
        preview_data=prev_m,
        fallback_job_id="ac9395a0-1096-4384-abba-76719301f64a",
    )
    job_repo.upsert_job_detailed(job_m, pos_m)

    from kamudan.services.qualification_service import QualificationService
    from kamudan.repositories.qualification_repository import QualificationRepository
    q_service = QualificationService(data_dir=Path("data"), repo=QualificationRepository(str(db_file)))
    q_service.import_all()

    assert job_repo.count_positions() == 25
    return str(db_file)


def test_explain_rejects_non_v5_schema(tmp_path: Path, capsys):
    """Explain command must reject any database whose schema is not v5 with a clear Turkish message."""
    bad_db = tmp_path / "old_schema.sqlite3"
    conn = sqlite3.connect(str(bad_db))
    cur = conn.cursor()
    cur.execute("CREATE TABLE schema_migrations (version INTEGER PRIMARY KEY, applied_at TIMESTAMP)")
    cur.execute("INSERT INTO schema_migrations (version, applied_at) VALUES (4, CURRENT_TIMESTAMP)")
    conn.commit()
    conn.close()

    ret = run_explain(db_path=str(bad_db), seviye="lisans")
    assert ret == 1
    captured = capsys.readouterr()
    assert "şema sürümü v5 değil" in captured.err


def test_explain_profile_e_on_25_positions(tmp_real_db, capsys):
    """
    Profile E (ortaöğretim düz lise, KPSS 2026 P3 86.35, 2024 P94 85.63, genel=evet):
    - 25 rows in table
    - DP-1 is EŞLEŞİYOR
    - In-memory evaluation does NOT write any user to DB.
    """
    ret = run_explain(
        db_path=tmp_real_db,
        seviye="ortaogretim",
        program="Düz Lise",
        kpss_list=["2026:P3:86.35", "2024:P94:85.63"],
        genel="evet",
    )
    assert ret == 0
    captured = capsys.readouterr()
    lines = [line.strip() for line in captured.out.split("\n") if " | " in line and not line.startswith("İlan Kısa Adı") and not line.startswith("Toplam:")]
    assert len(lines) == 25

    # Verify DP-1 is EŞLEŞİYOR
    dp1_line = next((l for l in lines if "DP-1" in l), None)
    assert dp1_line is not None
    assert "EŞLEŞİYOR" in dp1_line

    # Verify database was NOT written to
    user_repo = UserRepository(tmp_real_db)
    assert user_repo.get_profile(1) is None


def test_explain_profile_c_hidden_general_quotas(tmp_real_db, capsys):
    """
    Profile C (önlisans, Anestezi, KPSS 2024 P93 85.63, genel=hayir):
    - General quota positions are listed as GİZLİ with 'Genel ilan tercihi: gizli'.
    - Düzce Sağlık Teknikeri Anestezi is EŞLEŞİYOR.
    """
    ret = run_explain(
        db_path=tmp_real_db,
        seviye="onlisans",
        program="Anestezi",
        kpss_list=["2024:P93:85.63"],
        genel="hayir",
    )
    assert ret == 0
    captured = capsys.readouterr()
    lines = [line.strip() for line in captured.out.split("\n") if " | " in line and not line.startswith("İlan Kısa Adı") and not line.startswith("Toplam:")]
    assert len(lines) == 25

    # Anestezi is EŞLEŞİYOR
    anestezi_line = next((l for l in lines if "ANESTEZİ" in l), None)
    assert anestezi_line is not None
    assert "EŞLEŞİYOR" in anestezi_line

    # General positions like KGG-1 must show real status (UYUMSUZ) and [gizli: genel ilan tercihi] prefix
    kgg_line = next((l for l in lines if "KGG-1" in l), None)
    assert kgg_line is not None
    assert "UYUMSUZ" in kgg_line
    assert "[gizli: genel ilan tercihi]" in kgg_line
