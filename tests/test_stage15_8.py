"""Stage 15.8 regression tests:
1) cli.get_job_short_name word-boundary protection: TÜRKİYE SU ENSTİTÜSÜ BAŞKANLIĞI != 'İTÜ',
   İSTANBUL TEKNİK ÜNİVERSİTESİ REKTÖRLÜĞÜ == 'İTÜ'.
2) YTB general bachelor's (4001) recognition without breaking external-reference/broad-umbrella guards.
3) Tarım ve Orman Uzman Yrd. (7/7): external table fallback to advertisement_title (7/7 0 UNRESOLVED),
   word-only Turkish age limit ('otuz beş' -> en fazla 35 yaş), positive & negative score matching.
4) Sağlık Bakanlığı Müfettiş Yrd. (2/2): shared-body title scope narrowing prevents Hukuk <-> İİBF
   cross-contamination, word-only age limit ('en fazla 35 yaş'), min_score=80.0 enforcement.
5) Ankara Kalkınma Ajansı (2/2): 'X puandan az olmamak üzere' KPSS min score + YDS->KPSS leakage guard
   (P12 min=80.0 + 9 concrete title programs; P13 min=70.0 + is_external_reference=True).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from kamudan.cli import format_explain_reason, get_job_short_name
from kamudan.database import init_db
from kamudan.matching import MatchingEngine
from kamudan.models import Job, MatchingStatus
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.repositories.user_repository import build_profile_from_specs
from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter
from kamudan.services.qualification_service import QualificationService

FIXTURES_DIR = Path("tests/fixtures/gercek")


def _load_fixture_pair(slug: str) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    alt_path = FIXTURES_DIR / f"altilanlar_{slug}.json"
    prev_path = FIXTURES_DIR / f"onizleme_{slug}.json"
    positions_data = json.loads(alt_path.read_text(encoding="utf-8"))
    preview_data = json.loads(prev_path.read_text(encoding="utf-8"))
    return positions_data, preview_data


def _has_unresolved(node: dict[str, Any] | None) -> bool:
    if not isinstance(node, dict):
        return False
    if node.get("node_type") == "UNRESOLVED":
        return True
    return any(_has_unresolved(child) for child in node.get("children", []))


def _extract_codes(node: dict[str, Any] | None) -> list[str]:
    if not isinstance(node, dict):
        return []
    if node.get("node_type") == "QUALIFICATION_CODE":
        return [str(node.get("value"))]
    codes: list[str] = []
    for child in node.get("children", []):
        codes.extend(_extract_codes(child))
    return codes


def _parse_gc(pos) -> dict[str, Any]:
    gc = pos.general_conditions
    if isinstance(gc, str):
        return json.loads(gc)
    return gc if isinstance(gc, dict) else {}


@pytest.fixture
def qual_db(tmp_path: Path) -> str:
    """Isolated temporary DB populated with official qualification codes."""
    db_file = tmp_path / "stage15_8.sqlite3"
    init_db(db_file)
    q_repo = QualificationRepository(str(db_file))
    QualificationService(data_dir=Path("data"), repo=q_repo).import_all()
    return str(db_file)


def _adapt_fixture(qual_db: str, slug: str, kurum: str, title: str):
    adapter = KariyerKapisiAdapter(QualificationRepository(qual_db))
    positions_data, preview_data = _load_fixture_pair(slug)
    return adapter.adapt_real_job(
        list_item={"guid": f"FIX-{slug}", "kurumAdi": kurum, "ilanBaslik": title},
        positions_data=positions_data,
        preview_data=preview_data,
        fallback_job_id=f"FIX-{slug}",
    )


def test_1_cli_short_name_suen_not_itu_and_suen_parsing(qual_db: str):
    """SUEN must never be abbreviated as 'İTÜ' due to 'ENSTİTÜSÜ' substring; İTÜ still maps to 'İTÜ'."""
    assert get_job_short_name("TÜRKİYE SU ENSTİTÜSÜ BAŞKANLIĞI") != "İTÜ"
    assert get_job_short_name("İSTANBUL TEKNİK ÜNİVERSİTESİ REKTÖRLÜĞÜ") == "İTÜ"
    assert get_job_short_name(Job(source_job_id="1", title="Test", institution="TÜRKİYE SU ENSTİTÜSÜ BAŞKANLIĞI", source_hash="h1", raw_data="{}")) != "İTÜ"
    assert get_job_short_name(Job(source_job_id="2", title="Test", institution="İstanbul Teknik Üniversitesi", source_hash="h2", raw_data="{}")) == "İTÜ"

    engine = MatchingEngine()
    job, positions = _adapt_fixture(
        qual_db,
        "suen",
        "TÜRKİYE SU ENSTİTÜSÜ BAŞKANLIĞI",
        "Sözleşmeli Personel Alım İlanı - Bilgisayar Mühendisi",
    )
    assert get_job_short_name(job) != "İTÜ"
    assert len(positions) == 1
    pos = positions[0]
    assert not _has_unresolved(pos.education_condition_tree)
    assert _extract_codes(pos.education_condition_tree) == ["4531"]
    assert pos.kpss_min_score == 70.0
    assert _parse_gc(pos).get("kpss_types") == ["P3"]

    prof_bm_ok = build_profile_from_specs(
        level="lisans", program="Bilgisayar Mühendisliği", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db
    )
    prof_bm_low = build_profile_from_specs(
        level="lisans", program="Bilgisayar Mühendisliği", kpss_list=["2026:P3:65"], allow_general=True, db_path=qual_db
    )
    assert engine.match(prof_bm_ok, pos).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_bm_low, pos).status == MatchingStatus.UYUMSUZ


def test_2_ytb_open_bachelors_4001_matching(qual_db: str):
    """YTB Alan Uzmanı: open bachelor's clause -> 4001 (0 UNRESOLVED); lisans EŞLEŞİYOR, lise/onlisans UYUMSUZ."""
    engine = MatchingEngine()
    _, positions = _adapt_fixture(
        qual_db,
        "ytb",
        "YURTDIŞI TÜRKLER VE AKRABA TOPLULUKLAR BAŞKANLIĞI",
        "Alan Uzmanı Alım İlanı 2026",
    )
    assert len(positions) == 1
    pos = positions[0]
    assert pos.education_level == "lisans"
    assert not _has_unresolved(pos.education_condition_tree)
    assert _extract_codes(pos.education_condition_tree) == ["4001"]
    assert pos.kpss_min_score is None

    prof_hukuk = build_profile_from_specs(level="lisans", program="Hukuk", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db)
    prof_tarih_no_kpss = build_profile_from_specs(level="lisans", program="Tarih", kpss_list=[], allow_general=True, db_path=qual_db)
    prof_bm = build_profile_from_specs(
        level="lisans", program="Bilgisayar Mühendisliği", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db
    )
    prof_lise = build_profile_from_specs(level="ortaogretim", kpss_list=["2026:P94:78"], allow_general=True, db_path=qual_db)
    prof_onlisans = build_profile_from_specs(
        level="onlisans", program="Bilgisayar Programcılığı", kpss_list=["2026:P93:78"], allow_general=True, db_path=qual_db
    )

    assert engine.match(prof_hukuk, pos).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_tarih_no_kpss, pos).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_bm, pos).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_lise, pos).status == MatchingStatus.UYUMSUZ
    assert engine.match(prof_onlisans, pos).status == MatchingStatus.UYUMSUZ


