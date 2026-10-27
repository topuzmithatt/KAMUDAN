"""Stage 10.5 tests: explain registered profile path, profile summary header, and silent error audit."""

import json
from pathlib import Path
import sqlite3
import pytest

from kamudan.cli import main
from kamudan.database import get_db_connection, init_db
from kamudan.models import (
    Profile,
    UserCity,
    UserKPSS,
    UserProgram,
    UserQualificationCode,
)
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.repositories.user_repository import UserRepository, build_profile_from_specs
from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter
from kamudan.services.qualification_service import QualificationService


@pytest.fixture
def tmp_real_db(tmp_path: Path) -> str:
    """Create a temporary sqlite3 database with schema v5 and 25 positions from the 3 real announcements."""
    db_file = tmp_path / "test_stage10_5.sqlite3"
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


def test_explain_registered_profile_single_user_flagless(tmp_real_db: str, capsys):
    """
    Requirement 2, 3, 4:
    Kayıtlı profille bayraksız çalıştırılan explain:
    - Tek bir kayıtlı kullanıcı varsa otomatik olarak o profili seçer ve tam yükler.
    - Çıktının başında kullanılan profil özeti (seviye, program, nitelik kodları, KPSS, genel, şehir, kaynak) yer alır.
    - P-C profili için sonuç: 1 EŞLEŞİYOR, 0 BELİRSİZ, 24 UYUMSUZ.
    """
    u_repo = UserRepository(tmp_real_db)
    uid = 1094202412
    prof = build_profile_from_specs(
        level="onlisans",
        program="Anestezi",
        kpss_list=["2024:P93:85.63"],
        allow_general=False,
        user_id=uid,
        db_path=tmp_real_db,
    )
    u_repo.save_profile(prof)

    # Bayraksız çalıştırma: explain --db <tmp_real_db>
    ret = main(["explain", "--db", tmp_real_db])
    assert ret == 0

    captured = capsys.readouterr()
    out = captured.out

    # 1. Başlık kontrolü
    assert "Kullanılan Profil:" in out
    assert f"• Kaynak: kayıtlı: telegram-id {uid}" in out
    assert "• Seviye: onlisans" in out
    assert "• Program: Anestezi" in out
    assert "• Nitelik Kodları: 3001, 3007" in out
    assert "• KPSS Kayıtları: 2024:P93:85.63" in out
    assert "• Genel İlan Tercihi: Hayır" in out
    assert "• Şehir Tercihi: Tümü" in out

    all_lines = [l for l in out.splitlines() if l.strip()]
    data_lines = [l for l in all_lines if " | " in l and not l.startswith("İlan Kısa Adı") and not l.startswith("Toplam:")]
    assert len(data_lines) == 25

    matched = [l for l in data_lines if len(l.split("|")) >= 3 and l.split("|")[2].strip() == "EŞLEŞİYOR"]
    uncertain = [l for l in data_lines if len(l.split("|")) >= 3 and l.split("|")[2].strip() == "BELİRSİZ"]
    incompatible = [l for l in data_lines if len(l.split("|")) >= 3 and l.split("|")[2].strip() == "UYUMSUZ"]

    assert len(matched) == 1
    assert len(uncertain) == 0
    assert len(incompatible) == 24
    assert any("ANESTEZİ" in l for l in matched)


