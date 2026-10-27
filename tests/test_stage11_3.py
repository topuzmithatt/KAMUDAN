"""Tests for Stage 11.3: Verification of new fixtures, level evaluation, and uncontrolled categories."""

import json
from pathlib import Path

import pytest

from kamudan.handlers.ilanlar_handler import (
    format_card_uncontrolled_summary,
    format_position_detail,
)
from kamudan.matching import MatchingEngine, MatchingStatus
from kamudan.models import Job, JobPosition
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.repositories.user_repository import build_profile_from_specs
from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter


@pytest.fixture
def test_db_path(tmp_path: Path) -> str:
    from kamudan.database import init_db
    p = str(tmp_path / "test_stage11_3.sqlite3")
    init_db(p)
    return p


@pytest.fixture
def all_10_real_positions(test_db_path: str) -> list[tuple[str, JobPosition, Job]]:
    fixtures = [
        ("Düzce", "tests/fixtures/gercek/altilanlar_duzce.json", "tests/fixtures/gercek/onizleme_duzce.json", "9a12db48-03c8-46f2-8276-adfec8e26efa"),
        ("İTÜ", "tests/fixtures/gercek/altilanlar_itu.json", "tests/fixtures/gercek/onizleme_itu.json", "cb266bf7-8022-4349-b285-053be1f91922"),
        ("MARKA", "tests/fixtures/gercek/altilanlar_marka.json", "tests/fixtures/gercek/onizleme_marka.json", "ac9395a0-1096-4384-abba-76719301f64a"),
        ("TSF", "tests/fixtures/gercek/altilanlar_tsf.json", "tests/fixtures/gercek/onizleme_tsf.json", "d72bc5ed-a952-4452-9fea-b05616038765"),
        ("TAK Bilişim", "tests/fixtures/gercek/altilanlar_tak_bilisim.json", "tests/fixtures/gercek/onizleme_tak_bilisim.json", "727b6946-c0fe-493f-a9e1-a0d668eabca2"),
        ("Batı Akdeniz", "tests/fixtures/gercek/altilanlar_bati_akdeniz.json", "tests/fixtures/gercek/onizleme_bati_akdeniz.json", "eff11df8-6568-4b54-9deb-2865aa9ac767"),
        ("KGK", "tests/fixtures/gercek/altilanlar_kgk.json", "tests/fixtures/gercek/onizleme_kgk.json", "1610b4a4-0f83-48cb-bd45-9aba5f32b893"),
        ("TAK Uzman Yrd", "tests/fixtures/gercek/altilanlar_tak_uzman_yrd.json", "tests/fixtures/gercek/onizleme_tak_uzman_yrd.json", "56b19c9c-b32c-45ae-8fdc-101d776c8df3"),
        ("BDDK", "tests/fixtures/gercek/altilanlar_bddk.json", "tests/fixtures/gercek/onizleme_bddk.json", "a14f0db5-110e-4656-a977-7b6b17b55fbb"),
        ("Galatasaray", "tests/fixtures/gercek/altilanlar_galatasaray.json", "tests/fixtures/gercek/onizleme_galatasaray.json", "7726dd9c-56dd-49e0-a0b2-a098e6c57b8a"),
    ]
    q_repo = QualificationRepository(test_db_path)
    adapter = KariyerKapisiAdapter(qualification_repo=q_repo)
    all_pos: list[tuple[str, JobPosition, Job]] = []
    for name, alt_path, oniz_path, guid in fixtures:
        alt = json.loads(Path(alt_path).read_text(encoding="utf-8"))
        oniz = json.loads(Path(oniz_path).read_text(encoding="utf-8"))
        job, positions = adapter.adapt_real_job(
            list_item={"kurumAdi": name, "basvuruLinki": None},
            positions_data=alt,
            preview_data=oniz,
            fallback_job_id=guid,
        )
        for p in positions:
            all_pos.append((name, p, job))
    return all_pos


