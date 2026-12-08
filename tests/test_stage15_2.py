"""Stage 15.2 regression tests:
- Circular import safety when importing kamudan.scrapers.text_parser first.
- Prevent false-positive 3001/4001 on specific program lists followed by 'herhangi birinden' (GİB Şoför, GİB Güvenlik).
- General high school (2001) recognition with leading '- ' or '(lise)' (GİB Hizmetli, DKMP 5 positions).
- DKMP 26 positions: YÖK equivalency cleanup, KPSS min score ('asgari 70/50 (yetmiş/elli) ve üzerinde'),
  'ile' dual-field split (Teknisyen Tesisat -> 2111/2112), and HTML entity unescaping in clean_bbcode.
- GİB Avukat ('hukuk fakültesini bitirmiş olmak' -> 4419), age limit (35), and avukatlık ruhsatnamesi certificate.
- GİB Tekniker hyphenated program preservation ('İklimlendirme-Soğutma' -> 3235, 'Ön-Yüz Yazılım Geliştirme' -> 3249)
  and honest UNRESOLVED without code fabrication on non-CSV variants (Tekniker Elektrik).
- YÖKAK A1-A4: concrete program lines preferred over generic 'Tablo I' line, age limit 'otuz beş (35)',
  A1-A3 resolved (4421, 4503, 4507), A4 ('İletişim Fakültesi') honestly UNRESOLVED.
- Mersin & Selçuk Sözleşmeli Bilişim: external regulation reference -> cautious BELİRSİZ for lisans candidates
  (never UYUMSUZ), UYUMSUZ for önlisans; Selçuk (c) clause + 2x ceiling detection.
- live_fetcher empty [] response from GetAltIlanInfoByIlanIdPublic raises clear NonFatalJobError.
"""

from __future__ import annotations

import json
from pathlib import Path
import subprocess
import sys
from typing import Any
from unittest.mock import MagicMock

import pytest

from kamudan.cli import format_explain_reason
from kamudan.database import init_db
from kamudan.matching import MatchingEngine
from kamudan.models import MatchingStatus
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.repositories.user_repository import build_profile_from_specs
from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter
from kamudan.scrapers.live_fetcher import (
    GET_ALT_ILAN_INFO_URL,
    LiveFetcher,
    NonFatalJobError,
)
from kamudan.scrapers.text_parser import clean_bbcode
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


@pytest.fixture
def qual_db(tmp_path: Path) -> str:
    """Isolated temporary DB populated with official qualification codes."""
    db_file = tmp_path / "stage15_2.sqlite3"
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


def test_1_circular_import_free_text_parser():
    """Importing text_parser first in a clean Python process must not raise ImportError."""
    proc = subprocess.run(
        [sys.executable, "-c", "from kamudan.scrapers.text_parser import clean_bbcode; print('OK')"],
        capture_output=True,
        text=True,
        check=False,
    )
    assert proc.returncode == 0, f"stderr: {proc.stderr}"
    assert proc.stdout.strip() == "OK"