def test_explain_all_4_profiles_flagged_vs_registered_consistency(tmp_real_db: str, capsys):
    """
    Requirement 4:
    Dört profil için (P-C, P-B, P-D, P-E):
    - Bayraklı yol ile kayıtlı yol 25 pozisyonun tamamında birebir aynı durumu vermelidir.
    - Beklenen sayılar:
        P-C: 1 EŞLEŞİYOR / 0 BELİRSİZ / 24 UYUMSUZ
        P-B: 5 EŞLEŞİYOR / 0 BELİRSİZ / 20 UYUMSUZ
        P-D: 1 EŞLEŞİYOR / 0 BELİRSİZ / 24 UYUMSUZ
        P-E: 3 EŞLEŞİYOR / 0 BELİRSİZ / 22 UYUMSUZ
    """
    u_repo = UserRepository(tmp_real_db)

    test_profiles = [
        {
            "name": "P-C",
            "uid": 201,
            "level": "onlisans",
            "program": "Anestezi",
            "kpss": ["2024:P93:85.63"],
            "genel": False,
            "exp_matched": 1,
            "exp_uncertain": 0,
            "exp_incompatible": 24,
        },
        {
            "name": "P-B",
            "uid": 202,
            "level": "onlisans",
            "program": "Anestezi",
            "kpss": ["2024:P93:85.63"],
            "genel": True,
            "exp_matched": 5,
            "exp_uncertain": 0,
            "exp_incompatible": 20,
        },
        {
            "name": "P-D",
            "uid": 203,
            "level": "lisans",
            "program": "Hemşirelik",
            "kpss": ["2026:P3:86.35"],
            "genel": True,
            "exp_matched": 1,
            "exp_uncertain": 0,
            "exp_incompatible": 24,
        },
        {
            "name": "P-E",
            "uid": 204,
            "level": "ortaogretim",
            "program": "Düz Lise",
            "kpss": ["2026:P3:86.35", "2024:P94:85.63"],
            "genel": True,
            "exp_matched": 3,
            "exp_uncertain": 0,
            "exp_incompatible": 22,
        },
    ]

    for p in test_profiles:
        # Clear users and profile tables to ensure single registered user in DB
        with get_db_connection(tmp_real_db) as conn:
            conn.execute("DELETE FROM user_cities")
            conn.execute("DELETE FROM user_kpss")
            conn.execute("DELETE FROM user_qualification_codes")
            conn.execute("DELETE FROM user_programs")
            conn.execute("DELETE FROM user_profiles")
            conn.execute("DELETE FROM users")

        # Save registered profile
        prof = build_profile_from_specs(
            level=p["level"],
            program=p["program"],
            kpss_list=p["kpss"],
            allow_general=p["genel"],
            user_id=p["uid"],
            db_path=tmp_real_db,
        )
        u_repo.save_profile(prof)

        # 1. Registered path (flagless)
        ret_reg = main(["explain", "--db", tmp_real_db])
        assert ret_reg == 0
        cap_reg = capsys.readouterr()
        reg_lines = [l for l in cap_reg.out.splitlines() if " | " in l and not l.startswith("İlan Kısa Adı") and not l.startswith("Toplam:")]
        assert len(reg_lines) == 25

        # 2. Flagged path
        flag_args = [
            "explain",
            "--db", tmp_real_db,
            "--seviye", p["level"],
            "--program", p["program"],
            "--genel", "evet" if p["genel"] else "hayir",
        ]
        for k_entry in p["kpss"]:
            flag_args.extend(["--kpss", k_entry])
        ret_flags = main(flag_args)
        assert ret_flags == 0
        cap_flags = capsys.readouterr()
        flag_lines = [l for l in cap_flags.out.splitlines() if " | " in l and not l.startswith("İlan Kısa Adı") and not l.startswith("Toplam:")]
        assert len(flag_lines) == 25

        # 3. Verify row-by-row consistency across all 25 positions
        for r_line, f_line in zip(reg_lines, flag_lines):
            r_parts = [part.strip() for part in r_line.split("|")]
            f_parts = [part.strip() for part in f_line.split("|")]
            # Pos title and status must match exactly
            assert r_parts[1] == f_parts[1]
            assert r_parts[2] == f_parts[2]

        # 4. Verify counts
        matched = [l for l in reg_lines if len(l.split("|")) >= 3 and l.split("|")[2].strip() == "EŞLEŞİYOR"]
        uncertain = [l for l in reg_lines if len(l.split("|")) >= 3 and l.split("|")[2].strip() == "BELİRSİZ"]
        incompatible = [l for l in reg_lines if len(l.split("|")) >= 3 and l.split("|")[2].strip() == "UYUMSUZ"]

        assert len(matched) == p["exp_matched"], f"Failed for {p['name']}"
        assert len(uncertain) == p["exp_uncertain"], f"Failed for {p['name']}"
        assert len(incompatible) == p["exp_incompatible"], f"Failed for {p['name']}"


