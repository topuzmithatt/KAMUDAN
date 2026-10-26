"""Stage 10.1 unit tests: parser fixes, condition categories, KPSS min score, display title, and profile matrix."""

import json
from pathlib import Path
import pytest

from kamudan.matching import MatchingEngine
from kamudan.models import (
    Job,
    JobPosition,
    MatchingStatus,
    Profile,
    UserCity,
    UserKPSS,
    UserProgram,
    UserQualificationCode,
)
from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter
from kamudan.scrapers.text_parser import PositionTextParser
from kamudan.handlers.ilanlar_handler import clean_display_title, format_position_card


@pytest.fixture
def parser():
    return PositionTextParser()


@pytest.fixture
def adapter():
    return KariyerKapisiAdapter()


@pytest.fixture
def real_positions_25(adapter):
    """Load all 25 positions from the 3 real announcements in memory without touching production DB."""
    alt_duzce = Path("tests/fixtures/gercek/altilanlar_duzce.json")
    alt_itu = Path("tests/fixtures/gercek/altilanlar_itu.json")
    alt_marka = Path("tests/fixtures/gercek/altilanlar_marka.json")

    pos_d = adapter.parse_positions(json.loads(alt_duzce.read_text(encoding="utf-8")), ilan_guid="9a12db48-03c8-46f2-8276-adfec8e26efa")
    pos_i = adapter.parse_positions(json.loads(alt_itu.read_text(encoding="utf-8")), ilan_guid="cb266bf7-8022-4349-b285-053be1f91922")
    pos_m = adapter.parse_positions(json.loads(alt_marka.read_text(encoding="utf-8")), ilan_guid="ac9395a0-1096-4384-abba-76719301f64a")

    all_pos = pos_d + pos_i + pos_m
    assert len(all_pos) == 25
    return all_pos


def test_a1_itu_dp1_general_high_school_resolution(parser, adapter):
    """A1: DP-1 'a) Lise veya dengi okul mezunu olmak.' -> Ortaöğretim düzeyi, 2001 general code."""
    raw = (
        "a) Lise veya dengi okul mezunu olmak.\n"
        "b) Son başvuru tarihi itibariyle 35 yaşını doldurmamış olmak.\n"
        "c) 2024 KPSS P94 puan türünden 55 ve üzeri puan almış olmak."
    )
    pos_dict = {"ilanMetni": raw, "unvan": "DESTEK PERSONELİ", "ilanBaslik": "Destek Personeli DP-1"}
    parsed = parser.parse(pos_dict)
    assert parsed.education_level == "ortaogretim"
    assert "2001" in parsed.qualification_codes

    engine = MatchingEngine()
    positions = adapter.parse_positions([pos_dict])
    pos = positions[0]
    prof_duz_lise = Profile(
        user_id=1,
        education_level="ortaogretim",
        high_school_type="duz",
        allow_general=True,
        programs=[],
        qualification_codes=[UserQualificationCode(user_id=1, code="2001", source_type="general")],
        kpss_records=[UserKPSS(user_id=1, kpss_year=2024, kpss_type="P94", kpss_score=65.0)],
        cities=[UserCity(user_id=1, city_name="TÜMÜ", is_all=True)],
    )
    res = engine.match(prof_duz_lise, pos)
    assert res.status == MatchingStatus.ESLESIYOR

    # Other variants coverage
    for variant in ["Lise ve dengi okul mezunu olmak.", "lise mezunu olmak", "ortaöğretim mezunu olmak"]:
        p_var = parser.parse({"ilanMetni": variant, "unvan": "HİZMETLİ", "ilanBaslik": "Hizmetli"})
        assert p_var.education_level == "ortaogretim"
        assert "2001" in p_var.qualification_codes


def test_a2_itu_tkn1_duz_lise_incompatible(real_positions_25):
    """A2: TKN-1 'Ortaöğretim Kurumlarının (lise ve dengi) Tesisat Teknolojisi ve İklimlendirme Alanı...' -> Düz Lise UYUMSUZ."""
    tkn1 = next(p for p in real_positions_25 if "TKN-1" in (p.advertisement_title or p.title))
    engine = MatchingEngine()

    prof_duz_lise = Profile(
        user_id=1,
        education_level="ortaogretim",
        high_school_type="duz",
        allow_general=True,
        programs=[],
        qualification_codes=[UserQualificationCode(user_id=1, code="2001", source_type="general")],
        kpss_records=[UserKPSS(user_id=1, kpss_year=2024, kpss_type="P94", kpss_score=75.0)],
        cities=[UserCity(user_id=1, city_name="TÜMÜ", is_all=True)],
    )
    res = engine.match(prof_duz_lise, tkn1)
    assert res.status == MatchingStatus.UYUMSUZ
    assert "education" in res.conflicted_fields
    assert "Düz lise mezuniyeti alan/dal şartını karşılamamaktadır" in res.explanation


