"""Stage 10.4 tests: consistency between bot and explain paths, and CLI end-to-end execution."""

from pathlib import Path
import shutil
import pytest

from kamudan.cli import clean_display_title, main, run_explain
from kamudan.matching import MatchingEngine
from kamudan.models import MatchingStatus
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.user_repository import UserRepository, build_profile_from_specs


@pytest.fixture
def stage10_4_db(tmp_path: Path) -> str:
    """Provide an isolated database copy with schema v5, 25 positions, and official qualifications."""
    src_db = Path("data/test_live2.sqlite3")
    if not src_db.exists():
        pytest.skip("data/test_live2.sqlite3 bulunamadı")
    dest_db = tmp_path / "test_stage10_4.sqlite3"
    shutil.copy(src_db, dest_db)
    return str(dest_db)


def test_consistency_profiles_bot_vs_explain(stage10_4_db: str):
    """
    Requirement 5:
    Profiller P-C, P-B, P-D, P-E için 25 pozisyonun tamamında bot yolu (get_profile)
    ile explain yolu (build_profile_from_specs) aynı sonucu vermelidir.
    Sayılar (EŞLEŞİYOR / BELİRSİZ):
      P-C: 1 / 0
      P-B: 5 / 0
      P-D: 1 / 0
      P-E: 3 / 0
    Ayrıca P-C ve P-B için Elektronörofizyoloji ve Diyaliz UYUMSUZ olmalıdır.
    """
    u_repo = UserRepository(stage10_4_db)
    j_repo = JobRepository(stage10_4_db)
    jobs = j_repo.list_all_jobs(include_quarantined=False)
    assert sum(len(j.positions) for j in jobs) == 25
    engine = MatchingEngine()

    profiles_specs = [
        # P-C: Ön lisans, Anestezi, 2024 P93 85.63, genel HAYIR -> 1 / 0
        {
            "id": 101,
            "level": "onlisans",
            "program": "Anestezi",
            "kpss": ["2024:P93:85.63"],
            "genel": False,
            "exp_matched": 1,
            "exp_uncertain": 0,
            "exp_incompatible": 24,
        },
        # P-B: Ön lisans, Anestezi, 2024 P93 85.63, genel EVET -> 5 / 0
        {
            "id": 102,
            "level": "onlisans",
            "program": "Anestezi",
            "kpss": ["2024:P93:85.63"],
            "genel": True,
            "exp_matched": 5,
            "exp_uncertain": 0,
            "exp_incompatible": 20,
        },
        # P-D: Lisans, Hemşirelik, 2026 P3 86.35, genel EVET -> 1 / 0
        {
            "id": 103,
            "level": "lisans",
            "program": "Hemşirelik",
            "kpss": ["2026:P3:86.35"],
            "genel": True,
            "exp_matched": 1,
            "exp_uncertain": 0,
            "exp_incompatible": 24,
        },
        # P-E: Ortaöğretim, Düz Lise, 2026 P3 86.35 ve 2024 P94 85.63, genel EVET -> 3 / 0
        {
            "id": 104,
            "level": "ortaogretim",
            "program": "Düz Lise",
            "kpss": ["2026:P3:86.35", "2024:P94:85.63"],
            "genel": True,
            "exp_matched": 3,
            "exp_uncertain": 0,
            "exp_incompatible": 22,
        },
    ]

    for spec in profiles_specs:
        uid = spec["id"]
        # Path A: explain temporary profile
        prof_explain = build_profile_from_specs(
            level=spec["level"],
            program=spec["program"],
            kpss_list=spec["kpss"],
            allow_general=spec["genel"],
            user_id=uid,
            db_path=stage10_4_db,
        )

        # Path B: bot persistent profile
        u_repo.save_profile(prof_explain)
        prof_bot = u_repo.get_profile(uid)
        assert prof_bot is not None

        matched_count = 0
        uncertain_count = 0
        incompatible_count = 0

        for job in jobs:
            for pos in job.positions:
                t = pos.advertisement_title or pos.title
                res_exp = engine.match(prof_explain, pos)
                res_bot = engine.match(prof_bot, pos)

                # 1. Exact match between bot path and explain path
                assert res_exp.status == res_bot.status, f"Mismatch on {t} for profile {uid}"
                assert res_exp.is_general_quota_disallowed == res_bot.is_general_quota_disallowed

                if res_exp.status == MatchingStatus.ESLESIYOR:
                    matched_count += 1
                elif res_exp.status in (MatchingStatus.BELIRSIZ, MatchingStatus.INCELEME_GEREKLI):
                    uncertain_count += 1
                else:
                    incompatible_count += 1

                # Specific verification for P-C and P-B on Elektronörofizyoloji and Diyaliz
                if uid in (101, 102):
                    if "ELEKTRONÖROFİZYOLOJİ" in t.upper() or "DİYALİZ" in t.upper():
                        assert res_exp.status == MatchingStatus.UYUMSUZ, (
                            f"{t} must be UYUMSUZ for Anestezi profile, got {res_exp.status}"
                        )
                        assert res_bot.status == MatchingStatus.UYUMSUZ

        assert matched_count == spec["exp_matched"], (
            f"Expected {spec['exp_matched']} matched for profile {uid}, got {matched_count}"
        )
        assert uncertain_count == spec["exp_uncertain"], (
            f"Expected {spec['exp_uncertain']} uncertain for profile {uid}, got {uncertain_count}"
        )
        assert incompatible_count == spec["exp_incompatible"], (
            f"Expected {spec['exp_incompatible']} incompatible for profile {uid}, got {incompatible_count}"
        )


