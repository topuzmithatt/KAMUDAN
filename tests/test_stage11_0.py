"""Stage 11.0 tests: cache mode unlimited/limited and explain counter / --durum filter."""

import json
from pathlib import Path
import pytest

from kamudan.cli import main
from kamudan.database import init_db
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter
from kamudan.services.qualification_service import QualificationService


@pytest.fixture
def tmp_real_db(tmp_path: Path) -> str:
    """Create a temporary sqlite3 database with 25 positions from 3 real announcements."""
    db_file = tmp_path / "test_stage11_0.sqlite3"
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

    q_service = QualificationService(data_dir=Path("data"), repo=QualificationRepository(str(db_file)))
    q_service.import_all()

    assert job_repo.count_positions() == 25
    return str(db_file)


def test_explain_summary_counter_and_filter(tmp_real_db: str, capsys):
    """Test explain counter line and --durum filter flag."""
    base_args = [
        "explain",
        "--db", tmp_real_db,
        "--seviye", "onlisans",
        "--program", "Anestezi",
        "--kpss", "2024:P93:85.63",
        "--genel", "hayir",
    ]

    # 1. Unfiltered explain
    ret = main(base_args)
    assert ret == 0
    out = capsys.readouterr().out
    assert "Toplam: 25 | EŞLEŞİYOR 1 | BELİRSİZ 0 | UYUMSUZ 24" in out
    lines = [l for l in out.splitlines() if " | " in l and not l.startswith("İlan Kısa Adı") and not l.startswith("Toplam:")]
    assert len(lines) == 25

    # 2. Filter: --durum EŞLEŞİYOR,BELİRSİZ
    ret = main(base_args + ["--durum", "EŞLEŞİYOR,BELİRSİZ"])
    assert ret == 0
    out_filtered = capsys.readouterr().out
    assert "Toplam: 25 | EŞLEŞİYOR 1 | BELİRSİZ 0 | UYUMSUZ 24" in out_filtered
    lines_filtered = [l for l in out_filtered.splitlines() if " | " in l and not l.startswith("İlan Kısa Adı") and not l.startswith("Toplam:")]
    assert len(lines_filtered) == 1
    assert "EŞLEŞİYOR" in lines_filtered[0]
    assert "UYUMSUZ" not in out_filtered.split("İlan Kısa Adı")[1].split("Toplam:")[0]

    # 3. Filter case-insensitive Turkish: --durum eşleşiyor
    ret = main(base_args + ["--durum", "eşleşiyor"])
    assert ret == 0
    out_tr = capsys.readouterr().out
    lines_tr = [l for l in out_tr.splitlines() if " | " in l and not l.startswith("İlan Kısa Adı") and not l.startswith("Toplam:")]
    assert len(lines_tr) == 1
    assert "EŞLEŞİYOR" in lines_tr[0]

    # 4. Filter: --durum UYUMSUZ
    ret = main(base_args + ["--durum", "UYUMSUZ"])
    assert ret == 0
    out_uyumsuz = capsys.readouterr().out
    lines_uyumsuz = [l for l in out_uyumsuz.splitlines() if " | " in l and not l.startswith("İlan Kısa Adı") and not l.startswith("Toplam:")]
    assert len(lines_uyumsuz) == 24


def test_fetch_live_from_cache_unlimited_and_explicit_limit(tmp_path: Path, capsys):
    """Test fetch-live --from-cache: processes all by default; limits when explicitly provided."""
    cache_dir = tmp_path / "mock_cache"
    cache_dir.mkdir()

    # Create 3 cached announcements
    jobs_info = [
        ("id1", "Kurum 1", "tests/fixtures/gercek/altilanlar_duzce.json", "tests/fixtures/gercek/onizleme_duzce.json"),
        ("id2", "Kurum 2", "tests/fixtures/gercek/altilanlar_itu.json", "tests/fixtures/gercek/onizleme_itu.json"),
        ("id3", "Kurum 3", "tests/fixtures/gercek/altilanlar_marka.json", "tests/fixtures/gercek/onizleme_marka.json"),
    ]

    list_items = []
    for jid, title, alt_src, prev_src in jobs_info:
        list_items.append({"guid": jid, "kurumAdi": title, "basvuruLinki": "https://example.com/" + jid})
        (cache_dir / f"{jid}_altilanlar.json").write_text(Path(alt_src).read_text(encoding="utf-8"), encoding="utf-8")
        (cache_dir / f"{jid}_onizleme.json").write_text(Path(prev_src).read_text(encoding="utf-8"), encoding="utf-8")

    (cache_dir / "liste.json").write_text(json.dumps(list_items, ensure_ascii=False), encoding="utf-8")

    # 1. Run without --max-ilan: should process ALL 3
    db_file1 = tmp_path / "cache_test1.sqlite3"
    ret = main(["fetch-live", "--from-cache", str(cache_dir), "--db", str(db_file1), "--write"])
    assert ret == 0
    out1 = capsys.readouterr().out
    assert "Önbellekte 3 ilan, 3 işlendi" in out1
    assert "Azami ilan sınırı aşıldı" not in out1

    repo1 = JobRepository(str(db_file1))
    assert repo1.count_jobs() == 3

    # 2. Run with explicit --max-ilan 1: should process only 1
    db_file2 = tmp_path / "cache_test2.sqlite3"
    ret2 = main(["fetch-live", "--from-cache", str(cache_dir), "--db", str(db_file2), "--max-ilan", "1", "--write"])
    assert ret2 == 0
    out2 = capsys.readouterr().out
    assert "Önbellekte 3 ilan, 1 işlendi" in out2
    assert "Azami ilan sınırı aşıldı: 2" in out2

    repo2 = JobRepository(str(db_file2))
    assert repo2.count_jobs() == 1