def test_a3_categorized_conditions_not_under_other(real_positions_25):
    """A3: Lettered conditions are recognized and not under 'Diğer şartlar (ayrıştırılamadı)'."""
    kgg1 = next(p for p in real_positions_25 if "KGG-1" in (p.advertisement_title or p.title))
    uncontrolled = kgg1.uncontrolled_conditions
    joined = " ".join(uncontrolled)

    # Required categories present
    assert any("Yaş Şartı" in c for c in uncontrolled)
    assert any("Özel Güvenlik (5188) Şartları" in c for c in uncontrolled)
    assert any("Askerlik Şartı" in c for c in uncontrolled)
    assert any("Dövme Şartı" in c for c in uncontrolled)
    assert any("Örgün Öğrenci Olmama Şartı" in c for c in uncontrolled)
    assert any("Vardiya / Sağlık Koşulları" in c for c in uncontrolled)

    # 5188 and other recognized items must NOT be under 'Diğer şartlar (ayrıştırılamadı)'
    assert "Diğer şartlar (ayrıştırılamadı)" not in joined


def test_a4_kpss_min_score_evaluation():
    """A4: User score below threshold -> UYUMSUZ with exact reason; missing score -> BELİRSİZ."""
    engine = MatchingEngine()
    pos = JobPosition(
        job_id=1,
        title="Destek Personeli",
        education_level="ortaogretim",
        qualification_codes=["2001"],
        kpss_required=True,
        kpss_year=2024,
        kpss_type="P94",
        kpss_min_score=60.0,
        city="İSTANBUL",
    )

    # 1. Below threshold (55 < 60) -> UYUMSUZ with exact justification
    prof_low = Profile(
        user_id=10,
        education_level="ortaogretim",
        allow_general=True,
        qualification_codes=[UserQualificationCode(user_id=10, code="2001", source_type="general")],
        kpss_records=[UserKPSS(user_id=10, kpss_year=2024, kpss_type="P94", kpss_score=55.0)],
        cities=[UserCity(user_id=10, city_name="İSTANBUL")],
    )
    res_low = engine.match(prof_low, pos)
    assert res_low.status == MatchingStatus.UYUMSUZ
    assert "kpss_score" in res_low.conflicted_fields
    assert "KPSS puanınız ilanın aradığı en az puanın altında" in res_low.explanation

    # 2. Score not entered (kpss_score is None) -> BELİRSİZ
    prof_none = Profile(
        user_id=11,
        education_level="ortaogretim",
        allow_general=True,
        qualification_codes=[UserQualificationCode(user_id=11, code="2001", source_type="general")],
        kpss_records=[UserKPSS(user_id=11, kpss_year=2024, kpss_type="P94", kpss_score=None)],
        cities=[UserCity(user_id=11, city_name="İSTANBUL")],
    )
    res_none = engine.match(prof_none, pos)
    assert res_none.status == MatchingStatus.BELIRSIZ
    assert "kpss_score" in res_none.unverified_fields
    assert "KPSS puanı girilmemiş" in res_none.explanation

    # 3. Score meets or exceeds threshold (60 >= 60) -> ESLESIYOR
    prof_ok = Profile(
        user_id=12,
        education_level="ortaogretim",
        allow_general=True,
        qualification_codes=[UserQualificationCode(user_id=12, code="2001", source_type="general")],
        kpss_records=[UserKPSS(user_id=12, kpss_year=2024, kpss_type="P94", kpss_score=60.0)],
        cities=[UserCity(user_id=12, city_name="İSTANBUL")],
    )
    res_ok = engine.match(prof_ok, pos)
    assert res_ok.status == MatchingStatus.ESLESIYOR