def test_2_gib_sofor_and_guvenlik_no_3001_false_positive(qual_db: str):
    """GİB Şoför (3188) and GİB Güvenlik (3389) must NOT get general 3001."""
    engine = MatchingEngine()
    _, sofor_positions = _adapt_fixture(qual_db, "gib_sofor", "GELİR İDARESİ BAŞKANLIĞI", "Şoför")
    _, guvenlik_positions = _adapt_fixture(qual_db, "gib_guvenlik", "GELİR İDARESİ BAŞKANLIĞI", "Güvenlik")

    assert len(sofor_positions) == 1
    assert len(guvenlik_positions) == 1

    sofor = sofor_positions[0]
    guvenlik = guvenlik_positions[0]

    assert _extract_codes(sofor.education_condition_tree) == ["3188"]
    assert "3001" not in _extract_codes(sofor.education_condition_tree)
    assert not _has_unresolved(sofor.education_condition_tree)

    assert _extract_codes(guvenlik.education_condition_tree) == ["3389"]
    assert "3001" not in _extract_codes(guvenlik.education_condition_tree)
    assert not _has_unresolved(guvenlik.education_condition_tree)

    # Negative check: Bilgisayar Programcılığı (3001, 3249) must be strictly UYUMSUZ
    prof_bilg = build_profile_from_specs(
        level="onlisans",
        program="Bilgisayar Programcılığı",
        kpss_list=["2026:P93:78"],
        allow_general=True,
        db_path=qual_db,
    )
    res_sofor_neg = engine.match(prof_bilg, sofor)
    res_guv_neg = engine.match(prof_bilg, guvenlik)
    assert res_sofor_neg.status == MatchingStatus.UYUMSUZ
    assert "education" in res_sofor_neg.conflicted_fields
    assert res_guv_neg.status == MatchingStatus.UYUMSUZ
    assert "education" in res_guv_neg.conflicted_fields

    # Positive check: matching programs must get EŞLEŞİYOR
    prof_sofor = build_profile_from_specs(
        level="onlisans",
        program="Otobüs Kaptanlığı",
        kpss_list=["2026:P93:78"],
        allow_general=True,
        db_path=qual_db,
    )
    prof_guv = build_profile_from_specs(
        level="onlisans",
        program="Özel Güvenlik ve Koruma",
        kpss_list=["2026:P93:78"],
        allow_general=True,
        db_path=qual_db,
    )
    assert engine.match(prof_sofor, sofor).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_guv, guvenlik).status == MatchingStatus.ESLESIYOR


def test_3_general_lise_2001_gib_hizmetli_and_dkmp(qual_db: str):
    """GİB Hizmetli and 5 DKMP general lise positions must resolve to 2001 and match Düz Lise."""
    engine = MatchingEngine()
    _, hizmetli_positions = _adapt_fixture(qual_db, "gib_hizmetli", "GELİR İDARESİ BAŞKANLIĞI", "Hizmetli")
    _, dkmp_positions = _adapt_fixture(qual_db, "dkmp", "TARIM VE ORMAN BAKANLIĞI", "DKMP")

    assert len(hizmetli_positions) == 1
    assert hizmetli_positions[0].education_level == "ortaogretim"
    assert _extract_codes(hizmetli_positions[0].education_condition_tree) == ["2001"]

    dkmp_2001 = [
        p for p in dkmp_positions
        if p.education_level == "ortaogretim" and _extract_codes(p.education_condition_tree) == ["2001"]
    ]
    assert len(dkmp_2001) == 5

    prof_lise = build_profile_from_specs(
        level="ortaogretim",
        program=None,
        kpss_list=["2026:P94:78"],
        allow_general=True,
        db_path=qual_db,
    )
    assert engine.match(prof_lise, hizmetli_positions[0]).status == MatchingStatus.ESLESIYOR
    for pos in dkmp_2001:
        assert engine.match(prof_lise, pos).status == MatchingStatus.ESLESIYOR


def test_4_dkmp_26_positions_kpss_min_score_yok_cleanup_ile_split_and_html_unescape(qual_db: str):
    """DKMP: 26/26 resolved (0 UNRESOLVED), 26/26 kpss_min_score, ile split (2111/2112), HTML unescape."""
    engine = MatchingEngine()
    _, dkmp_positions = _adapt_fixture(qual_db, "dkmp", "TARIM VE ORMAN BAKANLIĞI", "DKMP")

    assert len(dkmp_positions) == 26
    assert all(not _has_unresolved(p.education_condition_tree) for p in dkmp_positions)
    assert all(p.kpss_min_score in (50.0, 70.0) for p in dkmp_positions)

    # HTML entities unescaped cleanly
    assert clean_bbcode("&#91;meslek kodu ayrımı yapılmaksızın&#93;") == "[meslek kodu ayrımı yapılmaksızın]"
    for pos in dkmp_positions:
        raw_gc = json.dumps(pos.general_conditions or {}, ensure_ascii=False)
        assert "&#91;" not in raw_gc
        assert "&#93;" not in raw_gc

    # Teknisyen Tesisat dual-field 'ile' split -> 2111, 2112
    tesisat_list = [p for p in dkmp_positions if "TESİSAT" in (p.advertisement_title or "").upper()]
    assert len(tesisat_list) == 1
    assert sorted(_extract_codes(tesisat_list[0].education_condition_tree)) == ["2111", "2112"]

    # Low KPSS score must be UYUMSUZ on kpss_score (NOT bypassed as None!)
    bilg_muh_list = [p for p in dkmp_positions if "MÜHENDİS (BİLGİSAYAR)" in (p.advertisement_title or "").upper()]
    assert len(bilg_muh_list) == 1
    bilg_muh = bilg_muh_list[0]
    assert bilg_muh.kpss_min_score == 70.0

    prof_high = build_profile_from_specs(
        level="lisans",
        program="Bilgisayar Mühendisliği",
        kpss_list=["2026:P3:80"],
        allow_general=True,
        db_path=qual_db,
    )
    prof_low = build_profile_from_specs(
        level="lisans",
        program="Bilgisayar Mühendisliği",
        kpss_list=["2026:P3:60"],
        allow_general=True,
        db_path=qual_db,
    )
    assert engine.match(prof_high, bilg_muh).status == MatchingStatus.ESLESIYOR
    res_low = engine.match(prof_low, bilg_muh)
    assert res_low.status == MatchingStatus.UYUMSUZ
    assert "kpss_score" in res_low.conflicted_fields


