"""
Integration tests for matching engine on the 18 real Kariyer Kapısı fixture positions.
Tests the 6 mandatory test profiles:
  (a) ön lisans / Bilgisayar Programcılığı / 3249 / 2024 P93
  (b) lisans / Hemşirelik / 4605 / 2026 P3
  (c) lisans, KPSS kaydı yok
  (d) düz lise / 2001 / 2024 P94
  (e) ortaöğretim / İmam Hatip / 2049 / 2024 P94
  (f) yüksek lisans (kodsuz) / 2024 P3
"""

from __future__ import annotations

import json
from pathlib import Path
import pytest

from kamudan.matching import MatchingEngine
from kamudan.models import (
    MatchingStatus,
    Profile,
    UserCity,
    UserKPSS,
    UserProgram,
    UserQualificationCode,
)
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter
from kamudan.services.qualification_service import QualificationService

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "ornek_ilan_pozisyonlari.json"


@pytest.fixture
def positions(test_db: Path) -> list:
    q_repo = QualificationRepository(test_db)
    service = QualificationService(repo=q_repo)
    service.import_all()
    adapter = KariyerKapisiAdapter(qualification_repo=q_repo)
    with open(FIXTURE_PATH, "r", encoding="utf-8") as f:
        raw_positions = json.load(f)
    job, adapted_positions = adapter.adapt_job(raw_positions, fallback_job_id="KK-DUZCE-01")
    return adapted_positions


@pytest.fixture
def engine() -> MatchingEngine:
    return MatchingEngine()


def test_profile_a_onlisans_bilgisayar_18_positions(positions: list, engine: MatchingEngine):
    """
    Profile (a): ön lisans / Bilgisayar Programcılığı / 3249 / 2024 P93
    - Positions 8, 9 (Koruma ve Güvenlik, 3001, 2024 P93): EŞLEŞİYOR
    - Position 10 (Eczacı, lisans, no KPSS): BELİRSİZ (Düzey farkı)
    - Positions 1, 2, 11 (2026 P3): UYUMSUZ (KPSS mismatch)
    - Positions 3-7 (ortaöğretim with 'no_higher_education'): UYUMSUZ
    - Positions 12-18 (Sağlık Teknikerleri 3007, 3008, 3041, 3037, 3023, 3057, 3005): UYUMSUZ (Eğitim kodu uyuşmuyor)
    """
    prof = Profile(
        user_id=101,
        education_level="onlisans",
        allow_general=True,
        programs=[UserProgram(user_id=101, program_name="Bilgisayar Programcılığı")],
        qualification_codes=[
            UserQualificationCode(user_id=101, code="3249", source_type="program"),
            UserQualificationCode(user_id=101, code="3001", source_type="general_2001_3001_4001"),
        ],
        kpss_records=[UserKPSS(user_id=101, kpss_year=2024, kpss_type="P93", kpss_score=80.0)],
        cities=[UserCity(user_id=101, city_name="TÜMÜ", is_all=True)],
    )

    results = [engine.match(prof, pos) for pos in positions]
    statuses = [r.status for r in results]

    # Verify positions 8 and 9 match (Koruma ve Güvenlik Görevlisi 3001, 2024 P93)
    assert statuses[7] == MatchingStatus.ESLESIYOR  # Pos 8
    assert statuses[8] == MatchingStatus.ESLESIYOR  # Pos 9
    assert "education" in results[7].matched_fields
    assert "kpss" in results[7].matched_fields

    # Position 10 (Eczacı, lisans, KPSS required=False) -> User is önlisans, below lisans -> UYUMSUZ
    assert statuses[9] == MatchingStatus.UYUMSUZ
    assert "education_level" in results[9].conflicted_fields

    # Incompatible positions:
    assert statuses[0] == MatchingStatus.UYUMSUZ  # Pos 1 (Büro Personeli: KPSS 2026 P3)
    assert statuses[1] == MatchingStatus.UYUMSUZ  # Pos 2 (Mühendis: KPSS 2026 P3)
    assert statuses[2] == MatchingStatus.UYUMSUZ  # Pos 3 (Teknisyen: no_higher_education + KPSS)
    assert statuses[3] == MatchingStatus.UYUMSUZ  # Pos 4 (Teknisyen: no_higher_education + KPSS)
    assert statuses[4] == MatchingStatus.UYUMSUZ  # Pos 5 (Destek Personeli: no_higher_education)
    assert statuses[5] == MatchingStatus.UYUMSUZ  # Pos 6 (Destek Personeli: no_higher_education)
    assert statuses[6] == MatchingStatus.UYUMSUZ  # Pos 7 (Destek Personeli: no_higher_education)
    assert statuses[10] == MatchingStatus.UYUMSUZ  # Pos 11 (Hemşire: KPSS 2026 P3)
    assert statuses[11] == MatchingStatus.UYUMSUZ  # Pos 12 (Anestezi 3007)
    assert statuses[12] == MatchingStatus.UYUMSUZ  # Pos 13 (Eczane 3008)
    assert statuses[13] == MatchingStatus.UYUMSUZ  # Pos 14 (Elektronörofizyoloji 3041)
    assert statuses[14] == MatchingStatus.UYUMSUZ  # Pos 15 (Tıbbi Görüntüleme 3037)
    assert statuses[15] == MatchingStatus.UYUMSUZ  # Pos 16 (Tıbbi Laboratuvar 3023)
    assert statuses[16] == MatchingStatus.UYUMSUZ  # Pos 17 (Diyaliz 3057)
    assert statuses[17] == MatchingStatus.UYUMSUZ  # Pos 18 (İlk ve Acil Yardım 3005)