def test_real_user_profile_on_all_10_announcements(
    test_db_path: str,
    all_10_real_positions: list[tuple[str, JobPosition, Job]],
):
    """
    Test real user profile (Ön lisans Bilgisayar Programcılığı, 2024 P93, genel EVET) on all 47 positions.
    Results:
      - Total positions = 47
      - EŞLEŞİYOR = 4 (İTÜ KGG-1, KGG-2; Düzce KGG, Düzce KGG-Hastane)
      - BELİRSİZ = 0 (All 11 previously unverified positions resolved via level hierarchy)
      - UYUMSUZ = 43
    """
    assert len(all_10_real_positions) == 47

    profile = build_profile_from_specs(
        level="onlisans",
        program="Bilgisayar Programcılığı",
        kpss_list=["2024:P93:85.0"],
        allow_general=True,
        db_path=test_db_path,
    )
    engine = MatchingEngine()

    matched = []
    uncertain = []
    incompatible = []

    for name, pos, _ in all_10_real_positions:
        res = engine.match(profile, pos)
        if res.status == MatchingStatus.ESLESIYOR:
            matched.append((name, pos, res))
        elif res.status in (MatchingStatus.BELIRSIZ, MatchingStatus.INCELEME_GEREKLI):
            uncertain.append((name, pos, res))
        else:
            incompatible.append((name, pos, res))

    assert len(matched) == 4
    assert len(uncertain) == 0
    assert len(incompatible) == 43

    # Check 11 previously BELİRSİZ positions are now cleanly UYUMSUZ with level mismatch note
    previously_belirsiz_names = {"TSF", "TAK Bilişim", "BDDK", "Galatasaray"}
    for name, pos, res in incompatible:
        if name in previously_belirsiz_names and pos.education_level == "lisans":
            assert "education_level" in res.conflicted_fields
            assert any("İlan lisans düzeyi istiyor, profiliniz ön lisans" in n for n in res.evidence_notes)


def test_lisans_bilgisayar_muhendisligi_contracted_it_status(
    test_db_path: str,
    all_10_real_positions: list[tuple[str, JobPosition, Job]],
):
    """
    Lisans Bilgisayar Mühendisliği profile on contracted IT positions (TAK Bilişim 2, Galatasaray 1, BDDK 6):
    In Stage 11.5, KPSS in these weighted formula announcements is ranking-only (KPSS is defaulted to 70 if missing/not submitted).
    Therefore, for 2026 P3, 2025 P3, 2024 P3, and without KPSS: all 9 positions yield EŞLEŞİYOR.
    """
    engine = MatchingEngine()

    for kpss_spec in (["2026:P3:85.0"], ["2025:P3:85.0"], ["2024:P3:85.0"], []):
        prof = build_profile_from_specs(
            level="lisans",
            program="Bilgisayar Mühendisliği",
            kpss_list=kpss_spec,
            allow_general=True,
            db_path=test_db_path,
        )
        for name, pos, _ in all_10_real_positions:
            if name in ("TAK Bilişim", "Galatasaray", "BDDK"):
                res = engine.match(prof, pos)
                assert res.status == MatchingStatus.ESLESIYOR
                assert "education" in res.matched_fields
                assert "kpss" in res.matched_fields
                assert "kpss" not in res.conflicted_fields
                assert "kpss" not in res.unverified_fields
                assert not any("puan formülü kontrol edilemedi" in n for n in res.evidence_notes)