def test_5_gib_avukat_hukuk_4419_age_and_certificate(qual_db: str):
    """GİB Avukat resolves 'hukuk fakültesini bitirmiş olmak' -> 4419, age 35, and ruhsatname certificate."""
    engine = MatchingEngine()
    _, avukat_positions = _adapt_fixture(qual_db, "gib_avukat", "GELİR İDARESİ BAŞKANLIĞI", "Sözleşmeli Avukat")

    assert len(avukat_positions) == 1
    avukat = avukat_positions[0]
    assert avukat.education_level == "lisans"
    assert _extract_codes(avukat.education_condition_tree) == ["4419"]
    assert avukat.kpss_type == "P3"
    assert avukat.kpss_min_score == 70.0

    uncontrolled = avukat.uncontrolled_conditions or []
    assert any("Yaş Şartı (en fazla 35 yaş)" in u for u in uncontrolled)
    assert any("Belge/Sertifika" in u and "ruhsatname" in u.lower() for u in uncontrolled)

    prof_hukuk = build_profile_from_specs(
        level="lisans",
        program="Hukuk",
        kpss_list=["2026:P3:82"],
        allow_general=True,
        db_path=qual_db,
    )
    assert engine.match(prof_hukuk, avukat).status == MatchingStatus.ESLESIYOR


def test_6_gib_tekniker_hyphenated_program_and_honest_unresolved(qual_db: str):
    """GİB Tekniker preserves hyphenated names (3235, 3249) and leaves non-CSV variants honestly UNRESOLVED."""
    _, tekniker_positions = _adapt_fixture(qual_db, "gib_tekniker", "GELİR İDARESİ BAŞKANLIĞI", "Tekniker")
    assert len(tekniker_positions) == 5

    by_adv = {(p.advertisement_title or "").upper(): p for p in tekniker_positions}

    iklim = next(p for k, p in by_adv.items() if "İKLİMLENDİRME" in k)
    assert _extract_codes(iklim.education_condition_tree) == ["3235"]
    assert not _has_unresolved(iklim.education_condition_tree)

    bilg = next(p for k, p in by_adv.items() if "BİLGİSAYAR" in k)
    assert sorted(_extract_codes(bilg.education_condition_tree)) == ["3245", "3248", "3249", "3253"]
    assert not _has_unresolved(bilg.education_condition_tree)

    # Elektrik has 'Elektrik-Elektronik Teknolojisi' & 'Endüstriyel Otomasyon Teknolojileri' not verbatim in CSV
    elektrik = next(p for k, p in by_adv.items() if "ELEKTRİK" in k)
    assert sorted(_extract_codes(elektrik.education_condition_tree)) == ["3290", "3293"]
    assert _has_unresolved(elektrik.education_condition_tree)