def test_a5_gorev_tanimi_excluded_from_conditions(parser):
    """A5: 'GÖREV TANIMI' and following text are excluded from condition parsing."""
    raw = (
        "a) Lise mezunu olmak.\n"
        "b) 2024 KPSS P94 puan türünden 55 ve üzeri puan almış olmak.\n"
        "\nGÖREV TANIMI:\n"
        "a) Açık ve kapalı alanların temizlik işleri.\n"
        "b) Çöp toplama ve ayrıştırma."
    )
    parsed = parser.parse({"ilanMetni": raw, "unvan": "HİZMETLİ", "ilanBaslik": "Hizmetli DP-1"})
    # Job tasks should not become conditions
    uncontrolled = parsed.uncontrolled_conditions
    assert not any("temizlik işleri" in c.lower() for c in uncontrolled)
    assert not any("çöp toplama" in c.lower() for c in uncontrolled)


def test_a6_gender_extracted_from_title(real_positions_25):
    """A6: Gender read from title words ('- Erkek', '- Kadın') as uncontrolled condition."""
    kgg1 = next(p for p in real_positions_25 if "KGG-1" in (p.advertisement_title or p.title))
    kgg2 = next(p for p in real_positions_25 if "KGG-2" in (p.advertisement_title or p.title))

    assert any("Cinsiyet: ERKEK" in c for c in kgg1.uncontrolled_conditions)
    assert any("Cinsiyet: KADIN" in c for c in kgg2.uncontrolled_conditions)


def test_a7_clean_display_title_strips_leading_numbers():
    """A7: Leading announcement number is stripped from display title without altering original text."""
    raw1 = "20260308 - KORUMA VE GÜVENLİK GÖREVLİSİ"
    raw2 = "20260309 - KORUMA VE GÜVENLİK GÖREVLİSİ (HASTANE)"
    raw3 = "Destek Personeli DP-1"

    assert clean_display_title(raw1) == "KORUMA VE GÜVENLİK GÖREVLİSİ"
    assert clean_display_title(raw2) == "KORUMA VE GÜVENLİK GÖREVLİSİ (HASTANE)"
    assert clean_display_title(raw3) == "Destek Personeli DP-1"