def test_kpss_year_and_type_alternatives_tsf_and_kgk(
    test_db_path: str,
    all_10_real_positions: list[tuple[str, JobPosition, Job]],
):
    """
    Test multiple KPSS year and type alternatives for TSF Fon Avukatı and KGK:
    - TSF Fon Avukatı (2026 P3 >= 70): 2026 P3 85 matches; 2024 P3 is incompatible.
    - KGK (2025 veya 2026, P1..P48 >= 75): 2025 P1 85 matches; 2026 P1 85 matches; 2024 P1 is incompatible.
    """
    engine = MatchingEngine()

    tsf_avukat_pos = next(pos for name, pos, _ in all_10_real_positions if name == "TSF" and "AVUKAT" in pos.title)
    kgk_pos = next(pos for name, pos, _ in all_10_real_positions if name == "KGK")

    # TSF Fon Avukatı with Law degree:
    prof_hukuk_2026 = build_profile_from_specs("lisans", "Hukuk", ["2026:P3:85.0"], True, test_db_path)
    res_tsf_2026 = engine.match(prof_hukuk_2026, tsf_avukat_pos)
    assert "kpss" in res_tsf_2026.matched_fields
    assert res_tsf_2026.status == MatchingStatus.BELIRSIZ  # Education condition is in 17 unresolved positions

    prof_hukuk_2024 = build_profile_from_specs("lisans", "Hukuk", ["2024:P3:85.0"], True, test_db_path)
    res_tsf_2024 = engine.match(prof_hukuk_2024, tsf_avukat_pos)
    assert res_tsf_2024.status == MatchingStatus.UYUMSUZ
    assert "kpss" in res_tsf_2024.conflicted_fields

    # KGK with Law degree (P1):
    prof_kgk_2025 = build_profile_from_specs("lisans", "Hukuk", ["2025:P1:80.0"], True, test_db_path)
    res_kgk_2025 = engine.match(prof_kgk_2025, kgk_pos)
    assert "kpss" in res_kgk_2025.matched_fields

    prof_kgk_2026 = build_profile_from_specs("lisans", "Hukuk", ["2026:P1:80.0"], True, test_db_path)
    res_kgk_2026 = engine.match(prof_kgk_2026, kgk_pos)
    assert "kpss" in res_kgk_2026.matched_fields

    prof_kgk_2024 = build_profile_from_specs("lisans", "Hukuk", ["2024:P1:80.0"], True, test_db_path)
    res_kgk_2024 = engine.match(prof_kgk_2024, kgk_pos)
    assert "kpss" in res_kgk_2024.conflicted_fields


def test_3_old_announcements_remain_consistent(
    test_db_path: str,
    all_10_real_positions: list[tuple[str, JobPosition, Job]],
):
    """
    Baseline regression test on 3 old announcements (Düzce, İTÜ, MARKA = 25 positions):
    P-C: EŞLEŞİYOR 1, BELİRSİZ 0, UYUMSUZ 24
    P-B: EŞLEŞİYOR 5, BELİRSİZ 0, UYUMSUZ 20
    P-D: EŞLEŞİYOR 1, BELİRSİZ 0, UYUMSUZ 24
    P-E: EŞLEŞİYOR 3, BELİRSİZ 0, UYUMSUZ 22
    """
    old_positions = [pos for name, pos, _ in all_10_real_positions if name in ("Düzce", "İTÜ", "MARKA")]
    assert len(old_positions) == 25

    engine = MatchingEngine()
    test_specs = [
        ("P-C", "onlisans", "Anestezi", ["2024:P93:85.63"], False, 1, 0, 24),
        ("P-B", "onlisans", "Anestezi", ["2024:P93:85.63"], True, 5, 0, 20),
        ("P-D", "lisans", "Hemşirelik", ["2026:P3:86.35"], True, 1, 0, 24),
        ("P-E", "ortaogretim", "Düz Lise", ["2026:P3:86.35", "2024:P94:85.63"], True, 3, 0, 22),
    ]

    for name, lvl, prg, kpss, gen, exp_m, exp_u, exp_inc in test_specs:
        prof = build_profile_from_specs(level=lvl, program=prg, kpss_list=kpss, allow_general=gen, db_path=test_db_path)
        m, u, inc = 0, 0, 0
        for pos in old_positions:
            res = engine.match(prof, pos)
            if res.status == MatchingStatus.ESLESIYOR:
                m += 1
            elif res.status in (MatchingStatus.BELIRSIZ, MatchingStatus.INCELEME_GEREKLI):
                u += 1
            else:
                inc += 1
        assert (m, u, inc) == (exp_m, exp_u, exp_inc), f"Regression on profile {name}!"