def test_7_yokak_table_i_skipped_concrete_programs_and_age_limit(qual_db: str):
    """YÖKAK A1-A3 skip 'Tablo I' line -> 4421/4503/4507; A4 stays UNRESOLVED; all 4 capture age 35."""
    engine = MatchingEngine()
    _, yokak_positions = _adapt_fixture(qual_db, "yokak", "YÜKSEKÖĞRETİM KALİTE KURULU", "Uzman Yardımcısı")
    assert len(yokak_positions) == 4

    a1, a2, a3, a4 = yokak_positions
    assert _extract_codes(a1.education_condition_tree) == ["4421"]
    assert _extract_codes(a2.education_condition_tree) == ["4503"]
    assert _extract_codes(a3.education_condition_tree) == ["4507"]
    assert _has_unresolved(a4.education_condition_tree)

    for pos in yokak_positions:
        assert pos.kpss_min_score == 75.0
        uncontrolled = pos.uncontrolled_conditions or []
        assert any("Yaş Şartı (en fazla 35 yaş)" in u for u in uncontrolled)

    prof_iktisat = build_profile_from_specs(
        level="lisans",
        program="İktisat",
        kpss_list=["2026:P14:78"],
        allow_general=True,
        db_path=qual_db,
    )
    assert engine.match(prof_iktisat, a1).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_iktisat, a2).status == MatchingStatus.UYUMSUZ


def test_8_external_reference_mersin_and_selcuk_bilisim(qual_db: str):
    """Mersin & Selçuk external-reference Bilişim postings return BELİRSİZ for lisans, UYUMSUZ for önlisans."""
    engine = MatchingEngine()
    _, mersin_positions = _adapt_fixture(qual_db, "mersin_bilisim", "MERSİN ÜNİVERSİTESİ", "Bilişim")
    _, selcuk_positions = _adapt_fixture(qual_db, "selcuk_bilisim", "SELÇUK ÜNİVERSİTESİ", "Bilişim")

    assert len(mersin_positions) == 1
    assert len(selcuk_positions) == 2

    m_pos = mersin_positions[0]
    m_gc = json.loads(m_pos.general_conditions) if isinstance(m_pos.general_conditions, str) else (m_pos.general_conditions or {})
    assert m_pos.education_level == "lisans"
    assert isinstance(m_pos.education_condition_tree, dict)
    assert m_pos.education_condition_tree.get("is_external_reference") is True
    assert m_gc.get("kpss_is_ranking_only") is True

    for s_pos in selcuk_positions:
        assert s_pos.education_level == "lisans"
        assert isinstance(s_pos.education_condition_tree, dict)
        assert s_pos.education_condition_tree.get("is_external_reference") is True
        gc = json.loads(s_pos.general_conditions) if isinstance(s_pos.general_conditions, str) else (s_pos.general_conditions or {})
        assert gc.get("kpss_is_ranking_only") is True
        assert gc.get("has_c_clause") is True
        assert gc.get("has_c_clause_2x_limit") is True

    prof_lisans = build_profile_from_specs(
        level="lisans",
        program="Bilgisayar Mühendisliği",
        kpss_list=["2026:P3:80"],
        allow_general=True,
        db_path=qual_db,
    )
    prof_onlisans = build_profile_from_specs(
        level="onlisans",
        program="Bilgisayar Programcılığı",
        kpss_list=["2026:P93:78"],
        allow_general=True,
        db_path=qual_db,
    )

    for pos in [m_pos, *selcuk_positions]:
        res_lisans = engine.match(prof_lisans, pos)
        assert res_lisans.status == MatchingStatus.BELIRSIZ
        reason = format_explain_reason(res_lisans)
        assert "dış yönetmelik veya ek tablo atfı" in reason

        res_onlisans = engine.match(prof_onlisans, pos)
        assert res_onlisans.status == MatchingStatus.UYUMSUZ
        assert "education_level" in res_onlisans.conflicted_fields


def test_9_live_fetcher_empty_altilanlar_clear_error():
    """Empty JSON array [] from GetAltIlanInfoByIlanIdPublic raises NonFatalJobError with clear message."""
    mock_resp = MagicMock()
    mock_resp.status_code = 200
    mock_resp.content = b"[]"
    mock_resp.json.return_value = []
    mock_http_client = MagicMock()
    mock_http_client.post.return_value = mock_resp

    fetcher = LiveFetcher(client=mock_http_client, delay_seconds=0.0)

    with pytest.raises(NonFatalJobError) as exc_info:
        fetcher.fetch_subpositions("dummy-guid-1234")

    assert "Alt ilan kaydı bulunamadı (API boş liste döndürdü)" in str(exc_info.value)
    assert GET_ALT_ILAN_INFO_URL in str(exc_info.value)
