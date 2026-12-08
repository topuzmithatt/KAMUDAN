"""Stage 15.4 regression tests:
1) Parenthesized KPSS types (KPSSP(3)/(93)/(94)), word-first min score ('seksen (80) ve üzerinde puan'),
   and sub-line KPSS score type collection (Zafer Kalkınma Ajansı).
2) False-positive ALES prevention ('müdahalesi') and Türk-Alman Ünv. c2x ceiling detection (3x UYUMSUZ, 2x BELİRSİZ).
3) Multi-level education support: AB Bşk. Şoför (ortaogretim/onlisans -> 2001/3001) and HSK VHKİ (en az lise -> 2001/3001/4001).
4) Multi-digit item numbers (1.2-), institutional prefixes, dual-group preservation (SGK 'fakültelerinden veya ... bölümlerinden'),
   and slash-separated program resolution (KGM 4/B Büro Personeli -> 0 UNRESOLVED).
5) Forward continuation lines ('aşağıda belirtilen' on Zafer Kalkınma Ajansı), broad umbrella handling (Şehir ve Bölge Planlama
   EŞLEŞİYOR, Bilgisayar Müh. cautious BELİRSİZ), open faculty reference (HSK İstatistikçi -> is_external_reference),
   and TÜBA document-line filtering + postgraduate multi-level (yuksek_lisans/doktora).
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
    db_file = tmp_path / "stage15_4.sqlite3"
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


def test_1_sgk_mufettis_word_paren_score_hukuk_and_dual_group(qual_db: str):
    """SGK Müfettiş Yrd.: 'seksen (80)' -> 80.0, Hukuk (4419) + 6 extra depts resolved, P48:79 UYUMSUZ, P48:82 EŞLEŞİYOR."""
    engine = MatchingEngine()
    _, positions = _adapt_fixture(qual_db, "sgk_mufettis", "SOSYAL GÜVENLİK KURUMU BAŞKANLIĞI", "Müfettiş Yrd.")
    assert len(positions) == 1
    pos = positions[0]

    assert pos.kpss_min_score == 80.0
    gc = _parse_gc(pos)
    assert gc.get("kpss_types") == ["P43", "P48"]
    assert gc.get("kpss_years") == [2025, 2026]

    codes = set(_extract_codes(pos.education_condition_tree))
    # Hukuk (4419), İktisat (4421), İşletme (4431), Sosyal Hizmetler (4177), Sağlık İdaresi/Yönetimi (4597), Aktüerya/Bankacılık/Sigortacılık
    assert {"4419", "4421", "4431", "4177", "4597"}.issubset(codes)

    prof_iktisat_low = build_profile_from_specs(
        level="lisans", program="İktisat", kpss_list=["2026:P48:79"], allow_general=True, db_path=qual_db
    )
    res_low = engine.match(prof_iktisat_low, pos)
    assert res_low.status == MatchingStatus.UYUMSUZ
    assert "kpss_score" in res_low.conflicted_fields

    prof_hukuk = build_profile_from_specs(
        level="lisans", program="Hukuk", kpss_list=["2026:P48:82"], allow_general=True, db_path=qual_db
    )
    prof_iktisat = build_profile_from_specs(
        level="lisans", program="İktisat", kpss_list=["2026:P48:82"], allow_general=True, db_path=qual_db
    )
    prof_sosyal = build_profile_from_specs(
        level="lisans", program="Sosyal Hizmetler", kpss_list=["2026:P43:82"], allow_general=True, db_path=qual_db
    )
    assert engine.match(prof_hukuk, pos).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_iktisat, pos).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_sosyal, pos).status == MatchingStatus.ESLESIYOR


def test_2_turk_alman_c2x_limit_and_no_false_ales(qual_db: str):
    """Türk-Alman Bilişim: c2x=True on all 4, no ALES false positive on 'müdahalesi', 3x UYUMSUZ / 2x BELİRSİZ for non-(b)."""
    engine = MatchingEngine()
    _, positions = _adapt_fixture(qual_db, "turk_alman_bilisim", "TÜRK-ALMAN ÜNİVERSİTESİ", "Bilişim")
    assert len(positions) == 4

    for pos in positions:
        gc = _parse_gc(pos)
        assert gc.get("has_c_clause") is True
        assert gc.get("has_c_clause_2x_limit") is True
        assert not any("ALES:" in u for u in (pos.uncontrolled_conditions or []))

    prof_bilg = build_profile_from_specs(
        level="lisans", program="Bilgisayar Mühendisliği", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db
    )
    prof_hukuk = build_profile_from_specs(
        level="lisans", program="Hukuk", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db
    )
    prof_tarih = build_profile_from_specs(
        level="lisans", program="Tarih", kpss_list=[], allow_general=True, db_path=qual_db
    )

    for pos in positions:
        assert engine.match(prof_bilg, pos).status == MatchingStatus.ESLESIYOR

    pos_3x = [p for p in positions if "3 kat" in (p.advertisement_title or "").lower()]
    pos_2x = [p for p in positions if "2 kat" in (p.advertisement_title or "").lower()]
    assert len(pos_3x) == 2
    assert len(pos_2x) == 2

    for p3 in pos_3x:
        assert engine.match(prof_hukuk, p3).status == MatchingStatus.UYUMSUZ
        assert engine.match(prof_tarih, p3).status == MatchingStatus.UYUMSUZ
    for p2 in pos_2x:
        res_h = engine.match(prof_hukuk, p2)
        assert res_h.status == MatchingStatus.BELIRSIZ
        assert "2 kat tavan" in format_explain_reason(res_h)
        assert engine.match(prof_tarih, p2).status == MatchingStatus.BELIRSIZ


def test_3_ab_sofor_multi_level_ortaogretim_and_onlisans(qual_db: str):
    """AB Bşk. Şoför accepts ortaogretim (2001, P94>=70) AND onlisans (3001, P93>=70); score 65 is UYUMSUZ."""
    engine = MatchingEngine()
    _, positions = _adapt_fixture(qual_db, "ab_sofor", "AVRUPA BİRLİĞİ BAŞKANLIĞI", "Şoför")
    assert len(positions) == 1
    pos = positions[0]

    assert pos.education_level == "ortaogretim"
    assert _parse_gc(pos).get("accepted_education_levels") == ["ortaogretim", "onlisans"]
    assert sorted(_extract_codes(pos.education_condition_tree)) == ["2001", "3001"]
    assert not _has_unresolved(pos.education_condition_tree)
    assert pos.kpss_min_score == 70.0

    prof_lise = build_profile_from_specs(
        level="ortaogretim", program=None, kpss_list=["2026:P94:78"], allow_general=True, db_path=qual_db
    )
    prof_onlisans = build_profile_from_specs(
        level="onlisans", program="Bilgisayar Programcılığı", kpss_list=["2026:P93:78"], allow_general=True, db_path=qual_db
    )
    prof_low = build_profile_from_specs(
        level="ortaogretim", program=None, kpss_list=["2026:P94:65"], allow_general=True, db_path=qual_db
    )

    assert engine.match(prof_lise, pos).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_onlisans, pos).status == MatchingStatus.ESLESIYOR
    res_low = engine.match(prof_low, pos)
    assert res_low.status == MatchingStatus.UYUMSUZ
    assert "kpss_score" in res_low.conflicted_fields


def test_4_hsk_b_grubu_parenthesized_kpss_vhki_multi_level_and_external_ref(qual_db: str):
    """HSK B Grubu: KPSSP(3)/(93)/(94) parsed; İstatistikçi external ref -> BELİRSİZ; VHKİ multi-level -> EŞLEŞİYOR."""
    engine = MatchingEngine()
    _, positions = _adapt_fixture(qual_db, "hsk_b_grubu", "HAKİMLER VE SAVCILAR KURULU", "8 Personel")
    assert len(positions) == 2

    ist_pos, vhki_pos = positions[0], positions[1]
    assert _parse_gc(ist_pos).get("kpss_types") == ["P3"]
    assert isinstance(ist_pos.education_condition_tree, dict)
    assert ist_pos.education_condition_tree.get("is_external_reference") is True

    assert _parse_gc(vhki_pos).get("kpss_types") == ["P3", "P93", "P94"]
    assert _parse_gc(vhki_pos).get("accepted_education_levels") == ["ortaogretim", "onlisans", "lisans"]
    assert sorted(_extract_codes(vhki_pos.education_condition_tree)) == ["2001", "3001", "4001"]
    assert any("Belge/Sertifika" in u for u in (vhki_pos.uncontrolled_conditions or []))

    prof_lise = build_profile_from_specs(
        level="ortaogretim", program=None, kpss_list=["2026:P94:78"], allow_general=True, db_path=qual_db
    )
    prof_onlisans = build_profile_from_specs(
        level="onlisans", program="Bilgisayar Programcılığı", kpss_list=["2026:P93:78"], allow_general=True, db_path=qual_db
    )
    prof_lisans = build_profile_from_specs(
        level="lisans", program="Hukuk", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db
    )

    assert engine.match(prof_lise, vhki_pos).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_onlisans, vhki_pos).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_lisans, vhki_pos).status == MatchingStatus.ESLESIYOR

    res_ist = engine.match(prof_lisans, ist_pos)
    assert res_ist.status == MatchingStatus.BELIRSIZ
    assert "dış yönetmelik veya ek tablo atfı" in format_explain_reason(res_ist)


def test_5_kgm_mufettis_multi_digit_prefix_and_4b_slash_resolution(qual_db: str):
    """KGM Müfettiş Yrd. strips '1.2-' (İnşaat Müh. 4669, Hukuk 4419); KGM 4/B Büro resolves '/' -> 0 UNRESOLVED."""
    engine = MatchingEngine()
    _, muf_positions = _adapt_fixture(qual_db, "kgm_mufettis", "KARAYOLLARI GENEL MÜDÜRLÜĞÜ", "Müfettiş Yrd.")
    assert len(muf_positions) == 2

    insaat_pos, iibf_pos = muf_positions[0], muf_positions[1]
    assert _extract_codes(insaat_pos.education_condition_tree) == ["4669"]
    assert not _has_unresolved(insaat_pos.education_condition_tree)
    assert "4419" in _extract_codes(iibf_pos.education_condition_tree)

    prof_insaat = build_profile_from_specs(
        level="lisans", program="İnşaat Mühendisliği", kpss_list=["2026:P2:82"], allow_general=True, db_path=qual_db
    )
    prof_hukuk = build_profile_from_specs(
        level="lisans", program="Hukuk", kpss_list=["2026:P48:82"], allow_general=True, db_path=qual_db
    )
    assert engine.match(prof_insaat, insaat_pos).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_hukuk, iibf_pos).status == MatchingStatus.ESLESIYOR

    _, kgm4b_positions = _adapt_fixture(qual_db, "kgm_4b", "KARAYOLLARI GENEL MÜDÜRLÜĞÜ", "Sözleşmeli Personel")
    assert len(kgm4b_positions) == 6
    assert all(not _has_unresolved(p.education_condition_tree) for p in kgm4b_positions)


def test_6_zafer_kalkinma_continuation_lines_kpss_sublines_and_broad_umbrella(qual_db: str):
    """Zafer Kalkınma Ajansı parses continuation lines & sub-line KPSS types; İİBF 0 UNRESOLVED; Mühendislik broad umbrella."""
    engine = MatchingEngine()
    _, positions = _adapt_fixture(qual_db, "zafer_kalkinma", "ZAFER KALKINMA AJANSI", "Uzman Personel")
    assert len(positions) == 2

    muh_pos, iibf_pos = positions[0], positions[1]
    assert _parse_gc(muh_pos).get("kpss_types") == ["P1", "P2", "P3"]
    assert muh_pos.kpss_min_score == 80.0
    assert _extract_codes(muh_pos.education_condition_tree) == ["4757"]
    assert muh_pos.education_condition_tree.get("has_broad_umbrella") is True

    assert not _has_unresolved(iibf_pos.education_condition_tree)
    iibf_kt = _parse_gc(iibf_pos).get("kpss_types") or []
    for req_t in ("P12", "P14", "P19", "P24", "P29", "P34", "P39"):
        assert req_t in iibf_kt

    prof_sbp = build_profile_from_specs(
        level="lisans", program="Şehir ve Bölge Planlama", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db
    )
    prof_bilg = build_profile_from_specs(
        level="lisans", program="Bilgisayar Mühendisliği", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db
    )
    prof_iktisat = build_profile_from_specs(
        level="lisans", program="İktisat", kpss_list=["2026:P14:82"], allow_general=True, db_path=qual_db
    )

    assert engine.match(prof_sbp, muh_pos).status == MatchingStatus.ESLESIYOR
    res_bilg = engine.match(prof_bilg, muh_pos)
    assert res_bilg.status == MatchingStatus.BELIRSIZ
    assert "geniş disiplin/fakülte ifadesi" in format_explain_reason(res_bilg)
    assert engine.match(prof_iktisat, iibf_pos).status == MatchingStatus.ESLESIYOR


def test_7_tuba_document_filter_and_postgraduate_levels(qual_db: str):
    """TÜBA ignores preview document checklist, captures 'doktora/tezli yüksek lisans' -> yuksek_lisans + doktora."""
    engine = MatchingEngine()
    _, positions = _adapt_fixture(qual_db, "tuba", "TÜBA", "TÜBA Uzmanı")
    assert len(positions) == 3

    for pos in positions:
        assert pos.education_level == "yuksek_lisans"
        assert _parse_gc(pos).get("accepted_education_levels") == ["yuksek_lisans", "doktora"]
        assert isinstance(pos.education_condition_tree, dict)
        assert pos.education_condition_tree.get("is_external_reference") is True
        tree_str = json.dumps(pos.education_condition_tree, ensure_ascii=False).lower()
        assert "mezuniyet belgesi" not in tree_str

    prof_lisans = build_profile_from_specs(
        level="lisans", program="İktisat", kpss_list=["2026:P3:82"], allow_general=True, db_path=qual_db
    )
    res_lisans = engine.match(prof_lisans, positions[0])
    assert res_lisans.status == MatchingStatus.UYUMSUZ
    assert "education_level" in res_lisans.conflicted_fields
