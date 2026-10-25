"""Lightweight command-line interface for database inspection and imports."""

from __future__ import annotations

import argparse
from pathlib import Path
import sys
from typing import Sequence

from kamudan.config import KAMUDAN_DB, QUALIFICATION_SOURCE_VERSION
from kamudan.database import init_db
from kamudan.logging_config import setup_logging
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository


def show_db_status(db_path: str | None = None) -> None:
    """Display strictly read-only summary of the current database state."""
    target_path = Path(db_path).resolve() if db_path else Path(KAMUDAN_DB).resolve()

    print("=== KAMUDAN DB Durumu ===")
    print(f"Veritabanı Yolu: {target_path}")

    if not target_path.exists():
        print("Durum: Veritabanı dosyası henüz oluşturulmamış.")
        print("Şema Sürümü: -")
        print("Toplam Nitelik Kodu: 0")
        print("  - Ortaöğretim: 0")
        print("  - Ön lisans:   0")
        print("  - Lisans:      0")
        print("Toplam Kayıtlı İlan: 0 (Aktif: 0)")
        print("Toplam Pozisyon: 0")
        return

    import sqlite3
    try:
        conn = sqlite3.connect(f"file:{target_path.as_posix()}?mode=ro", uri=True)
    except Exception:
        conn = sqlite3.connect(str(target_path))

    try:
        cur = conn.cursor()

        # Check schema version
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'")
        if cur.fetchone():
            cur.execute("SELECT MAX(version) FROM schema_migrations")
            ver_row = cur.fetchone()
            schema_ver = f"v{ver_row[0]}" if ver_row and ver_row[0] is not None else "Tanımsız"
        else:
            schema_ver = "Tablo yok (başlatılmamış)"
        print(f"Şema Sürümü: {schema_ver}")

        # Check qualifications
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='qualifications'")
        if cur.fetchone():
            cur.execute("SELECT COUNT(*) FROM qualifications")
            total_qual = cur.fetchone()[0]
            cur.execute("SELECT level, COUNT(*) FROM qualifications GROUP BY level")
            level_counts = dict(cur.fetchall())
            print(f"Toplam Nitelik Kodu: {total_qual}")
            print(f"  - Ortaöğretim: {level_counts.get('ortaogretim', 0)}")
            print(f"  - Ön lisans:   {level_counts.get('onlisans', 0)}")
            print(f"  - Lisans:      {level_counts.get('lisans', 0)}")
        else:
            print("Toplam Nitelik Kodu: 0 (tablo yok)")
            print("  - Ortaöğretim: 0")
            print("  - Ön lisans:   0")
            print("  - Lisans:      0")

        # Check jobs
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='jobs'")
        if cur.fetchone():
            cur.execute("SELECT COUNT(*) FROM jobs")
            total_jobs = cur.fetchone()[0]
            cur.execute(
                "SELECT COUNT(*) FROM jobs WHERE is_quarantined = 0 AND (application_end IS NULL OR application_end >= datetime('now'))"
            )
            active_jobs = cur.fetchone()[0]
            print(f"Toplam Kayıtlı İlan: {total_jobs} (Aktif: {active_jobs})")
        else:
            print("Toplam Kayıtlı İlan: 0 (Aktif: 0)")

        # Check job positions
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='job_positions'")
        if cur.fetchone():
            cur.execute("SELECT COUNT(*) FROM job_positions")
            total_positions = cur.fetchone()[0]
            print(f"Toplam Pozisyon: {total_positions}")
        else:
            print("Toplam Pozisyon: 0 (tablo yok)")

    finally:
        conn.close()