def test_explain_no_registered_user_error(tmp_real_db: str, capsys):
    """
    Requirement 2:
    Kayıtlı kullanıcı yoksa ve bayrak verilmemişse açık bir Türkçe hata mesajı vermeli (kod 1).
    """
    with get_db_connection(tmp_real_db) as conn:
        conn.execute("DELETE FROM user_cities")
        conn.execute("DELETE FROM user_kpss")
        conn.execute("DELETE FROM user_qualification_codes")
        conn.execute("DELETE FROM user_programs")
        conn.execute("DELETE FROM user_profiles")
        conn.execute("DELETE FROM users")

    ret = main(["explain", "--db", tmp_real_db])
    assert ret == 1

    captured = capsys.readouterr()
    assert "kayıtlı kullanıcı profili bulunamadı" in captured.err.lower()
    assert "--seviye" in captured.err


def test_explain_multiple_registered_users_error(tmp_real_db: str, capsys):
    """
    Requirement 2:
    Kayıtlı kullanıcı birden fazlaysa --telegram-id olmadan çalıştırıldığında sessizce birini seçmemeli:
    Kullanıcıları (telegram kimliği ve program) listeleyip Türkçe bir hata vermeli (kod 1).
    --telegram-id verildiğinde ise başarıyla çalışmalı.
    """
    u_repo = UserRepository(tmp_real_db)

    with get_db_connection(tmp_real_db) as conn:
        conn.execute("DELETE FROM user_cities")
        conn.execute("DELETE FROM user_kpss")
        conn.execute("DELETE FROM user_qualification_codes")
        conn.execute("DELETE FROM user_programs")
        conn.execute("DELETE FROM user_profiles")
        conn.execute("DELETE FROM users")

    # 1. Kullanıcı: Ön lisans Anestezi
    prof1 = build_profile_from_specs(
        level="onlisans",
        program="Anestezi",
        kpss_list=["2024:P93:85.63"],
        allow_general=False,
        user_id=111,
        db_path=tmp_real_db,
    )
    u_repo.save_profile(prof1)

    # 2. Kullanıcı: Lisans Hemşirelik
    prof2 = build_profile_from_specs(
        level="lisans",
        program="Hemşirelik",
        kpss_list=["2026:P3:86.35"],
        allow_general=True,
        user_id=222,
        db_path=tmp_real_db,
    )
    u_repo.save_profile(prof2)

    # Bayraksız ve --telegram-id olmadan çalıştırma
    ret = main(["explain", "--db", tmp_real_db])
    assert ret == 1

    captured = capsys.readouterr()
    err = captured.err
    assert "birden fazla kayıtlı profil bulundu" in err.lower()
    assert "111" in err
    assert "Anestezi" in err
    assert "222" in err
    assert "Hemşirelik" in err
    assert "--telegram-id" in err

    # --telegram-id ile çalıştırıldığında ise ilgili kullanıcıyı yüklemeli
    ret_specific = main(["explain", "--db", tmp_real_db, "--id", "111"])
    assert ret_specific == 0
    cap_spec = capsys.readouterr()
    assert "• Kaynak: kayıtlı: telegram-id 111" in cap_spec.out
    assert "• Program: Anestezi" in cap_spec.out


def test_explain_nonexistent_telegram_id_error(tmp_real_db: str, capsys):
    """
    Belirtilen --telegram-id veritabanında yoksa net bir hata vermelidir.
    """
    ret = main(["explain", "--db", tmp_real_db, "--id", "99999999"])
    assert ret == 1
    captured = capsys.readouterr()
    assert "kayıtlı profil bulunamadı" in captured.err.lower()


def test_explain_non_silent_error_on_db_failure(tmp_path: Path, capsys):
    """
    Requirement 5:
    Explain'in kayıtlı profil yükleyicisi veya veritabanı bozuk olduğunda
    sessiz kalmayıp açık bir hata verir (hata yutulmaz, kod 1 döner).
    """
    bad_db = tmp_path / "corrupt.sqlite3"
    bad_db.write_text("not a sqlite database", encoding="utf-8")

    ret = main(["explain", "--db", str(bad_db)])
    assert ret == 1
    captured = capsys.readouterr()
    # Hata stderr'de açıkça bildirilir
    assert "HATA:" in captured.err