def test_cli_explain_e2e_with_flags(stage10_4_db: str, capsys):
    """
    Requirement 6:
    Uçtan uca test: explain komutunu CLI giriş noktasından (main) bayraklarla çalıştır.
    - Satır sayısı: 25 pozisyon satırı
    - Başlık sütunu <= 70 karakter
    - Bilinen satırlar: Anestezi EŞLEŞİYOR; Elektronörofizyoloji ve Diyaliz UYUMSUZ
    - Genel ilan tercihi yüzünden gizlenenlerde Durum sütununda GİZLİ yazmaz, [gizli: genel ilan tercihi] öneki vardır.
    """
    args = [
        "explain",
        "--db", stage10_4_db,
        "--seviye", "onlisans",
        "--program", "Anestezi",
        "--kpss", "2024:P93:85.63",
        "--genel", "hayir",
    ]
    ret = main(args)
    assert ret == 0

    captured = capsys.readouterr()
    all_lines = [l for l in captured.out.splitlines() if l.strip()]
    # 25 position data rows (rows contain ' | ' and exclude table column header and summary counter)
    data_lines = [l for l in all_lines if " | " in l and not l.startswith("İlan Kısa Adı") and not l.startswith("Toplam:")]
    assert len(data_lines) == 25

    # Check each line's position title length <= 70
    for l in data_lines:
        parts = [p.strip() for p in l.split("|")]
        assert len(parts) >= 4
        title = parts[1]
        assert len(title) <= 70
        # Status column must NEVER be 'GİZLİ'
        assert parts[2] in ("EŞLEŞİYOR", "BELİRSİZ", "UYUMSUZ")

    # Known rows
    anestezi_line = next((l for l in data_lines if "ANESTEZİ" in l), None)
    assert anestezi_line is not None
    assert "EŞLEŞİYOR" in anestezi_line

    elek_line = next((l for l in data_lines if "ELEKTRONÖROFİZYOLOJİ" in l), None)
    assert elek_line is not None
    assert "UYUMSUZ" in elek_line

    diyaliz_line = next((l for l in data_lines if "DİYALİZ" in l), None)
    assert diyaliz_line is not None
    assert "UYUMSUZ" in diyaliz_line

    # General position check (e.g. KGG-1)
    kgg_line = next((l for l in data_lines if "KGG-1" in l), None)
    assert kgg_line is not None
    assert "UYUMSUZ" in kgg_line
    assert "[gizli: genel ilan tercihi]" in kgg_line


def test_cli_explain_e2e_with_registered_profile(stage10_4_db: str, capsys):
    """
    Requirement 6:
    Uçtan uca test: explain komutunu CLI giriş noktasından (main) kayıtlı profil ID ile çalıştır.
    """
    uid = 999
    u_repo = UserRepository(stage10_4_db)
    prof = build_profile_from_specs(
        level="ortaogretim",
        program="Düz Lise",
        kpss_list=["2026:P3:86.35", "2024:P94:85.63"],
        allow_general=True,
        user_id=uid,
        db_path=stage10_4_db,
    )
    u_repo.save_profile(prof)

    args = [
        "explain",
        "--db", stage10_4_db,
        "--id", str(uid),
    ]
    ret = main(args)
    assert ret == 0

    captured = capsys.readouterr()
    all_lines = [l for l in captured.out.splitlines() if l.strip()]
    data_lines = [l for l in all_lines if " | " in l and not l.startswith("İlan Kısa Adı") and not l.startswith("Toplam:")]
    assert len(data_lines) == 25

    # DP-1 must be EŞLEŞİYOR
    dp1_line = next((l for l in data_lines if "DP-1" in l), None)
    assert dp1_line is not None
    assert "EŞLEŞİYOR" in dp1_line

    # All titles <= 70 chars
    for l in data_lines:
        parts = [p.strip() for p in l.split("|")]
        assert len(parts[1]) <= 70