def test_profile_b_lisans_hemsirelik_18_positions(positions: list, engine: MatchingEngine):
    """
    Profile (b): lisans / Hemşirelik / 4605 / 2026 P3
    - Position 11 (Hemşire, 4605, 2026 P3): EŞLEŞİYOR
    - Position 1 (Büro Personeli, 2026 P3, UNRESOLVED programs): BELİRSİZ
    - Position 2 (Mühendis, Makine Mühendisliği 4639): UYUMSUZ (Eğitim şartı)
    - Position 10 (Eczacı, 4591): UYUMSUZ (Eczacılık şartı)
    - Positions 3-9, 12-18: UYUMSUZ (KPSS mismatch 2024 P94/P93 vs 2026 P3)
    """
    prof = Profile(
        user_id=102,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=102, program_name="Hemşirelik")],
        qualification_codes=[
            UserQualificationCode(user_id=102, code="4605", source_type="program"),
            UserQualificationCode(user_id=102, code="4001", source_type="general_2001_3001_4001"),
        ],
        kpss_records=[UserKPSS(user_id=102, kpss_year=2026, kpss_type="P3", kpss_score=75.0)],
        cities=[UserCity(user_id=102, city_name="TÜMÜ", is_all=True)],
    )

    results = [engine.match(prof, pos) for pos in positions]
    statuses = [r.status for r in results]

    # Verify Position 11 (Hemşire) is EŞLEŞİYOR
    assert statuses[10] == MatchingStatus.ESLESIYOR
    assert "education" in results[10].matched_fields
    assert "kpss" in results[10].matched_fields

    # Verify Position 1 is UYUMSUZ (Aşama 8.1: Hemşirelik is not in Büro Personeli program list)
    assert statuses[0] == MatchingStatus.UYUMSUZ
    assert "Bölümünüz ilandaki program listesinde yok" in results[0].explanation

    # Position 2 is UYUMSUZ (requires 4639 Makine Mühendisliği, user has 4605 Hemşirelik)
    assert statuses[1] == MatchingStatus.UYUMSUZ

    # Position 10 (Eczacı) is UYUMSUZ (requires 4591, user has 4605)
    assert statuses[9] == MatchingStatus.UYUMSUZ

    # Positions with different KPSS year/type are UYUMSUZ
    for idx in [2, 3, 4, 5, 6, 7, 8, 11, 12, 13, 14, 15, 16, 17]:
        assert statuses[idx] == MatchingStatus.UYUMSUZ