def test_3_tarim_uzman_7_of_7_title_resolution_and_word_age(qual_db: str):
    """Tarım Uzman Yrd. 7/7: external table -> title resolution (0 UNRESOLVED), 'otuz beş' -> age 35, exact matching."""
    engine = MatchingEngine()
    _, positions = _adapt_fixture(
        qual_db,
        "tarim_uzman",
        "TARIM VE ORMAN BAKANLIĞI",
        "Tarım ve Orman Uzman Yardımcılığı Yarışma Sınav İlanı",
    )
    assert len(positions) == 7

    expected_codes = [
        {"4825"},  # Ziraat Müh.
        {"4799"},  # Gıda Müh.
        {"4607"},  # Veteriner
        {"4525"},  # İstatistik
        {"4421", "4429", "4431", "4443", "4459", "4503"},  # İİBF 6 program
        {"4517"},  # Matematik
        {"4531"},  # Bilgisayar Müh.
    ]
    for pos, exp in zip(positions, expected_codes):
        assert not _has_unresolved(pos.education_condition_tree)
        assert set(_extract_codes(pos.education_condition_tree)) == exp
        assert pos.kpss_min_score == 70.0
        gc = _parse_gc(pos)
        assert gc.get("kpss_years") == [2025, 2026]
        assert any("en fazla 35 yaş" in c for c in gc.get("uncontrolled_conditions", []))

    prof_bm = build_profile_from_specs(
        level="lisans", program="Bilgisayar Mühendisliği", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db
    )
    prof_iktisat = build_profile_from_specs(
        level="lisans", program="İktisat", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db
    )
    prof_isletme = build_profile_from_specs(
        level="lisans", program="İşletme", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db
    )
    prof_iktisat_low = build_profile_from_specs(
        level="lisans", program="İktisat", kpss_list=["2026:P3:65"], allow_general=True, db_path=qual_db
    )

    # Bilgisayar Müh. matches ONLY positions[6]
    bm_matches = [i for i, p in enumerate(positions) if engine.match(prof_bm, p).status == MatchingStatus.ESLESIYOR]
    assert bm_matches == [6]

    # İktisat & İşletme match ONLY positions[4]
    ikt_matches = [i for i, p in enumerate(positions) if engine.match(prof_iktisat, p).status == MatchingStatus.ESLESIYOR]
    isl_matches = [i for i, p in enumerate(positions) if engine.match(prof_isletme, p).status == MatchingStatus.ESLESIYOR]
    assert ikt_matches == [4]
    assert isl_matches == [4]

    # Score 65 (< 70.0) -> UYUMSUZ
    res_low = engine.match(prof_iktisat_low, positions[4])
    assert res_low.status == MatchingStatus.UYUMSUZ
    assert "kpss_score" in res_low.conflicted_fields