def test_new_uncontrolled_categories_display(
    all_10_real_positions: list[tuple[str, JobPosition, Job]],
):
    """
    Verify Deneyim, Yabancı Dil, and ALES appear in summary cards and detail messages.
    """
    # 1. BDDK position has Deneyim and Yabancı Dil
    bddk_entry = next((item for item in all_10_real_positions if item[0] == "BDDK"), None)
    assert bddk_entry is not None
    _, bddk_pos, bddk_job = bddk_entry

    card_summary = format_card_uncontrolled_summary(bddk_pos)
    assert "Deneyim" in card_summary
    assert "Yabancı Dil" in card_summary
    assert "Sıralama Puanı" in card_summary
    assert "Başvurmadan önce kendiniz kontrol edin" in card_summary

    detail_text = format_position_detail(bddk_job, bddk_pos)
    assert "🔸 <b>Sıralama Puanı:</b>" in detail_text
    assert "Sıralama puanı: KPSS P3 %70 + YDS %30 (KPSS yoksa 70 sayılır)" in detail_text
    assert "🔸 <b>Deneyim:</b>" in detail_text
    assert "🔸 <b>Yabancı Dil:</b>" in detail_text

    # 2. ALES verification (via parser condition categorization & card/detail rendering)
    # Note: Across the 10 real fixtures, ALES does not appear in raw text; we verify the category integration
    import copy
    ales_pos = copy.deepcopy(bddk_pos)
    ales_pos.uncontrolled_conditions.append("ALES Puanı: En az 70 ALES-SAY puanına sahip olmak")

    card_summary_ales = format_card_uncontrolled_summary(ales_pos)
    assert "ALES" in card_summary_ales
    assert "Başvurmadan önce kendiniz kontrol edin" in card_summary_ales

    detail_text_ales = format_position_detail(bddk_job, ales_pos)
    assert "🔸 <b>ALES:</b>" in detail_text_ales


def test_stage11_5_sorun_a_profiles_and_unaffected_jobs(
    test_db_path: str,
    all_10_real_positions: list[tuple[str, JobPosition, Job]],
):
    """
    Stage 11.5 Sorun A:
    - Verifies that Lisans Bilgisayar Mühendisliği matches all 9 contracted IT positions
      (BDDK 6, TAK Bilişim 2, Galatasaray 1) across 2024, 2025, 2026, and no-KPSS profiles.
    - Verifies that explicit minimum score / A-grubu announcements (TSF Fon Denetçi/Uzman Yrd and KGK)
      retain their strict rules.
    """
    engine = MatchingEngine()

    for kpss_spec in (["2026:P3:85.0"], ["2025:P3:85.0"], ["2024:P3:85.0"], []):
        prof = build_profile_from_specs(
            level="lisans",
            program="Bilgisayar Mühendisliği",
            kpss_list=kpss_spec,
            allow_general=True,
            db_path=test_db_path,
        )
        for name, pos, _ in all_10_real_positions:
            if name in ("TAK Bilişim", "Galatasaray", "BDDK"):
                res = engine.match(prof, pos)
                assert res.status == MatchingStatus.ESLESIYOR
                assert "kpss" in res.matched_fields
                assert "education" in res.matched_fields
                assert "kpss" not in res.conflicted_fields
                assert "kpss" not in res.unverified_fields
            elif name == "TSF" and pos.title in ("FON DENETÇİ YRD", "FON UZMAN YARDIMCISI"):
                res = engine.match(prof, pos)
                if not kpss_spec:
                    assert res.status == MatchingStatus.BELIRSIZ
                    assert "kpss" in res.unverified_fields
                else:
                    assert res.status == MatchingStatus.UYUMSUZ
                    assert "kpss" in res.conflicted_fields
            elif name == "KGK":
                res = engine.match(prof, pos)
                assert res.status == MatchingStatus.UYUMSUZ
                assert "education" in res.conflicted_fields