def test_profile_c_lisans_no_kpss_18_positions(positions: list, engine: MatchingEngine):
    """Profile (c): lisans, KPSS kaydı yok -> All positions requiring KPSS cannot match (BELİRSİZ or UYUMSUZ)."""
    prof = Profile(
        user_id=103,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=103, program_name="Hemşirelik")],
        qualification_codes=[
            UserQualificationCode(user_id=103, code="4605", source_type="program"),
            UserQualificationCode(user_id=103, code="4001", source_type="general_2001_3001_4001"),
        ],
        kpss_records=[],
        cities=[UserCity(user_id=103, city_name="TÜMÜ", is_all=True)],
    )

    results = [engine.match(prof, pos) for pos in positions]
    statuses = [r.status for r in results]

    # Position 11 (Hemşire): education matches, but KPSS missing -> BELİRSİZ
    assert statuses[10] == MatchingStatus.BELIRSIZ
    assert "kpss" in results[10].unverified_fields

    # Positions with 'no_higher_education' are UYUMSUZ
    for idx in [2, 3, 4, 5, 6]:
        assert statuses[idx] == MatchingStatus.UYUMSUZ
        assert "no_higher_education" in results[idx].conflicted_fields

    # Position 10 (Eczacı, no KPSS requirement): UYUMSUZ because education code 4591 doesn't match
    assert statuses[9] == MatchingStatus.UYUMSUZ


def test_profile_d_duz_lise_18_positions(positions: list, engine: MatchingEngine):
    """
    Profile (d): düz lise / 2001 / 2024 P94
    - Positions 5, 6 (Destek Personeli, 2001, 2024 P94): EŞLEŞİYOR
    - Position 7 (Destek Personeli, 2049 İmam Hatip): UYUMSUZ
    - Positions 3, 4 (Teknisyen, 2051 İnşaat / 2111 Tesisat): UYUMSUZ
    - Other levels: UYUMSUZ due to KPSS mismatch
    """
    prof = Profile(
        user_id=104,
        education_level="ortaogretim",
        high_school_type="duz",
        allow_general=True,
        programs=[],
        qualification_codes=[
            UserQualificationCode(user_id=104, code="2001", source_type="general_2001_3001_4001"),
        ],
        kpss_records=[UserKPSS(user_id=104, kpss_year=2024, kpss_type="P94", kpss_score=75.0)],
        cities=[UserCity(user_id=104, city_name="TÜMÜ", is_all=True)],
    )

    results = [engine.match(prof, pos) for pos in positions]
    statuses = [r.status for r in results]

    # Positions 5 and 6 match general secondary education 2001
    assert statuses[4] == MatchingStatus.ESLESIYOR
    assert statuses[5] == MatchingStatus.ESLESIYOR

    # Position 7 requires İmam Hatip 2049 -> UYUMSUZ
    assert statuses[6] == MatchingStatus.UYUMSUZ
    assert "education" in results[6].conflicted_fields

    # Positions 3 and 4 are Teknisyen (2051, 2111 vocational field required) -> UYUMSUZ
    assert statuses[2] == MatchingStatus.UYUMSUZ
    assert statuses[3] == MatchingStatus.UYUMSUZ


def test_profile_e_imam_hatip_18_positions(positions: list, engine: MatchingEngine):
    """
    Profile (e): ortaöğretim / İmam Hatip / 2049 / 2024 P94
    - Position 7 (Destek Personeli İmam Hatip, 2049): EŞLEŞİYOR
    - Positions 5, 6 (Destek Personeli, 2001 general): EŞLEŞİYOR (via 2001)
    - Positions 3, 4 (Teknisyen 2051, 2111): UYUMSUZ
    """
    prof = Profile(
        user_id=105,
        education_level="ortaogretim",
        high_school_type="meslek",
        allow_general=True,
        programs=[],
        qualification_codes=[
            UserQualificationCode(user_id=105, code="2049", source_type="imam_hatip_2049"),
            UserQualificationCode(user_id=105, code="2001", source_type="general_2001_3001_4001"),
        ],
        kpss_records=[UserKPSS(user_id=105, kpss_year=2024, kpss_type="P94", kpss_score=70.0)],
        cities=[UserCity(user_id=105, city_name="TÜMÜ", is_all=True)],
    )

    results = [engine.match(prof, pos) for pos in positions]
    statuses = [r.status for r in results]

    # Positions 5, 6, 7 all match!
    assert statuses[4] == MatchingStatus.ESLESIYOR  # Pos 5 (Destek Personeli 2001)
    assert statuses[5] == MatchingStatus.ESLESIYOR  # Pos 6 (Destek Personeli 2001)
    assert statuses[6] == MatchingStatus.ESLESIYOR  # Pos 7 (Destek Personeli 2049)

    # Positions 3, 4 require İnşaat / Tesisat -> UYUMSUZ
    assert statuses[2] == MatchingStatus.UYUMSUZ
    assert statuses[3] == MatchingStatus.UYUMSUZ