def test_4_saglik_mufettis_no_cross_contamination_and_word_age(qual_db: str):
    """Sağlık Bakanlığı Müfettiş Yrd.: title scope narrowing separates İİBF (P10) vs Hukuk (P11); age 35; min=80."""
    engine = MatchingEngine()
    _, positions = _adapt_fixture(
        qual_db,
        "saglik_mufettis",
        "SAĞLIK BAKANLIĞI",
        "Teftiş Kurulu Başkanlığı Müfettiş Yardımcılığı Giriş Sınavı İlanı",
    )
    assert len(positions) == 2
    p_iibf, p_hukuk = positions

    for pos in positions:
        assert pos.kpss_min_score == 80.0
        gc = _parse_gc(pos)
        assert any("en fazla 35 yaş" in c for c in gc.get("uncontrolled_conditions", []))

    # P11 (Hukuk): ONLY 4419, 0 UNRESOLVED
    assert not _has_unresolved(p_hukuk.education_condition_tree)
    assert _extract_codes(p_hukuk.education_condition_tree) == ["4419"]

    # P10 (İİBF/SBF/İktisat/İşletme): 4421, 4431, 4443 + honest faculty UNRESOLVED, NO 4419
    p10_codes = set(_extract_codes(p_iibf.education_condition_tree))
    assert p10_codes == {"4421", "4431", "4443"}
    assert "4419" not in p10_codes

    prof_hukuk = build_profile_from_specs(
        level="lisans", program="Hukuk", kpss_list=["2026:P48:82"], allow_general=True, db_path=qual_db
    )
    prof_iktisat = build_profile_from_specs(
        level="lisans", program="İktisat", kpss_list=["2026:P48:82"], allow_general=True, db_path=qual_db
    )
    prof_isletme = build_profile_from_specs(
        level="lisans", program="İşletme", kpss_list=["2026:P48:82"], allow_general=True, db_path=qual_db
    )
    prof_hukuk_low = build_profile_from_specs(
        level="lisans", program="Hukuk", kpss_list=["2026:P48:75"], allow_general=True, db_path=qual_db
    )
    prof_iktisat_low = build_profile_from_specs(
        level="lisans", program="İktisat", kpss_list=["2026:P48:75"], allow_general=True, db_path=qual_db
    )

    # Zero cross-contamination
    assert engine.match(prof_hukuk, p_hukuk).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_hukuk, p_iibf).status == MatchingStatus.UYUMSUZ

    assert engine.match(prof_iktisat, p_iibf).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_iktisat, p_hukuk).status == MatchingStatus.UYUMSUZ

    assert engine.match(prof_isletme, p_iibf).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_isletme, p_hukuk).status == MatchingStatus.UYUMSUZ

    # Score 75 (< 80.0) -> UYUMSUZ on both
    assert engine.match(prof_hukuk_low, p_hukuk).status == MatchingStatus.UYUMSUZ
    assert engine.match(prof_iktisat_low, p_iibf).status == MatchingStatus.UYUMSUZ


