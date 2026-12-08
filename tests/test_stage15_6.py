"""Stage 15.6 regression tests:
1) Hard-wrapped bullet line merging (Alanya ALKÜ 9/9 positions: ST01 onlisans, full program lists, 9/9 min scores,
   no regression on YÖKAK / Zafer).
2) Level-filtered preview KPSS types (no P3 leakage into ortaogretim/onlisans on Alanya & Selçuk 4/B),
   preview KPSS min-score fallback (Selçuk 4/B 5/5 = 60.0, skipping YDS/ALES lines),
   and hyphenated KPSS year ranges ('2025 - 2026' on Rekabet Kurumu).
3) 'Üst öğrenim mezunu olmamak' -> no_higher_education=True (Alanya DP01) and plural age conjugations
   ('yaşını doldurmamış olmaları' -> en fazla 35 yaş on Rekabet Kurumu 4/4).
4) New institutional prefixes/suffixes, curly quotes, circumflex folding ('Yapay Zekâ Mühendisliği' -> 4635),
   hyphen/space equivalence ('Elektrik Elektronik Mühendisliği' -> 4611/4619), and external reference expansion
   (Selçuk P5 Hemşire) across Kültür ve Turizm (8/8), Rekabet (4/4), Dicle (3/3), İÜ-Cerrahpaşa (3/3), Sivas BTÜ (2/2).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest

from kamudan.cli import format_explain_reason
from kamudan.database import init_db
from kamudan.matching import MatchingEngine
from kamudan.models import MatchingStatus
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.repositories.user_repository import build_profile_from_specs
from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter
from kamudan.scrapers.text_parser import PositionTextParser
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
    db_file = tmp_path / "stage15_6.sqlite3"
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


def test_1_alanya_alku_wrapped_lines_level_kpss_and_no_higher_education(qual_db: str):
    """Alanya ALKÜ 9/9: wrapped lines merged, ST01 onlisans (3011), 9/9 min_score, level-filtered KPSS, DP01 no_higher."""
    engine = MatchingEngine()
    _, positions = _adapt_fixture(
        qual_db,
        "alanya_alku",
        "ALANYA ALAADDİN KEYKUBAT ÜNİVERSİTESİ REKTÖRLÜĞÜ",
        "4/B Sözleşmeli Personel Alım İlanı",
    )
    assert len(positions) == 9
    ps01, muh01, tk01, st01, st02, st03, br01, br02, dp01 = positions

    # Wrapped line restoration & codes
    assert ps01.education_level == "lisans" and _extract_codes(ps01.education_condition_tree) == ["4131"]
    assert muh01.education_level == "lisans" and _extract_codes(muh01.education_condition_tree) == ["4639"]
    assert tk01.education_level == "onlisans" and _extract_codes(tk01.education_condition_tree) == ["3035"]
    assert st01.education_level == "onlisans" and _extract_codes(st01.education_condition_tree) == ["3011"]
    assert not _has_unresolved(st01.education_condition_tree)
    assert "3023" in _extract_codes(st02.education_condition_tree) and _has_unresolved(st02.education_condition_tree)
    assert "3005" in _extract_codes(st03.education_condition_tree) and _has_unresolved(st03.education_condition_tree)

    # BR01 / BR02: full 7 İİBF programs resolved, 0 UNRESOLVED
    for br in (br01, br02):
        assert br.education_level == "lisans"
        assert not _has_unresolved(br.education_condition_tree)
        assert {"4421", "4429", "4431", "4443", "4459", "4503", "4507"}.issubset(set(_extract_codes(br.education_condition_tree)))

    # DP01: ortaogretim, 2001, no_higher_education=True
    assert dp01.education_level == "ortaogretim"
    assert _extract_codes(dp01.education_condition_tree) == ["2001"]
    assert _parse_gc(dp01).get("no_higher_education") is True

    # KPSS min scores (9/9) and level-filtered KPSS types (no P3 leakage on onlisans/ortaogretim)
    assert ps01.kpss_min_score == 70.0 and muh01.kpss_min_score == 70.0
    for pos in (tk01, st01, st02, st03, br01, br02, dp01):
        assert pos.kpss_min_score == 60.0

    for pos in (ps01, muh01, br01, br02):
        assert _parse_gc(pos).get("kpss_types") == ["P3"]
    for pos in (tk01, st01, st02, st03):
        assert _parse_gc(pos).get("kpss_types") == ["P93"]
    assert _parse_gc(dp01).get("kpss_types") == ["P94"]

    # Matching checks on DP01 (positive + low score negative + higher education negative)
    prof_lise_ok = build_profile_from_specs(level="ortaogretim", kpss_list=["2026:P94:78"], allow_general=True, db_path=qual_db)
    prof_lise_low = build_profile_from_specs(level="ortaogretim", kpss_list=["2026:P94:55"], allow_general=True, db_path=qual_db)
    prof_onlisans = build_profile_from_specs(
        level="onlisans", program="Bilgisayar Programcılığı", kpss_list=["2026:P93:78"], allow_general=True, db_path=qual_db
    )
    prof_lisans = build_profile_from_specs(level="lisans", program="Tarih", kpss_list=[], allow_general=True, db_path=qual_db)

    assert engine.match(prof_lise_ok, dp01).status == MatchingStatus.ESLESIYOR
    res_low = engine.match(prof_lise_low, dp01)
    assert res_low.status == MatchingStatus.UYUMSUZ and "kpss_score" in res_low.conflicted_fields
    assert engine.match(prof_onlisans, dp01).status == MatchingStatus.UYUMSUZ
    assert engine.match(prof_lisans, dp01).status == MatchingStatus.UYUMSUZ

    # Matching checks on BR01
    prof_iktisat_ok = build_profile_from_specs(
        level="lisans", program="İktisat", kpss_list=["2026:P3:70"], allow_general=True, db_path=qual_db
    )
    prof_iktisat_low = build_profile_from_specs(
        level="lisans", program="İktisat", kpss_list=["2026:P3:55"], allow_general=True, db_path=qual_db
    )
    assert engine.match(prof_iktisat_ok, br01).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_iktisat_low, br01).status == MatchingStatus.UYUMSUZ


def test_2_selcuk_4b_preview_kpss_fallback_level_filter_and_external_ref(qual_db: str):
    """Selçuk 4/B 5/5: preview min_score=60.0, level-filtered P3/P93/P94, P5 external ref, P6=4797, P7=3013."""
    engine = MatchingEngine()
    _, positions = _adapt_fixture(
        qual_db,
        "selcuk_4b",
        "SELÇUK ÜNİVERSİTESİ REKTÖRLÜĞÜ",
        "Sözleşmeli (4/B) Personel Alım İlanı",
    )
    assert len(positions) == 5
    p_hemsire, p_diyetisyen, p_dis, p_hizmetli, p_temizlik = positions

    for pos in positions:
        assert pos.kpss_min_score == 60.0
        assert _parse_gc(pos).get("kpss_years") == [2026]

    assert _parse_gc(p_hemsire).get("kpss_types") == ["P3"]
    assert _parse_gc(p_diyetisyen).get("kpss_types") == ["P3"]
    assert _parse_gc(p_dis).get("kpss_types") == ["P93"]
    assert _parse_gc(p_hizmetli).get("kpss_types") == ["P94"]
    assert _parse_gc(p_temizlik).get("kpss_types") == ["P94"]

    # P5 external reference, P6=4797, P7=3013, P8/P9=2001
    assert p_hemsire.education_condition_tree.get("is_external_reference") is True
    assert _extract_codes(p_diyetisyen.education_condition_tree) == ["4797"] and not _has_unresolved(p_diyetisyen.education_condition_tree)
    assert _extract_codes(p_dis.education_condition_tree) == ["3013"] and not _has_unresolved(p_dis.education_condition_tree)
    assert _extract_codes(p_hizmetli.education_condition_tree) == ["2001"]
    assert _extract_codes(p_temizlik.education_condition_tree) == ["2001"]

    # Negative & positive matching
    prof_lise_low = build_profile_from_specs(level="ortaogretim", kpss_list=["2026:P94:55"], allow_general=True, db_path=qual_db)
    prof_lise_ok = build_profile_from_specs(level="ortaogretim", kpss_list=["2026:P94:65"], allow_general=True, db_path=qual_db)
    prof_lisans = build_profile_from_specs(
        level="lisans", program="Bilgisayar Mühendisliği", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db
    )

    assert engine.match(prof_lise_low, p_hizmetli).status == MatchingStatus.UYUMSUZ
    assert engine.match(prof_lise_ok, p_hizmetli).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_lise_ok, p_temizlik).status == MatchingStatus.ESLESIYOR

    # No P3 leakage: Lisans P3:82 must be UYUMSUZ on P7/P8/P9, BELİRSİZ on P5 external ref
    assert engine.match(prof_lisans, p_dis).status == MatchingStatus.UYUMSUZ
    assert engine.match(prof_lisans, p_hizmetli).status == MatchingStatus.UYUMSUZ
    res_hemsire = engine.match(prof_lisans, p_hemsire)
    assert res_hemsire.status == MatchingStatus.BELIRSIZ
    assert "dış yönetmelik veya ek tablo atfı" in format_explain_reason(res_hemsire)


def test_3_kultur_turizm_zero_unresolved_all_8_positions(qual_db: str):
    """Kültür ve Turizm 8/8: 0 UNRESOLVED, KTU.YRD.1..8 prefixes stripped, exact codes & matching."""
    engine = MatchingEngine()
    _, positions = _adapt_fixture(
        qual_db,
        "kultur_turizm",
        "KÜLTÜR VE TURİZM BAKANLIĞI",
        "20 Kültür ve Turizm Uzman Yardımcılığı Yarışma Sınav Duyurusu",
    )
    assert len(positions) == 8

    expected_codes = [
        {"4747"},
        {"4757"},
        {"4639"},
        {"4677"},
        {"4421", "4431", "4443"},
        {"4503"},
        {"4507"},
        {"4183"},
    ]
    for pos, exp in zip(positions, expected_codes):
        assert not _has_unresolved(pos.education_condition_tree)
        assert set(_extract_codes(pos.education_condition_tree)) == exp
        assert pos.kpss_min_score == 80.0
        gc = _parse_gc(pos)
        assert gc.get("kpss_years") == [2025, 2026]
        assert any("en fazla 35 yaş" in c for c in gc.get("uncontrolled_conditions", []))

    prof_iktisat = build_profile_from_specs(
        level="lisans", program="İktisat", kpss_list=["2026:P28:82"], allow_general=True, db_path=qual_db
    )
    prof_isletme = build_profile_from_specs(
        level="lisans", program="İşletme", kpss_list=["2026:P28:82"], allow_general=True, db_path=qual_db
    )
    prof_sanat = build_profile_from_specs(
        level="lisans", program="Sanat Tarihi", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db
    )
    prof_iktisat_low = build_profile_from_specs(
        level="lisans", program="İktisat", kpss_list=["2026:P28:75"], allow_general=True, db_path=qual_db
    )

    assert engine.match(prof_iktisat, positions[4]).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_isletme, positions[4]).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_sanat, positions[7]).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_iktisat_low, positions[4]).status == MatchingStatus.UYUMSUZ


def test_4_rekabet_kurumu_years_age_circumflex_and_honest_unresolved(qual_db: str):
    """Rekabet Kurumu 4/4: 2025-2026 years, age 35, Hukuk (4419) & Bilişim (4531/4533/4534/4635) 0 UNRESOLVED."""
    engine = MatchingEngine()
    _, positions = _adapt_fixture(
        qual_db,
        "rekabet_kurumu",
        "REKABET KURUMU BAŞKANLIĞI",
        "Rekabet Uzman Yardımcılığı Giriş Sınavı",
    )
    assert len(positions) == 4
    p_genel, p_iktisat, p_hukuk, p_bilisim = positions

    for pos in positions:
        assert pos.kpss_min_score == 80.0
        gc = _parse_gc(pos)
        assert gc.get("kpss_years") == [2025, 2026]
        assert any("en fazla 35 yaş" in c for c in gc.get("uncontrolled_conditions", []))

    # Hukuk & Bilişim: 0 UNRESOLVED (including Yapay Zekâ -> 4635)
    assert not _has_unresolved(p_hukuk.education_condition_tree)
    assert _extract_codes(p_hukuk.education_condition_tree) == ["4419"]

    assert not _has_unresolved(p_bilisim.education_condition_tree)
    assert set(_extract_codes(p_bilisim.education_condition_tree)) == {"4531", "4533", "4534", "4635"}

    # Genel & İktisat: concrete codes resolved, only genuine non-CSV names remain UNRESOLVED
    assert {"4421", "4431", "4433", "4443", "4703"}.issubset(set(_extract_codes(p_genel.education_condition_tree)))
    assert {"4421", "4427", "4431", "4443", "4515", "4525", "4527"}.issubset(set(_extract_codes(p_iktisat.education_condition_tree)))
    assert _has_unresolved(p_genel.education_condition_tree)
    assert _has_unresolved(p_iktisat.education_condition_tree)

    # Matching
    prof_hukuk = build_profile_from_specs(level="lisans", program="Hukuk", kpss_list=["2026:P4:82"], allow_general=True, db_path=qual_db)
    prof_hukuk_low = build_profile_from_specs(level="lisans", program="Hukuk", kpss_list=["2026:P4:75"], allow_general=True, db_path=qual_db)
    prof_iktisat = build_profile_from_specs(level="lisans", program="İktisat", kpss_list=["2026:P14:82"], allow_general=True, db_path=qual_db)
    prof_bilgisayar = build_profile_from_specs(
        level="lisans", program="Bilgisayar Mühendisliği", kpss_list=["2026:P1:82"], allow_general=True, db_path=qual_db
    )
    prof_yapay_zeka = build_profile_from_specs(
        level="lisans", program="Yapay Zeka Mühendisliği", kpss_list=["2026:P1:82"], allow_general=True, db_path=qual_db
    )

    assert engine.match(prof_hukuk, p_hukuk).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_hukuk_low, p_hukuk).status == MatchingStatus.UYUMSUZ
    assert engine.match(prof_iktisat, p_iktisat).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_bilgisayar, p_bilisim).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_yapay_zeka, p_bilisim).status == MatchingStatus.ESLESIYOR


def test_5_dicle_kalkinma_pre_list_yok_and_hyphen_equivalence(qual_db: str):
    """Dicle Kalkınma Ajansı 3/3: 0 UNRESOLVED, pre-list YÖK stripped, Elektrik Elektronik -> 4611/4619."""
    engine = MatchingEngine()
    _, positions = _adapt_fixture(
        qual_db,
        "dicle_kalkinma",
        "DİCLE KALKINMA AJANSI",
        "4 Uzman Personel Alım İlanı",
    )
    assert len(positions) == 3
    u1, u2, u3 = positions

    for pos in positions:
        assert not _has_unresolved(pos.education_condition_tree)
        assert pos.kpss_min_score == 80.0

    assert set(_extract_codes(u1.education_condition_tree)) == {"4421", "4431", "4443", "4459"}
    assert set(_extract_codes(u2.education_condition_tree)) == {"4419", "4429", "4503", "4507"}
    u3_codes = set(_extract_codes(u3.education_condition_tree))
    assert {"4525", "4531", "4611", "4619", "4639", "4669", "4677", "4703", "4757"}.issubset(u3_codes)

    prof_iktisat = build_profile_from_specs(level="lisans", program="İktisat", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db)
    prof_kamu = build_profile_from_specs(level="lisans", program="Kamu Yönetimi", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db)
    prof_ee = build_profile_from_specs(
        level="lisans", program="Elektrik-Elektronik Mühendisliği", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db
    )

    assert engine.match(prof_iktisat, u1).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_kamu, u2).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_ee, u3).status == MatchingStatus.ESLESIYOR


def test_6_iuc_and_sivas_btu_vocational_high_school_fields(qual_db: str):
    """İÜ-Cerrahpaşa (P16=2043, P17 honest UNRESOLVED) & Sivas BTÜ (2/2=2061)."""
    _, iuc_positions = _adapt_fixture(
        qual_db,
        "iuc_4b",
        "İSTANBUL ÜNİVERSİTESİ-CERRAHPAŞA REKTÖRLÜĞÜ",
        "Sözleşmeli Personel Alım İlanı",
    )
    assert len(iuc_positions) == 3
    p_hemsire, p_hasta, p_makine_dal = iuc_positions

    assert _extract_codes(p_hemsire.education_condition_tree) == ["4605"] and not _has_unresolved(p_hemsire.education_condition_tree)
    assert _extract_codes(p_hasta.education_condition_tree) == ["2043"] and not _has_unresolved(p_hasta.education_condition_tree)
    # Single vocational branch ('Makine Bakım Onarım Dalı') must NOT be fabricated to broad 2061
    assert _extract_codes(p_makine_dal.education_condition_tree) == []
    assert _has_unresolved(p_makine_dal.education_condition_tree)

    _, sivas_positions = _adapt_fixture(
        qual_db,
        "sivas_btu",
        "SİVAS BİLİM VE TEKNOLOJİ ÜNİVERSİTESİ REKTÖRLÜĞÜ",
        "Sözleşmeli Personel Alım İlanı",
    )
    assert len(sivas_positions) == 2
    for pos in sivas_positions:
        assert pos.education_level == "ortaogretim"
        assert not _has_unresolved(pos.education_condition_tree)
        assert _extract_codes(pos.education_condition_tree) == ["2061"]
        assert pos.kpss_min_score == 60.0
        assert _parse_gc(pos).get("kpss_types") == ["P94"]


def test_7_preview_kpss_min_score_fallback_never_reads_yds_or_ales(qual_db: str):
    """Negative safety check: preview fallback must ignore YDS/ALES min scores and never fabricate KPSS min score."""
    parser = PositionTextParser(QualificationRepository(qual_db))
    parsed = parser.parse(
        raw_position={
            "unvan": "UZMAN",
            "ilanBaslik": "Uzman",
            "ilanMetni": "- Yükseköğretim kurumlarının İktisat bölümünden mezun olmak.",
            "kontenjanList": [],
        },
        preview_text=(
            "GENEL ŞARTLAR\n"
            "1) YDS veya e-YDS'den en az 70 puan almış olmak.\n"
            "2) ALES'ten en az 75 puan almış olmak.\n"
        ),
    )
    assert parsed.kpss_min_score is None