def test_profile_f_yuksek_lisans_kodsuz_18_positions(positions: list, engine: MatchingEngine):
    """
    Profile (f): yüksek lisans (kodsuz) / 2024 P3
    - Positions 3-7: UYUMSUZ (no_higher_education clause + KPSS mismatch)
    - Position 10 (Eczacı, no KPSS): BELİRSİZ (Düzey farkı)
    - Positions 1, 2, 8, 9, 11-18: UYUMSUZ (KPSS year or type mismatch)
    """
    prof = Profile(
        user_id=106,
        education_level="yuksek_lisans",
        allow_general=True,
        programs=[UserProgram(user_id=106, program_name="Bilgisayar Mühendisliği")],
        qualification_codes=[],
        kpss_records=[UserKPSS(user_id=106, kpss_year=2024, kpss_type="P3", kpss_score=85.0)],
        cities=[UserCity(user_id=106, city_name="TÜMÜ", is_all=True)],
    )

    results = [engine.match(prof, pos) for pos in positions]
    statuses = [r.status for r in results]

    # 'no_higher_education' positions are strictly UYUMSUZ
    for idx in [2, 3, 4, 5, 6]:
        assert statuses[idx] == MatchingStatus.UYUMSUZ
        assert "no_higher_education" in results[idx].conflicted_fields

    # Position 10 is BELİRSİZ (Level mismatch)
    assert statuses[9] == MatchingStatus.BELIRSIZ