def test_5_ankara_kalkinma_az_olmamak_yds_guard_and_tablo_handling(qual_db: str):
    """Ankara Kalkınma Ajansı: P12 min=80 (no YDS 70 leak) + 9 title codes; P13 min=70 + external ref BELİRSİZ."""
    engine = MatchingEngine()
    _, positions = _adapt_fixture(
        qual_db,
        "ankara_kalkinma",
        "ANKARA KALKINMA AJANSI",
        "Personel Alımı",
    )
    assert len(positions) == 2
    p_uzman, p_destek = positions

    # P12 (Uzman): min=80.0 (NOT 70.0 from YDS!), 0 UNRESOLVED, all 9 concrete title programs resolved
    assert p_uzman.kpss_min_score == 80.0
    assert not _has_unresolved(p_uzman.education_condition_tree)
    assert set(_extract_codes(p_uzman.education_condition_tree)) == {
        "4129", "4421", "4427", "4429", "4431", "4443", "4459", "4524", "4525"
    }

    # P13 (Destek Personeli): min=70.0, external table reference (no fabricated code)
    assert p_destek.kpss_min_score == 70.0
    assert _extract_codes(p_destek.education_condition_tree) == []
    assert p_destek.education_condition_tree.get("is_external_reference") is True

    prof_ikt_75 = build_profile_from_specs(
        level="lisans", program="İktisat", kpss_list=["2026:P3:75"], allow_general=True, db_path=qual_db
    )
    prof_ikt_82 = build_profile_from_specs(
        level="lisans", program="İktisat", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db
    )
    prof_hukuk_82 = build_profile_from_specs(
        level="lisans", program="Hukuk", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db
    )
    prof_lisans_65 = build_profile_from_specs(
        level="lisans", program="Tarih", kpss_list=["2026:P3:65"], allow_general=True, db_path=qual_db
    )
    prof_lisans_75 = build_profile_from_specs(
        level="lisans", program="Tarih", kpss_list=["2026:P3:75"], allow_general=True, db_path=qual_db
    )

    # P12 matching
    res_p12_low = engine.match(prof_ikt_75, p_uzman)
    assert res_p12_low.status == MatchingStatus.UYUMSUZ and "kpss_score" in res_p12_low.conflicted_fields
    assert engine.match(prof_ikt_82, p_uzman).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_hukuk_82, p_uzman).status == MatchingStatus.UYUMSUZ

    # P13 matching (65 < 70 -> UYUMSUZ; 75 >= 70 -> cautious BELİRSİZ with external reference reason)
    res_p13_low = engine.match(prof_lisans_65, p_destek)
    assert res_p13_low.status == MatchingStatus.UYUMSUZ and "kpss_score" in res_p13_low.conflicted_fields
    res_p13_ok = engine.match(prof_lisans_75, p_destek)
    assert res_p13_ok.status == MatchingStatus.BELIRSIZ
    assert "dış yönetmelik veya ek tablo atfı" in format_explain_reason(res_p13_ok)