def run_show_fixture(file_path: str, db_path: str | None = None) -> None:
    """Print side-by-side comparison of raw JSON fixture vs parser outputs, and profile matching results."""
    init_db(db_path)
    q_repo = QualificationRepository(db_path)
    if q_repo.count() == 0:
        from kamudan.services.qualification_service import QualificationService
        service = QualificationService(repo=q_repo)
        service.import_all()

    import json
    from kamudan.matching import MatchingEngine
    from kamudan.models import (
        Profile,
        UserCity,
        UserKPSS,
        UserProgram,
        UserQualificationCode,
    )
    from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter
    from kamudan.scrapers.text_parser import clean_bbcode

    adapter = KariyerKapisiAdapter(qualification_repo=q_repo)
    with open(file_path, "r", encoding="utf-8") as f:
        raw_positions = json.load(f)

    job, adapted_positions = adapter.adapt_job(raw_positions, fallback_job_id="KK-FIXTURE-01")

    print("\n### TABLO 1: Ham JSON vs Ayrıştırıcı Çıktısı (Yan Yana Karşılaştırma)\n")
    print("| # | Ham İlan Başlığı / Unvan | Ham İlk Koşul Satırı | Ham Kontenjan Listesi | Ayrıştırıcı Unvanı | Kontenjan | İl | Eğitim Düzeyi | KPSS Yıl/Tür | Kodlar / Ağaç Düğümü |")
    print("|---|---|---|---|---|---|---|---|---|---|")

    for idx, (raw_pos, parsed_pos) in enumerate(zip(raw_positions, adapted_positions)):
        raw_title = (raw_pos.get("unvan") or raw_pos.get("ilanBaslik") or "").strip()
        cleaned_metin = clean_bbcode(raw_pos.get("ilanMetni") or "")
        lines = [line.strip(" \t\r") for line in cleaned_metin.split("\n") if line.strip(" \t\r")]
        first_cond = lines[0] if lines else ""
        first_cond_clean = first_cond.replace("|", "\\|").replace("\n", " ")
        if len(first_cond_clean) > 60:
            first_cond_clean = first_cond_clean[:57] + "..."

        raw_k_list = str(raw_pos.get("kontenjanList") or [])
        raw_k_list_clean = raw_k_list.replace("|", "\\|")

        parsed_title = parsed_pos.title
        quota = parsed_pos.quota if parsed_pos.quota is not None else "-"
        city = parsed_pos.city or "-"
        edu_level = parsed_pos.education_level or "-"

        if not parsed_pos.kpss_required:
            kpss = "Sınavsız (KPSS Yok)"
        elif parsed_pos.kpss_year and parsed_pos.kpss_type:
            kpss = f"{parsed_pos.kpss_year} {parsed_pos.kpss_type}"
        elif parsed_pos.kpss_year:
            kpss = f"{parsed_pos.kpss_year}"
        else:
            kpss = "-"

        tree = parsed_pos.education_condition_tree
        codes = parsed_pos.qualification_codes
        if tree and tree.get("node_type") == "UNRESOLVED":
            code_desc = f"UNRESOLVED ({tree.get('value')})"
        elif codes:
            code_desc = ", ".join(codes)
        elif tree:
            code_desc = f"Ağaç ({tree.get('node_type')})"
        else:
            code_desc = "UNRESOLVED"

        print(f"| {idx+1:02d} | {raw_title} | {first_cond_clean} | {raw_k_list_clean} | {parsed_title} | {quota} | {city} | {edu_level} | {kpss} | {code_desc} |")

    # Match Profile (a) and (b)
    engine = MatchingEngine()

    prof_a = Profile(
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

    prof_b = Profile(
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

    for prof_name, prof in [
        ("(a) Ön Lisans / Bilgisayar Programcılığı / 3249 / 2024 P93", prof_a),
        ("(b) Lisans / Hemşirelik / 4605 / 2026 P3", prof_b),
    ]:
        print(f"\n### TABLO: Profil {prof_name} Eşleştirme Sonuçları\n")
        print("| # | Pozisyon Unvanı | Kontenjan | Durum | Eşleşen Alanlar | Çelişen / Belirsiz Alanlar | Açıklama / Gerekçe |")
        print("|---|---|---|---|---|---|---|")
        for idx, pos in enumerate(adapted_positions):
            res = engine.match(prof, pos)
            matched = ", ".join(res.matched_fields) if res.matched_fields else "-"
            issues = []
            if res.conflicted_fields:
                issues.append(f"Çelişen: {', '.join(res.conflicted_fields)}")
            if res.unverified_fields:
                issues.append(f"Belirsiz: {', '.join(res.unverified_fields)}")
            issues_str = "; ".join(issues) if issues else "-"
            exp = res.explanation.replace("|", "\\|").replace("\n", " ")
            print(f"| {idx+1:02d} | {pos.title} | {pos.quota} | **{res.status.value}** | {matched} | {issues_str} | {exp} |")


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint."""
    if sys.stdout and hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
        except Exception:
            pass
    setup_logging()
    parser = argparse.ArgumentParser(
        prog="kamudan-cli",
        description="KAMUDAN Telegram Bot Veritabanı ve Yönetim Aracı",
    )
    subparsers = parser.add_subparsers(dest="command", help="Komutlar")

    # status command (read-only by default)
    status_parser = subparsers.add_parser("status", help="Veritabanı durumunu ve sayaçları gösterir (Salt okunur)")
    status_parser.add_argument("--db", default=None, help="İncelenecek SQLite veritabanı yolu (varsayılan: KAMUDAN_DB)")

    # import-qualifications command (explicit write)
    subparsers.add_parser("import-qualifications", help="Nitelik kodları CSV dosyalarını içe aktarır")

    # import-jobs command (explicit write)
    import_jobs_parser = subparsers.add_parser("import-jobs", help="İlan JSON dosyasını içe aktarır")
    import_jobs_parser.add_argument("file", help="İlan JSON dosya yolu")

    # show-fixture command
    show_fixture_parser = subparsers.add_parser(
        "show-fixture",
        help="İlan fixture dosyasını ham JSON ve ayrıştırıcı çıktısıyla tablo olarak gösterir",
    )
    show_fixture_parser.add_argument("file", help="İlan fixture JSON dosya yolu")

    # import-fixture command (Demo CLI)
    import_fixture_parser = subparsers.add_parser(
        "import-fixture",
        help="Demo veya test için ilan fixture dosyasını ayrıştırıp belirtilen DB'ye kaydeder",
    )
    import_fixture_parser.add_argument("file", help="İçe aktarılacak JSON fixture dosyası")
    import_fixture_parser.add_argument("--db", required=True, help="Hedef SQLite veritabanı yolu (üretim DB kabul edilmez)")
    import_fixture_parser.add_argument("--write", action="store_true", default=False, help="Veritabanına gerçekten yazar (varsayılan: dry-run)")

    args = parser.parse_args(argv)

    if args.command == "status" or not args.command:
        show_db_status(getattr(args, "db", None))
        return 0
    elif args.command == "import-qualifications":
        init_db(args.db if hasattr(args, "db") else None)
        from kamudan.services.qualification_service import QualificationService
        service = QualificationService(QualificationRepository(getattr(args, "db", None)))
        print("Nitelik kodları içe aktarılıyor...")
        results = service.import_all()
        print(f"İçe aktarma tamamlandı (Sürüm: {QUALIFICATION_SOURCE_VERSION}):")
        print(f"  - Ortaöğretim: {results['ortaogretim']} satır")
        print(f"  - Ön lisans:   {results['onlisans']} satır")
        print(f"  - Lisans:      {results['lisans']} satır")
        print(f"  - Toplam:      {results['total']} nitelik kaydı kaydedildi.")
        return 0
    elif args.command == "import-jobs":
        print(f"İlan dosyası içe aktarma Aşama 3'te uygulanacaktır: {args.file}")
        return 0
    elif args.command == "show-fixture":
        run_show_fixture(args.file)
        return 0
    elif args.command == "import-fixture":
        return run_import_fixture(args.file, args.db, write=args.write)

    return 0


def run_import_fixture(file_path: str, db_path: str, write: bool = False) -> int:
    """Import fixture JSON into a designated demo database, strictly refusing production DB writes."""
    target_path = Path(db_path).resolve()
    configured_prod = Path(KAMUDAN_DB).resolve()

    if target_path == configured_prod:
        print(
            f"HATA: Belirtilen hedef veritabanı yolu ({target_path}), sistemde ayarlı KAMUDAN_DB ({configured_prod}) ile aynıdır!\n"
            "Üretim veritabanı koruması devrede: Ayarlı üretim veritabanına doğrudan demo fixture yazılamaz.\n"
            "Lütfen yalnızca farklı bir veritabanı dosyası belirtin (örn: --db data/demo.sqlite3).",
            file=sys.stderr,
        )
        return 1

    file_p = Path(file_path)
    if not file_p.exists():
        print(f"HATA: Fixture dosyası bulunamadı: {file_path}", file=sys.stderr)
        return 1

    import json
    from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter

    with open(file_p, "r", encoding="utf-8") as f:
        raw_data = json.load(f)

    if write:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        init_db(str(target_path))
        q_repo = QualificationRepository(str(target_path))
        if q_repo.count() == 0:
            print("Demo veritabanı için nitelik kodları aktarılıyor...")
            from kamudan.services.qualification_service import QualificationService
            service = QualificationService(repo=q_repo)
            service.import_all()
    else:
        q_repo = QualificationRepository()

    adapter = KariyerKapisiAdapter(qualification_repo=q_repo)
    job, adapted_positions = adapter.adapt_job(
        raw_data,
        fallback_job_id=f"FIXTURE-{file_p.stem.upper()}",
        fallback_title="Kamu Personeli Alımı",
        fallback_institution="belirtilmemiş",
    )

    if not write:
        print(f"\n[DRY-RUN] Fixture okundu: {len(adapted_positions)} pozisyon ayrıştırıldı.")
        print(f"  - Kurum:       {job.institution}")
        print(f"  - Son Başvuru: {job.application_end or 'belirtilmemiş'}")
        print(f"  - Link:        {job.link or 'belirtilmemiş'}")
        print(f"  - Hedef DB:    {db_path}")
        print("  NOT: --write parametresi verilmediği için veritabanına yazılmadı.")
        return 0

    j_repo = JobRepository(str(target_path))
    saved_job, was_updated = j_repo.upsert_job(job, adapted_positions)
    print(f"\n[BAŞARILI] {len(adapted_positions)} pozisyon '{db_path}' veritabanına kaydedildi.")
    print(f"  - İlan ID:      {saved_job.source_job_id} (DB ID: {saved_job.id})")
    print(f"  - Kurum:        {saved_job.institution}")
    print(f"  - Son Başvuru:  {saved_job.application_end or 'belirtilmemiş'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