def test_ek_4b_program_name_matching_position_1(positions: list, engine: MatchingEngine):
    """
    EK 4b Test:
    Position #1 (Büro Personeli): multi-program / UNRESOLVED.
    - User with confirmed program 'İşletme' + 2026 P3 -> EŞLEŞİYOR ('program adı eşleşti: İşletme').
    - User with program 'Bilgisayar Programcılığı' + 2026 P3 -> BELİRSİZ (ad listede yok diye UYUMSUZ değil, UNRESOLVED belirsiz kalır).
    - User with program 'Bilgisayar Programcılığı' + 2024 P93 -> UYUMSUZ (KPSS year & type mismatch).
    """
    pos1 = positions[0]

    # 1. İşletme -> EŞLEŞİYOR
    prof_isletme = Profile(
        user_id=201,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=201, program_name="İşletme")],
        qualification_codes=[],
        kpss_records=[UserKPSS(user_id=201, kpss_year=2026, kpss_type="P3", kpss_score=82.0)],
        cities=[UserCity(user_id=201, city_name="DÜZCE")],
    )
    res1 = engine.match(prof_isletme, pos1)
    assert res1.status == MatchingStatus.ESLESIYOR
    assert "education" in res1.matched_fields
    assert any("program adı eşleşti: İşletme" in note for note in res1.evidence_notes)
    assert "program adı eşleşti: İşletme" in res1.explanation

    # 1b. Muhasebe -> EŞLEŞİYOR (Aşama 8.1 requirement)
    prof_muhasebe = Profile(
        user_id=204,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=204, program_name="Muhasebe")],
        qualification_codes=[],
        kpss_records=[UserKPSS(user_id=204, kpss_year=2026, kpss_type="P3", kpss_score=80.0)],
        cities=[UserCity(user_id=204, city_name="DÜZCE")],
    )
    res_muhasebe = engine.match(prof_muhasebe, pos1)
    assert res_muhasebe.status == MatchingStatus.ESLESIYOR
    assert "education" in res_muhasebe.matched_fields
    assert any("program adı eşleşti: Muhasebe" in note for note in res_muhasebe.evidence_notes)

    # 2. İşletme Yönetimi -> BELİRSİZ (kısmi örtüşme)
    prof_isletme_yonetimi = Profile(
        user_id=205,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=205, program_name="İşletme Yönetimi")],
        qualification_codes=[],
        kpss_records=[UserKPSS(user_id=205, kpss_year=2026, kpss_type="P3", kpss_score=80.0)],
        cities=[UserCity(user_id=205, city_name="DÜZCE")],
    )
    res_partial = engine.match(prof_isletme_yonetimi, pos1)
    assert res_partial.status == MatchingStatus.BELIRSIZ
    assert "education" in res_partial.unverified_fields

    # 3. Bilgisayar Programcılığı + 2026 P3 -> UYUMSUZ (Aşama 8.1: ad listede yok ve örtüşme yok)
    prof_bilgisayar_p3 = Profile(
        user_id=202,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=202, program_name="Bilgisayar Programcılığı")],
        qualification_codes=[],
        kpss_records=[UserKPSS(user_id=202, kpss_year=2026, kpss_type="P3", kpss_score=82.0)],
        cities=[UserCity(user_id=202, city_name="DÜZCE")],
    )
    res2 = engine.match(prof_bilgisayar_p3, pos1)
    assert res2.status == MatchingStatus.UYUMSUZ
    assert "education" in res2.conflicted_fields
    assert "Bölümünüz ilandaki program listesinde yok" in res2.explanation

    # 3. Bilgisayar Programcılığı + 2024 P93 -> UYUMSUZ (due to KPSS)
    prof_bilgisayar_p93 = Profile(
        user_id=203,
        education_level="onlisans",
        allow_general=True,
        programs=[UserProgram(user_id=203, program_name="Bilgisayar Programcılığı")],
        qualification_codes=[UserQualificationCode(user_id=203, code="3249", source_type="program")],
        kpss_records=[UserKPSS(user_id=203, kpss_year=2024, kpss_type="P93", kpss_score=82.0)],
        cities=[UserCity(user_id=203, city_name="DÜZCE")],
    )
    res3 = engine.match(prof_bilgisayar_p93, pos1)
    assert res3.status == MatchingStatus.UYUMSUZ
    assert "kpss" in res3.conflicted_fields


def test_asama_8_2_program_adi_tire_ayristirma_maliye_belirsiz(positions: list, engine: MatchingEngine):
    """
    Aşama 8.2 Testi:
    İlan metnindeki tire ile birleşik liste adları ("İşletme-Maliye") sözcüklere ayrılmalı:
    - "Maliye" bölümü olan kullanıcı Büro Personeli (#01) için BELİRSİZ olmalı (UYUMSUZ değil);
    - "Hemşirelik" bölümü olan kullanıcı UYUMSUZ kalmalı ("Bölümünüz ilandaki program listesinde yok").
    """
    pos1 = positions[0]  # Büro Personeli

    # 1. Maliye kullanıcısı -> BELİRSİZ (İşletme-Maliye ile kısmi örtüşme)
    prof_maliye = Profile(
        user_id=208,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=208, program_name="Maliye")],
        qualification_codes=[],
        kpss_records=[UserKPSS(user_id=208, kpss_year=2026, kpss_type="P3", kpss_score=80.0)],
        cities=[UserCity(user_id=208, city_name="DÜZCE")],
    )
    res_maliye = engine.match(prof_maliye, pos1)
    assert res_maliye.status == MatchingStatus.BELIRSIZ
    assert "education" in res_maliye.unverified_fields
    assert any("kısmen örtüşüyor" in note for note in res_maliye.evidence_notes)

    # 2. Hemşirelik kullanıcısı -> UYUMSUZ (ilan program listesinde hiçbir örtüşme yok)
    prof_hemsire = Profile(
        user_id=209,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=209, program_name="Hemşirelik")],
        qualification_codes=[],
        kpss_records=[UserKPSS(user_id=209, kpss_year=2026, kpss_type="P3", kpss_score=80.0)],
        cities=[UserCity(user_id=209, city_name="DÜZCE")],
    )
    res_hemsire = engine.match(prof_hemsire, pos1)
    assert res_hemsire.status == MatchingStatus.UYUMSUZ
    assert "education" in res_hemsire.conflicted_fields
    assert "Bölümünüz ilandaki program listesinde yok" in res_hemsire.explanation