def test_stage11_5_sorun_b_c_clause_evaluation(
    test_db_path: str,
    all_10_real_positions: list[tuple[str, JobPosition, Job]],
):
    """
    Stage 11.5 Sorun B:
    - Lisans Makine Mühendisliği:
      - BDDK (6) and Galatasaray (1) are BELİRSİZ due to clause (c) (reason: 'İlanın (c) bendi kapsamında olabilir; ilan metnini okuyun').
      - TAK Bilişim (2) is UYUMSUZ (no clause (c), program not in (b) list).
      - Düzce Mühendis (1) is EŞLEŞİYOR.
    - Ön lisans Bilgisayar Programcılığı:
      - BDDK, Galatasaray, TAK Bilişim remain UYUMSUZ due to education level mismatch.
    """
    from kamudan.cli import format_explain_reason

    engine = MatchingEngine()

    p_makine = build_profile_from_specs(
        level="lisans",
        program="Makine Mühendisliği",
        kpss_list=["2026:P3:85.0"],
        allow_general=True,
        db_path=test_db_path,
    )

    bddk_count = 0
    gs_count = 0
    tak_count = 0

    for name, pos, _ in all_10_real_positions:
        res = engine.match(p_makine, pos)
        reason = format_explain_reason(res)
        if name == "BDDK":
            bddk_count += 1
            if "3 Kat" in (pos.advertisement_title or ""):
                assert res.status == MatchingStatus.UYUMSUZ
                assert "Bu pozisyon yalnızca (b) bendindeki bölüm mezunlarına açık (3 kat tavan)" in reason
            else:
                assert res.status == MatchingStatus.BELIRSIZ
                assert any("İlanın (c) bendi kapsamında olabilir" in n for n in res.evidence_notes)
                assert "İlanın (c) bendi kapsamında olabilir (2 kat tavan); ilan metnini okuyun" in reason
        elif name == "Galatasaray":
            gs_count += 1
            assert res.status == MatchingStatus.BELIRSIZ
            assert any("İlanın (c) bendi kapsamında olabilir" in n for n in res.evidence_notes)
            assert "İlanın (c) bendi kapsamında olabilir; ilan metnini okuyun" in reason
        elif name == "TAK Bilişim":
            tak_count += 1
            assert res.status == MatchingStatus.UYUMSUZ
            assert "education" in res.conflicted_fields
            assert "Bölümünüz ilandaki program listesinde yok" in reason
        elif name == "Düzce" and "MÜHENDİS" in pos.title:
            assert res.status == MatchingStatus.ESLESIYOR

    assert bddk_count == 6
    assert gs_count == 1
    assert tak_count == 2

    # Ön lisans user: must remain UYUMSUZ for all three IT announcements
    p_onlisans = build_profile_from_specs(
        level="onlisans",
        program="Bilgisayar Programcılığı",
        kpss_list=["2024:P93:85.63"],
        allow_general=True,
        db_path=test_db_path,
    )
    for name, pos, _ in all_10_real_positions:
        if name in ("BDDK", "Galatasaray", "TAK Bilişim"):
            res = engine.match(p_onlisans, pos)
            assert res.status == MatchingStatus.UYUMSUZ
            assert "education_level" in res.conflicted_fields


