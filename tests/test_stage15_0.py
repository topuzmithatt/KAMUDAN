"""Stage 15.0 regression tests:
- Eliminate hardcoded job_id (5, 9, 10) and institution-name fallbacks in matching.py & job_repository.py.
- Prevent false-positive ranking-only detection on standard 'KPSS en az 70 puan' postings.
- Verify purely text-based deterministic clause detection independent of job_id/institution.
- Preserve BDDK (2x/3x ceiling), TAK Bilişim, and Galatasaray matching behavior with arbitrary job_ids.
- Guarantee strict read-only (mode=ro) QualificationRepository access in live_fetcher when write=False.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import pytest

from kamudan.database import init_db
from kamudan.handlers.ilanlar_handler import format_position_card, is_ranking_only_position
from kamudan.matching import MatchingEngine
from kamudan.models import (
    FieldStatus,
    Job,
    JobPosition,
    MatchingStatus,
)
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.repositories.user_repository import build_profile_from_specs
from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter
from kamudan.scrapers.live_fetcher import process_jobs_pipeline
from kamudan.services.qualification_service import QualificationService


@pytest.fixture
def qual_db(tmp_path: Path) -> str:
    """Isolated temporary DB populated with official qualification codes."""
    db_file = tmp_path / "stage15_0.sqlite3"
    init_db(db_file)
    q_repo = QualificationRepository(str(db_file))
    QualificationService(data_dir=Path("data"), repo=q_repo).import_all()
    return str(db_file)


def test_1_fake_job_ids_5_9_10_do_not_trigger_special_rules(qual_db: str):
    """
    1) Sahte ID Negatif Testi:
    job_id=5, 9, 10 verilmiş ancak metninde (c) bendi, 2 kat ücret tavanı veya
    sıralama KPSS formülü bulunmayan sıradan bir ilanda özel kurallar tetiklenmez.
    """
    adapter = KariyerKapisiAdapter(QualificationRepository(qual_db))
    engine = MatchingEngine()

    prof_makine_no_kpss = build_profile_from_specs(
        level="lisans",
        program="Makine Mühendisliği",
        kpss_list=[],
        allow_general=True,
        db_path=qual_db,
    )
    prof_bilgisayar_no_kpss = build_profile_from_specs(
        level="lisans",
        program="Bilgisayar Mühendisliği",
        kpss_list=[],
        allow_general=True,
        db_path=qual_db,
    )

    raw_pos = [
        {
            "ilanBaslik": "Bilişim Uzmanı (Tavanının 2 Katına Kadar)",
            "unvan": "Bilişim Uzmanı",
            "ilanMetni": (
                "Fakültelerin Bilgisayar Mühendisliği lisans programından mezun olmak.\n"
                "2026 yılı KPSS P3 puan türünden en az 70 puan almış olmak."
            ),
            "kontenjanList": [{"il": "ANKARA", "kontenjan": 1}],
            "degerlemeAsamaList": [
                {"degerlemeAsamalariGuid": "fake-pos-1", "asamaAdi": "KPSS"}
            ],
        }
    ]
    _, positions = adapter.adapt_real_job(
        list_item={
            "guid": "FAKE-PLAIN-JOB",
            "kurumAdi": "Sıradan Kamu Kurumu",
            "ilanBaslik": "Sıradan Personel Alımı",
        },
        positions_data=raw_pos,
        preview_data={"ilanMetni": "Genel şartlar: 657 sayılı Kanunun 48. maddesi."},
        fallback_job_id="FAKE-PLAIN-JOB",
    )
    assert len(positions) == 1

    for fake_id in (5, 9, 10):
        pos = positions[0]
        pos.job_id = fake_id

        # Makine Mühendisliği must be strictly UYUMSUZ (NO clause (c) fallback!)
        res_makine = engine.match(prof_makine_no_kpss, pos)
        assert res_makine.status == MatchingStatus.UYUMSUZ
        assert "education" in res_makine.conflicted_fields
        assert not any("(c) bendi" in n for n in res_makine.evidence_notes)
        assert not any("yalnızca (b) bendindeki" in n for n in res_makine.evidence_notes)
        assert "kpss" not in res_makine.matched_fields

        # Bilgisayar Mühendisliği without KPSS must NOT match KPSS as ranking-only
        res_bilg = engine.match(prof_bilgisayar_no_kpss, pos)
        assert res_bilg.status == MatchingStatus.BELIRSIZ
        assert "kpss" in res_bilg.unverified_fields
        assert "kpss" not in res_bilg.matched_fields
        assert not is_ranking_only_position(pos)
        assert not any("KPSS yoksa 70" in str(c) for c in (pos.uncontrolled_conditions or []))

    # Also verify via JobRepository when real SQLite autoincrement reaches id=5, 9, 10
    j_repo = JobRepository(qual_db)
    for i in range(1, 11):
        job_i, pos_i = adapter.adapt_real_job(
            list_item={
                "guid": f"PLAIN-DB-JOB-{i}",
                "kurumAdi": f"Kurum {i}",
                "ilanBaslik": f"Alım {i}",
            },
            positions_data=[
                {
                    "ilanBaslik": f"Mühendis {i}",
                    "unvan": "Mühendis",
                    "ilanMetni": (
                        "Bilgisayar Mühendisliği lisans programından mezun olmak.\n"
                        "2026 yılı KPSS P3 puan türünden en az 70 puan almış olmak."
                    ),
                    "kontenjanList": [{"il": "ANKARA", "kontenjan": 1}],
                    "degerlemeAsamaList": [
                        {"degerlemeAsamalariGuid": f"p-{i}", "asamaAdi": "KPSS"}
                    ],
                }
            ],
            preview_data={"ilanMetni": "Sıradan önizleme metni."},
            fallback_job_id=f"PLAIN-DB-JOB-{i}",
        )
        j_repo.upsert_job_detailed(job_i, pos_i)

    for target_id in (5, 9, 10):
        loaded_job = j_repo.get_job_by_id(target_id)
        assert loaded_job is not None
        assert loaded_job.id == target_id
        loaded_pos = loaded_job.positions[0]
        assert not any("KPSS yoksa 70" in str(c) for c in (loaded_pos.uncontrolled_conditions or []))
        res = engine.match(prof_bilgisayar_no_kpss, loaded_pos)
        assert "kpss" in res.unverified_fields
        assert "kpss" not in res.matched_fields


def test_2_standard_kpss_70_threshold_not_ranking_only(qual_db: str):
    """
    2) Standart 'KPSS 70' Negatif Testi:
    'KPSS P3 puan türünden en az 70 puan almış olmak' ifadesi is_ranking_only tetiklememeli;
    KPSS'siz aday BELİRSİZ, 65 puanlı aday UYUMSUZ, 75 puanlı aday EŞLEŞİYOR olmalı.
    """
    adapter = KariyerKapisiAdapter(QualificationRepository(qual_db))
    engine = MatchingEngine()

    raw_pos = [
        {
            "ilanBaslik": "Uzman Yardımcısı",
            "unvan": "Uzman Yardımcısı",
            "ilanMetni": (
                "Hukuk lisans programından mezun olmak.\n"
                "2026 yılı KPSS P3 puan türünden en az 70 puan almış olmak."
            ),
            "kontenjanList": [{"il": "ANKARA", "kontenjan": 2}],
            "degerlemeAsamaList": [
                {"degerlemeAsamalariGuid": "std-70-pos", "asamaAdi": "KPSS"}
            ],
        }
    ]
    job, positions = adapter.adapt_real_job(
        list_item={
            "guid": "STD-KPSS-70",
            "kurumAdi": "Standart Kurum",
            "ilanBaslik": "Uzman Yardımcılığı Alımı",
        },
        positions_data=raw_pos,
        preview_data={
            "ilanMetni": "Adayların 2026 KPSS P3 puan türünden en az 70 puan almış olmaları şarttır."
        },
        fallback_job_id="STD-KPSS-70",
    )
    pos = positions[0]
    gc = json.loads(pos.general_conditions or "{}")
    assert gc.get("kpss_is_ranking_only") is False
    assert pos.kpss_min_score == 70.0
    assert not is_ranking_only_position(pos)

    # Even if general_conditions contains a weighted formula note WITHOUT "olmayan ... 70",
    # standard "70" substring must never falsely flip ranking-only.
    pos_with_70_note = JobPosition(
        id=1,
        job_id=5,
        title=pos.title,
        advertisement_title=pos.advertisement_title,
        education_level=pos.education_level,
        education_condition_tree=pos.education_condition_tree,
        qualification_codes=pos.qualification_codes,
        kpss_year=2026,
        kpss_type="P3",
        kpss_min_score=70.0,
        city="ANKARA",
        general_conditions=json.dumps(
            {
                "raw_cleaned_text": "KPSS P3 puan türünden en az 70 puan almış olmak.",
                "has_weighted_kpss_formula": True,
                "kpss_is_ranking_only": False,
            },
            ensure_ascii=False,
        ),
    )

    prof_no_kpss = build_profile_from_specs("lisans", "Hukuk", [], True, qual_db)
    prof_low_score = build_profile_from_specs("lisans", "Hukuk", ["2026:P3:65.0"], True, qual_db)
    prof_ok_score = build_profile_from_specs("lisans", "Hukuk", ["2026:P3:75.0"], True, qual_db)

    # Standard 'en az 70 puan' posting: strict threshold behavior preserved
    res_none = engine.match(prof_no_kpss, pos)
    assert res_none.status == MatchingStatus.BELIRSIZ
    assert "kpss" in res_none.unverified_fields
    assert "kpss" not in res_none.matched_fields

    res_low = engine.match(prof_low_score, pos)
    assert res_low.status == MatchingStatus.UYUMSUZ
    assert "kpss_score" in res_low.conflicted_fields

    res_ok = engine.match(prof_ok_score, pos)
    assert res_ok.status == MatchingStatus.ESLESIYOR
    card = format_position_card(job, pos, res_ok, index_on_page=1)
    assert "KPSS Yıl / Tür / Puan" in card
    assert "Sıralama puanı (eleme ölçütü değil)" not in card

    # Weighted formula posting with standalone '70' and job_id=5 (no 'KPSS yoksa 70' clause):
    # must NOT falsely trigger is_ranking_only; stays BELİRSİZ instead of auto-matching KPSS.
    assert not is_ranking_only_position(pos_with_70_note)
    res_w_none = engine.match(prof_no_kpss, pos_with_70_note)
    assert res_w_none.status == MatchingStatus.BELIRSIZ
    assert "kpss" in res_w_none.unverified_fields
    assert "kpss" not in res_w_none.matched_fields

    res_w_ok = engine.match(prof_ok_score, pos_with_70_note)
    assert res_w_ok.status == MatchingStatus.BELIRSIZ
    assert "kpss" in res_w_ok.unverified_fields
    assert any("puan formülü kontrol edilemedi" in n for n in res_w_ok.evidence_notes)


def test_3_arbitrary_id_and_institution_positive_synthetic_clauses(qual_db: str):
    """
    3) Bağımsız ID Pozitif Testi:
    job_id=999 (ve None) ve kurum adı 'Örnek Kamu Kurumu' olan sentetik pozisyonlarda
    saf metin kurallarından is_ranking_only, (c) bendi ve 2 kat / 3 kat tavan ayrımı doğru çalışır.
    """
    adapter = KariyerKapisiAdapter(QualificationRepository(qual_db))
    engine = MatchingEngine()

    clause_text = (
        "b) Fakültelerin dört yıllık bilgisayar mühendisliği, yazılım mühendisliği, "
        "elektrik mühendisliği, elektronik mühendisliği, elektrik-elektronik mühendisliği "
        "ve endüstri mühendisliği bölümlerinden mezun olmak.\n"
        "c) (b) bendinde belirtilenler dışında kalan dört yıllık eğitim veren fakültelerin "
        "mühendislik bölümlerinden mezun olanlar aylık brüt sözleşme ücret tavanının 2 katı için başvuru yapabilirler.\n"
        "KPSS puanı olmayanların puanı 70 kabul edilir; sıralamada KPSS P3 %70 ve YDS %30 esas alınır."
    )

    raw_positions = [
        {
            "ilanBaslik": "Kıdemli Sistem Uzmanı (Brüt Sözleşme Ücret Tavanının 3 Katına Kadar)",
            "unvan": "Kıdemli Sistem Uzmanı",
            "ilanMetni": clause_text,
            "kontenjanList": [{"il": "ANKARA", "kontenjan": 1}],
            "degerlemeAsamaList": [
                {"degerlemeAsamalariGuid": "syn-3x", "asamaAdi": "KPSS"}
            ],
        },
        {
            "ilanBaslik": "Yazılım Uzmanı (Brüt Sözleşme Ücret Tavanının 2 Katına Kadar)",
            "unvan": "Yazılım Uzmanı",
            "ilanMetni": clause_text,
            "kontenjanList": [{"il": "ANKARA", "kontenjan": 2}],
            "degerlemeAsamaList": [
                {"degerlemeAsamalariGuid": "syn-2x", "asamaAdi": "KPSS"}
            ],
        },
    ]

    # Note: preview_data=None to also prove sub-position text alone triggers text-based rules!
    job, positions = adapter.adapt_real_job(
        list_item={
            "guid": "SYN-ORNEK-999",
            "kurumAdi": "Örnek Kamu Kurumu",
            "ilanBaslik": "Sözleşmeli Bilişim Personeli Alımı",
        },
        positions_data=raw_positions,
        preview_data=None,
        fallback_job_id="SYN-ORNEK-999",
    )
    assert len(positions) == 2
    pos_3x, pos_2x = positions

    prof_bilg_no_kpss = build_profile_from_specs("lisans", "Bilgisayar Mühendisliği", [], True, qual_db)
    prof_makine_no_kpss = build_profile_from_specs("lisans", "Makine Mühendisliği", [], True, qual_db)

    for test_job_id in (999, None):
        pos_3x.job_id = test_job_id
        pos_2x.job_id = test_job_id

        # (b) graduate without KPSS -> EŞLEŞİYOR on both 3x and 2x (ranking-only KPSS)
        for p in (pos_3x, pos_2x):
            res_b = engine.match(prof_bilg_no_kpss, p)
            assert res_b.status == MatchingStatus.ESLESIYOR
            assert "kpss" in res_b.matched_fields
            assert "education" in res_b.matched_fields
            assert is_ranking_only_position(p)
            card = format_position_card(job, p, res_b, index_on_page=1)
            assert "Sıralama puanı (eleme ölçütü değil)" in card

        # Non-(b) engineering graduate: 3x -> UYUMSUZ, 2x -> BELİRSİZ
        res_m_3x = engine.match(prof_makine_no_kpss, pos_3x)
        assert res_m_3x.status == MatchingStatus.UYUMSUZ
        assert any("yalnızca (b) bendindeki" in n for n in res_m_3x.evidence_notes)

        res_m_2x = engine.match(prof_makine_no_kpss, pos_2x)
        assert res_m_2x.status == MatchingStatus.BELIRSIZ
        assert any("(c) bendi kapsamında olabilir (2 kat tavan)" in n for n in res_m_2x.evidence_notes)


def test_4_real_bddk_tak_gs_fixtures_preserved_with_arbitrary_job_ids(qual_db: str):
    """
    4) Mevcut Gerçek Fixture Koruması:
    BDDK (2 kat / 3 kat), TAK Bilişim ve Galatasaray fixture'ları
    farklı job_id değerleriyle (101, 102, 103) — hem doğrudan hem de eski DB
    biçiminde (bayraksız general_conditions + raw_data preview) — aynı sonuçları üretir.
    """
    adapter = KariyerKapisiAdapter(QualificationRepository(qual_db))
    engine = MatchingEngine()
    base = Path("tests/fixtures/gercek")

    prof_bilg_no_kpss = build_profile_from_specs("lisans", "Bilgisayar Mühendisliği", [], True, qual_db)
    prof_makine = build_profile_from_specs("lisans", "Makine Mühendisliği", ["2026:P3:85.0"], True, qual_db)

    specs = [
        ("BDDK", "bddk", 101),
        ("TAK Bilişim", "tak_bilisim", 102),
        ("Galatasaray", "galatasaray", 103),
    ]

    j_repo = JobRepository(qual_db)

    for label, slug, custom_id in specs:
        alt = json.loads((base / f"altilanlar_{slug}.json").read_text(encoding="utf-8-sig"))
        prev = json.loads((base / f"onizleme_{slug}.json").read_text(encoding="utf-8-sig"))
        job, positions = adapter.adapt_real_job(
            list_item={"guid": f"REAL-{slug}-{custom_id}", "kurumAdi": label, "ilanBaslik": label},
            positions_data=alt,
            preview_data=prev,
            fallback_job_id=f"REAL-{slug}-{custom_id}",
        )

        # In-memory check with custom job_id (101, 102, 103)
        for p in positions:
            p.job_id = custom_id
            res_b = engine.match(prof_bilg_no_kpss, p)
            assert res_b.status == MatchingStatus.ESLESIYOR
            assert "kpss" in res_b.matched_fields

            res_m = engine.match(prof_makine, p)
            if label == "BDDK":
                if "3 Kat" in (p.advertisement_title or ""):
                    assert res_m.status == MatchingStatus.UYUMSUZ
                    assert any("yalnızca (b) bendindeki" in n for n in res_m.evidence_notes)
                else:
                    assert res_m.status == MatchingStatus.BELIRSIZ
                    assert any("(c) bendi kapsamında olabilir (2 kat tavan)" in n for n in res_m.evidence_notes)
            elif label == "Galatasaray":
                assert res_m.status == MatchingStatus.BELIRSIZ
                assert any("(c) bendi kapsamında olabilir" in n for n in res_m.evidence_notes)
            elif label == "TAK Bilişim":
                assert res_m.status == MatchingStatus.UYUMSUZ
                assert "education" in res_m.conflicted_fields

        # Legacy DB roundtrip check: strip the new flags from stored general_conditions JSON
        # and ensure JobRepository re-derives them purely from jobs.raw_data preview text (no hardcoded job_id!)
        saved = j_repo.upsert_job_detailed(job, positions).job
        conn = sqlite3.connect(qual_db)
        try:
            cur = conn.cursor()
            cur.execute("SELECT id, general_conditions FROM job_positions WHERE job_id = ?", (saved.id,))
            for pid, gc_str in cur.fetchall():
                gc = json.loads(gc_str or "{}")
                for key in ("kpss_is_ranking_only", "has_c_clause", "has_c_clause_2x_limit"):
                    gc.pop(key, None)
                cur.execute(
                    "UPDATE job_positions SET general_conditions = ? WHERE id = ?",
                    (json.dumps(gc, ensure_ascii=False), pid),
                )
            conn.commit()
        finally:
            conn.close()

        reloaded = j_repo.get_job_by_id(saved.id)
        assert reloaded is not None
        assert reloaded.id not in (5, 9, 10)
        for p in reloaded.positions:
            res_b = engine.match(prof_bilg_no_kpss, p)
            assert res_b.status == MatchingStatus.ESLESIYOR
            assert "kpss" in res_b.matched_fields

            res_m = engine.match(prof_makine, p)
            if label == "BDDK":
                if "3 Kat" in (p.advertisement_title or ""):
                    assert res_m.status == MatchingStatus.UYUMSUZ
                else:
                    assert res_m.status == MatchingStatus.BELIRSIZ
            elif label == "Galatasaray":
                assert res_m.status == MatchingStatus.BELIRSIZ
            elif label == "TAK Bilişim":
                assert res_m.status == MatchingStatus.UYUMSUZ


def test_5_live_fetcher_readonly_does_not_create_or_modify_db(tmp_path: Path):
    """
    5) Salt Okunur live_fetcher Testi:
    write=False iken var olmayan bir db_path ile yeni DB dosyası oluşturulmaz;
    var olan bir DB ise yalnızca salt okunur açılarak bayt bayt ve mtime olarak korunur.
    """
    sample_jobs_data = [
        (
            {
                "guid": "RO-TEST-GUID",
                "kurumAdi": "Test Kurumu",
                "ilanBaslik": "Test Alımı",
                "ilanTuru": "Sözleşmeli Personel İlanları",
            },
            [
                {
                    "ilanBaslik": "Mühendis",
                    "unvan": "Mühendis",
                    "ilanMetni": "Bilgisayar Mühendisliği lisans programından mezun olmak.",
                    "kontenjanList": [{"il": "ANKARA", "kontenjan": 1}],
                    "degerlemeAsamaList": [
                        {"degerlemeAsamalariGuid": "ro-pos-1", "asamaAdi": "KPSS"}
                    ],
                }
            ],
            {"ilanMetni": "Önizleme metni"},
        )
    ]

    # Case A: Non-existent db_path with write=False -> must NOT create file
    non_existent_db = tmp_path / "must_not_be_created.sqlite3"
    assert not non_existent_db.exists()

    total_pos, _, _, _ = process_jobs_pipeline(
        sample_jobs_data,
        write=False,
        db_path=str(non_existent_db),
    )
    assert total_pos == 1
    assert not non_existent_db.exists()

    # Also verify QualificationRepository(non_existent, read_only=True) directly
    ro_missing = QualificationRepository(str(non_existent_db), read_only=True)
    assert ro_missing.count() == 0
    assert ro_missing.find_by_code("4001") == []
    assert ro_missing.search_programs("lisans", "Bilgisayar Mühendisliği") == []
    assert not non_existent_db.exists()

    # Case B: Existing DB with write=False -> byte-for-byte & mtime unchanged
    existing_db = tmp_path / "existing_ro.sqlite3"
    init_db(existing_db)
    QualificationService(
        data_dir=Path("data"),
        repo=QualificationRepository(str(existing_db)),
    ).import_all()

    before_sha = hashlib.sha256(existing_db.read_bytes()).hexdigest()
    before_mtime = existing_db.stat().st_mtime

    total_pos_b, _, _, _ = process_jobs_pipeline(
        sample_jobs_data,
        write=False,
        db_path=str(existing_db),
    )
    assert total_pos_b == 1
    assert hashlib.sha256(existing_db.read_bytes()).hexdigest() == before_sha
    assert existing_db.stat().st_mtime == before_mtime