def test_education_level_hierarchy_rules(positions: list, engine: MatchingEngine):
    """
    User mandatory hierarchy tests:
    - önlisans kullanıcı + Eczacı (lisans) → UYUMSUZ (Eğitim düzeyiniz ilanın istediği düzeyin altında)
    - lisans kullanıcı + önlisans pozisyon → BELİRSİZ
    - ortaöğretim kullanıcı + önlisans pozisyon → UYUMSUZ
    """
    pos_eczaci = positions[9]  # Eczacı (lisans)
    pos_onlisans = positions[11]  # Sağlık Teknikeri - Anestezi (önlisans)

    # 1. Önlisans kullanıcı + Eczacı (lisans) -> UYUMSUZ
    prof_onlisans = Profile(
        user_id=301,
        education_level="onlisans",
        allow_general=True,
        programs=[UserProgram(user_id=301, program_name="Eczane Hizmetleri")],
        qualification_codes=[],
        kpss_records=[],
        cities=[UserCity(user_id=301, city_name="DÜZCE")],
    )
    res1 = engine.match(prof_onlisans, pos_eczaci)
    assert res1.status == MatchingStatus.UYUMSUZ
    assert "education_level" in res1.conflicted_fields
    assert "Eğitim düzeyiniz ilanın istediği düzeyin altında" in res1.explanation

    # 2. Lisans kullanıcı + önlisans pozisyon -> BELİRSİZ
    prof_lisans = Profile(
        user_id=302,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=302, program_name="Biyoloji")],
        qualification_codes=[],
        kpss_records=[UserKPSS(user_id=302, kpss_year=2024, kpss_type="P93", kpss_score=85.0)],
        cities=[UserCity(user_id=302, city_name="DÜZCE")],
    )
    res2 = engine.match(prof_lisans, pos_onlisans)
    assert res2.status == MatchingStatus.BELIRSIZ
    assert "education_level" in res2.unverified_fields

    # 3. Ortaöğretim kullanıcı + önlisans pozisyon -> UYUMSUZ
    prof_ortaogretim = Profile(
        user_id=303,
        education_level="ortaogretim",
        allow_general=True,
        programs=[],
        qualification_codes=[UserQualificationCode(user_id=303, code="2001", source_type="general_2001_3001_4001")],
        kpss_records=[UserKPSS(user_id=303, kpss_year=2024, kpss_type="P94", kpss_score=85.0)],
        cities=[UserCity(user_id=303, city_name="DÜZCE")],
    )
    res3 = engine.match(prof_ortaogretim, pos_onlisans)
    assert res3.status == MatchingStatus.UYUMSUZ
    assert "education_level" in res3.conflicted_fields
    assert "Eğitim düzeyiniz ilanın istediği düzeyin altında" in res3.explanation


def test_all_18_positions_advertisement_title_and_uncontrolled_conditions(positions: list):
    """Verify advertisement_title and uncontrolled conditions across all 18 positions."""
    from kamudan.handlers.ilanlar_handler import _format_uncontrolled_conditions

    for i, pos in enumerate(positions, 1):
        # 1. advertisement_title must be present and preserve ilan number
        assert pos.advertisement_title is not None
        assert pos.advertisement_title.strip() != ""
        assert pos.advertisement_title.startswith("202603")

        # 2. Informative lines must NEVER be in uncontrolled conditions
        formatted = _format_uncontrolled_conditions(pos)
        assert "görev yapacaktır" not in formatted
        assert "Hizmetli kadrosuna ait görevleri yürütecektir" not in formatted
        assert "istihdam edilmek üzere" not in formatted

    # #8 and #9 Koruma ve Güvenlik Görevlisi must have the 5188 Kanun condition
    pos8 = positions[7]
    pos9 = positions[8]
    assert "20260308" in pos8.advertisement_title
    assert "20260309 - KORUMA VE GÜVENLİK GÖREVLİSİ (HASTANE)" in pos9.advertisement_title

    uncontrolled_8 = _format_uncontrolled_conditions(pos8)
    uncontrolled_9 = _format_uncontrolled_conditions(pos9)

    assert "Özel Güvenlik (5188) Şartları" in uncontrolled_8 or "5188 sayılı" in uncontrolled_8
    assert "Diğer şartlar (ayrıştırılamadı)" not in uncontrolled_8
    assert "Özel Güvenlik (5188) Şartları" in uncontrolled_9 or "5188 sayılı" in uncontrolled_9
    assert "Diğer şartlar (ayrıştırılamadı)" not in uncontrolled_9