def test_stage12_1_bddk_wage_ceiling_distinction(
    test_db_path: str,
    all_10_real_positions: list[tuple[str, JobPosition, Job]],
):
    """
    Stage 12.1 BDDK 2 kat / 3 kat wage ceiling distinction:
    - Lisans Makine Mühendisliği -> Kıdemli Siber (3 kat) and Kıdemli Yazılım (3 kat) UYUMSUZ, 4 others BELİRSİZ.
    - Lisans Bilgisayar Mühendisliği -> All 6 EŞLEŞİYOR.
    - Ön lisans Bilgisayar Programcılığı -> All 6 UYUMSUZ.
    """
    engine = MatchingEngine()
    bddk_positions = [pos for name, pos, _ in all_10_real_positions if name == "BDDK"]
    assert len(bddk_positions) == 6

    p_makine = build_profile_from_specs(
        level="lisans",
        program="Makine Mühendisliği",
        kpss_list=["2026:P3:85.0"],
        allow_general=True,
        db_path=test_db_path,
    )
    p_bilgisayar = build_profile_from_specs(
        level="lisans",
        program="Bilgisayar Mühendisliği",
        kpss_list=["2026:P3:85.0"],
        allow_general=True,
        db_path=test_db_path,
    )
    p_onlisans = build_profile_from_specs(
        level="onlisans",
        program="Bilgisayar Programcılığı",
        kpss_list=["2024:P93:85.63"],
        allow_general=True,
        db_path=test_db_path,
    )

    makine_uyumsuz = []
    makine_belirsiz = []
    for pos in bddk_positions:
        res_m = engine.match(p_makine, pos)
        if res_m.status == MatchingStatus.UYUMSUZ:
            makine_uyumsuz.append(pos)
            assert any("yalnızca (b) bendindeki" in n for n in res_m.evidence_notes)
        elif res_m.status == MatchingStatus.BELIRSIZ:
            makine_belirsiz.append(pos)
            assert any("İlanın (c) bendi kapsamında olabilir (2 kat tavan)" in n for n in res_m.evidence_notes)

        res_b = engine.match(p_bilgisayar, pos)
        assert res_b.status == MatchingStatus.ESLESIYOR

        res_o = engine.match(p_onlisans, pos)
        assert res_o.status == MatchingStatus.UYUMSUZ
        assert "education_level" in res_o.conflicted_fields

    assert len(makine_uyumsuz) == 2
    assert len(makine_belirsiz) == 4
    uyumsuz_titles = [p.title.upper() for p in makine_uyumsuz]
    assert any("SİBER" in t or "SIBER" in t for t in uyumsuz_titles)
    assert any("YAZILIM" in t for t in uyumsuz_titles)


def test_stage12_2_card_matched_fields_ranking_formula(
    test_db_path: str,
    all_10_real_positions: list[tuple[str, JobPosition, Job]],
):
    """
    Stage 12.2: In ranking formula positions, card's 'Eşleşen Alanlar' line should show
    'Sıralama puanı (eleme ölçütü değil)' instead of 'KPSS Yıl / Tür / Puan'.
    Other announcements' cards should retain 'KPSS Yıl / Tür / Puan'.
    """
    from kamudan.handlers.ilanlar_handler import format_position_card

    engine = MatchingEngine()
    bddk_pos, bddk_job = next((pos, job) for name, pos, job in all_10_real_positions if name == "BDDK")
    itu_pos, itu_job = next((pos, job) for name, pos, job in all_10_real_positions if name == "İTÜ" and ("KGG" in (pos.advertisement_title or "") or "KGG" in (pos.title or "")))

    # 1. Matching candidate on BDDK (ranking formula position)
    prof_b = build_profile_from_specs(
        level="lisans",
        program="Bilgisayar Mühendisliği",
        kpss_list=["2026:P3:85.0"],
        allow_general=True,
        db_path=test_db_path,
    )
    res_b = engine.match(prof_b, bddk_pos)
    card_b = format_position_card(bddk_job, bddk_pos, res_b, index_on_page=1)

    assert "Sıralama puanı (eleme ölçütü değil)" in card_b
    assert "KPSS Yıl / Tür / Puan" not in card_b

    # 2. Matching candidate on İTÜ KGG-1 (standard minimum score position)
    prof_itu = build_profile_from_specs(
        level="onlisans",
        program="Bilgisayar Programcılığı",
        kpss_list=["2024:P93:85.0"],
        allow_general=True,
        db_path=test_db_path,
    )
    res_itu = engine.match(prof_itu, itu_pos)
    card_itu = format_position_card(itu_job, itu_pos, res_itu, index_on_page=1)

    assert "KPSS Yıl / Tür / Puan" in card_itu
    assert "Sıralama puanı (eleme ölçütü değil)" not in card_itu