def test_profile_matrix_on_25_real_positions(real_positions_25):
    """
    PROFILE MATRIX TEST (3 real announcements = 25 positions in memory, no DB write):
    P-C: Ön lisans, Anestezi, KPSS 2024 P93 85.63, genel ilan HAYIR -> EŞLEŞİYOR 1 (Düzce Sağlık Teknikeri Anestezi), BELİRSİZ 0.
    P-B: aynı profil, genel ilan EVET -> EŞLEŞİYOR 5 (İTÜ KGG-1, İTÜ KGG-2, Düzce Koruma ve Güvenlik, Düzce Koruma ve Güvenlik Hastane, Düzce Anestezi), BELİRSİZ 0.
    P-D: Lisans, Hemşirelik, KPSS 2026 P3 86.35, genel ilan EVET -> EŞLEŞİYOR 1 (Düzce Hemşire), BELİRSİZ 0.
    P-E: Ortaöğretim Düz Lise, KPSS kayıtları 2026 P3 86.35 ve 2024 P94 85.63, genel ilan EVET -> EŞLEŞİYOR 3 (Düzce Destek Personeli Temizlik, Temizlik-Hastane, İTÜ DP-1), BELİRSİZ 0.
    """
    engine = MatchingEngine()

    # P-C
    p_c = Profile(
        user_id=1,
        education_level="onlisans",
        programs=[UserProgram(user_id=1, program_name="Anestezi")],
        qualification_codes=[UserQualificationCode(user_id=1, code="3007", source_type="program")],
        kpss_records=[UserKPSS(user_id=1, kpss_year=2024, kpss_type="P93", kpss_score=85.63)],
        cities=[UserCity(user_id=1, city_name="TÜMÜ", is_all=True)],
        allow_general=False,
    )
    res_c = [engine.match(p_c, p) for p in real_positions_25]
    eslesen_c = [p.advertisement_title or p.title for p, r in zip(real_positions_25, res_c) if r.status == MatchingStatus.ESLESIYOR]
    belirsiz_c = [p.advertisement_title or p.title for p, r in zip(real_positions_25, res_c) if r.status in (MatchingStatus.BELIRSIZ, MatchingStatus.INCELEME_GEREKLI)]
    assert len(eslesen_c) == 1
    assert "SAĞLIK TEKNİKERİ (ANESTEZİ)" in eslesen_c[0]
    assert len(belirsiz_c) == 0

    # P-B
    p_b = Profile(
        user_id=2,
        education_level="onlisans",
        programs=[UserProgram(user_id=2, program_name="Anestezi")],
        qualification_codes=[
            UserQualificationCode(user_id=2, code="3007", source_type="program"),
            UserQualificationCode(user_id=2, code="3001", source_type="general_2001_3001_4001"),
        ],
        kpss_records=[UserKPSS(user_id=2, kpss_year=2024, kpss_type="P93", kpss_score=85.63)],
        cities=[UserCity(user_id=2, city_name="TÜMÜ", is_all=True)],
        allow_general=True,
    )
    res_b = [engine.match(p_b, p) for p in real_positions_25]
    eslesen_b = [p.advertisement_title or p.title for p, r in zip(real_positions_25, res_b) if r.status == MatchingStatus.ESLESIYOR]
    belirsiz_b = [p.advertisement_title or p.title for p, r in zip(real_positions_25, res_b) if r.status in (MatchingStatus.BELIRSIZ, MatchingStatus.INCELEME_GEREKLI)]
    assert len(eslesen_b) == 5
    assert len(belirsiz_b) == 0
    matched_names = " ".join(eslesen_b)
    assert "KGG-1" in matched_names
    assert "KGG-2" in matched_names
    assert "ANESTEZİ" in matched_names
    assert "20260308" in matched_names or "KORUMA VE GÜVENLİK GÖREVLİSİ" in matched_names
    assert "20260309" in matched_names or "HASTANE" in matched_names

    # P-D
    p_d = Profile(
        user_id=3,
        education_level="lisans",
        programs=[UserProgram(user_id=3, program_name="Hemşirelik")],
        qualification_codes=[
            UserQualificationCode(user_id=3, code="4605", source_type="program"),
            UserQualificationCode(user_id=3, code="4001", source_type="general_2001_3001_4001"),
        ],
        kpss_records=[UserKPSS(user_id=3, kpss_year=2026, kpss_type="P3", kpss_score=86.35)],
        cities=[UserCity(user_id=3, city_name="TÜMÜ", is_all=True)],
        allow_general=True,
    )
    res_d = [engine.match(p_d, p) for p in real_positions_25]
    eslesen_d = [p.advertisement_title or p.title for p, r in zip(real_positions_25, res_d) if r.status == MatchingStatus.ESLESIYOR]
    belirsiz_d = [p.advertisement_title or p.title for p, r in zip(real_positions_25, res_d) if r.status in (MatchingStatus.BELIRSIZ, MatchingStatus.INCELEME_GEREKLI)]
    assert len(eslesen_d) == 1
    assert "HEMŞİRE" in eslesen_d[0]
    assert len(belirsiz_d) == 0

    # P-E
    p_e = Profile(
        user_id=4,
        education_level="ortaogretim",
        high_school_type="duz",
        programs=[],
        qualification_codes=[UserQualificationCode(user_id=4, code="2001", source_type="general_2001_3001_4001")],
        kpss_records=[
            UserKPSS(user_id=4, kpss_year=2026, kpss_type="P3", kpss_score=86.35),
            UserKPSS(user_id=4, kpss_year=2024, kpss_type="P94", kpss_score=85.63),
        ],
        cities=[UserCity(user_id=4, city_name="TÜMÜ", is_all=True)],
        allow_general=True,
    )
    res_e = [engine.match(p_e, p) for p in real_positions_25]
    eslesen_e = [p.advertisement_title or p.title for p, r in zip(real_positions_25, res_e) if r.status == MatchingStatus.ESLESIYOR]
    belirsiz_e = [p.advertisement_title or p.title for p, r in zip(real_positions_25, res_e) if r.status in (MatchingStatus.BELIRSIZ, MatchingStatus.INCELEME_GEREKLI)]
    assert len(eslesen_e) == 3
    assert len(belirsiz_e) == 0
    matched_e_names = " ".join(eslesen_e)
    assert "20260305" in matched_e_names or "TEMİZLİK" in matched_e_names
    assert "20260306" in matched_e_names or "HASTANE" in matched_e_names
    assert "DP-1" in matched_e_names