def test_kpss_messages_and_card_formatting(positions: list, engine: MatchingEngine):
    """Verify distinct KPSS messages for: no record, empty type, and mismatch with required values."""
    from kamudan.handlers.ilanlar_handler import _format_unverified_conflicted_fields

    pos_buropersoneli = positions[0]  # 2026 P3
    assert pos_buropersoneli.kpss_year == 2026
    assert pos_buropersoneli.kpss_type == "P3"

    # Case 1: No KPSS record at all
    prof_no_kpss = Profile(
        user_id=401,
        education_level="lisans",
        programs=[UserProgram(user_id=401, program_name="İşletme")],
        qualification_codes=[],
        kpss_records=[],
        cities=[UserCity(user_id=401, city_name="DÜZCE")],
    )
    res_no_kpss = engine.match(prof_no_kpss, pos_buropersoneli)
    assert res_no_kpss.status == MatchingStatus.BELIRSIZ
    assert "kpss" in res_no_kpss.unverified_fields
    assert "KPSS kaydınız yok, /profil veya /durum ile ekleyin" in res_no_kpss.explanation
    formatted_no_kpss = _format_unverified_conflicted_fields(res_no_kpss)
    assert "Belirsiz: KPSS kaydınız yok, /profil veya /durum ile ekleyin" in formatted_no_kpss

    # Case 2: KPSS record exists but type is empty/None
    prof_empty_type = Profile(
        user_id=402,
        education_level="lisans",
        programs=[UserProgram(user_id=402, program_name="İşletme")],
        qualification_codes=[],
        kpss_records=[UserKPSS(user_id=402, kpss_year=2024, kpss_type=None, kpss_score=80.0)],
        cities=[UserCity(user_id=402, city_name="DÜZCE")],
    )
    res_empty_type = engine.match(prof_empty_type, pos_buropersoneli)
    assert res_empty_type.status == MatchingStatus.BELIRSIZ
    assert "kpss" in res_empty_type.unverified_fields
    assert "KPSS puan türünüz kayıtlı değil, /durum ile ekleyin" in res_empty_type.explanation
    formatted_empty_type = _format_unverified_conflicted_fields(res_empty_type)
    assert "Belirsiz: KPSS puan türünüz kayıtlı değil, /durum ile ekleyin" in formatted_empty_type

    # Case 3: KPSS record exists with year and type, but mismatch with posting
    prof_mismatch = Profile(
        user_id=403,
        education_level="lisans",
        programs=[UserProgram(user_id=403, program_name="İşletme")],
        qualification_codes=[],
        kpss_records=[UserKPSS(user_id=403, kpss_year=2024, kpss_type="P93", kpss_score=80.0)],
        cities=[UserCity(user_id=403, city_name="DÜZCE")],
    )
    res_mismatch = engine.match(prof_mismatch, pos_buropersoneli)
    assert res_mismatch.status == MatchingStatus.UYUMSUZ
    assert "kpss" in res_mismatch.conflicted_fields
    assert "İlan 2026 P3 istiyor, kaydınız 2024 P93" in res_mismatch.explanation
    formatted_mismatch = _format_unverified_conflicted_fields(res_mismatch)
    assert "Uyumsuz: İlan 2026 P3 istiyor, kaydınız 2024 P93" in formatted_mismatch


