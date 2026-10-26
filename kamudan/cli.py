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

    # parse-real command
    parse_real_parser = subparsers.add_parser(
        "parse-real",
        help="Gerçek Kariyer Kapısı JSON verisini çevrimdışı ayrıştırıp tablo olarak gösterir",
    )
    parse_real_parser.add_argument("mode", choices=["liste", "altilanlar", "onizleme"], help="Ayrıştırma modu")
    parse_real_parser.add_argument("file", help="İncelenecek JSON dosya yolu")

    # import-real command
    import_real_parser = subparsers.add_parser(
        "import-real",
        help="Gerçek Kariyer Kapısı verilerini test veritabanına aktarır (Çevrimdışı)",
    )
    import_real_parser.add_argument("--altilanlar", required=True, help="Alt ilanlar / pozisyonlar JSON dosyası")
    import_real_parser.add_argument("--liste", default=None, help="İlan arama liste yanıtı JSON dosyası (isteğe bağlı)")
    import_real_parser.add_argument("--onizleme", default=None, help="İlan önizleme JSON dosyası (isteğe bağlı)")
    import_real_parser.add_argument("--ilan-guid", default=None, help="İlan GUID (belirtilmezse kurum eşleşmesinden türetilir)")
    import_real_parser.add_argument("--db", required=True, help="Hedef SQLite veritabanı yolu (üretim DB kabul edilmez)")
    import_real_parser.add_argument("--write", action="store_true", default=False, help="Veritabanına gerçekten yazar (varsayılan: dry-run)")

    # fetch-live command
    fetch_live_parser = subparsers.add_parser(
        "fetch-live",
        help="Kariyer Kapısı'ndan manuel ve kontrollü şekilde canlı ilan çeker",
    )
    fetch_live_parser.add_argument(
        "--confirm-live",
        action="store_true",
        default=False,
        help="Canlı ağ çağrısı yapılmasını onaylar (verilmezse ağ çağrısı yapılmaz, kuru çalışma açıklaması basılır)",
    )
    fetch_live_parser.add_argument(
        "--from-cache",
        default=None,
        help="Ağ çağrısı yapmadan, belirtilen ham önbellek klasöründeki JSON dosyalarını ayrıştırıp işler",
    )
    fetch_live_parser.add_argument(
        "--max-ilan",
        type=int,
        default=3,
        help="Ayrıntıları çekilecek azami ilan sayısı (varsayılan: 3, en fazla: 10)",
    )
    fetch_live_parser.add_argument(
        "--ilan-turleri",
        nargs="+",
        default=None,
        help="Filtrelenecek ilan türleri (varsayılan: Sözleşmeli Personel İlanları, A Grubu Memur (Kariyer Meslek), B Grubu Memur)",
    )
    fetch_live_parser.add_argument(
        "--force",
        action="store_true",
        default=False,
        help="30 dakikalık canlı çekim bekleme süresini (cooldown) yok sayarak zorla çalıştırır",
    )
    fetch_live_parser.add_argument(
        "--write",
        action="store_true",
        default=False,
        help="Veritabanına gerçekten yazar (varsayılan: yazmaz, salt okunur)",
    )
    fetch_live_parser.add_argument(
        "--db",
        default=None,
        help="Yazma yapılacak SQLite test veritabanı yolu (üretim KAMUDAN_DB veritabanı kesinlikle reddedilir)",
    )

    # Subparser: explain
    explain_parser = subparsers.add_parser(
        "explain",
        help="DB'deki tüm pozisyonları kullanıcı profiline göre değerlendirir (salt okunur)",
    )
    explain_parser.add_argument(
        "--db",
        default=None,
        help="SQLite veritabanı yolu (salt okunur)",
    )
    explain_parser.add_argument(
        "--telegram-id",
        type=int,
        default=None,
        help="Kayıtlı kullanıcı Telegram ID",
    )
    explain_parser.add_argument(
        "--seviye",
        choices=["ortaogretim", "onlisans", "lisans", "yukseklisans", "yuksek_lisans", "doktora"],
        default=None,
        help="Profil eğitim düzeyi",
    )
    explain_parser.add_argument(
        "--program",
        default=None,
        help="Profil program / bölüm adı",
    )
    explain_parser.add_argument(
        "--kpss",
        action="append",
        default=None,
        help="KPSS kaydı (format: YIL:TUR:PUAN örn: 2024:P93:85.63, tekrarlanabilir)",
    )
    explain_parser.add_argument(
        "--genel",
        choices=["evet", "hayir"],
        default=None,
        help="Genel kontenjan (2001/3001/4001) tercihi (evet/hayir)",
    )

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
    elif args.command == "parse-real":
        return run_parse_real(args.mode, args.file)
    elif args.command == "import-real":
        return run_import_real(
            altilanlar_path=args.altilanlar,
            db_path=args.db,
            liste_path=args.liste,
            onizleme_path=args.onizleme,
            ilan_guid=getattr(args, "ilan_guid", None),
            write=args.write,
        )
    elif args.command == "fetch-live":
        from kamudan.scrapers.live_fetcher import run_live_fetch
        return run_live_fetch(
            confirm_live=args.confirm_live,
            from_cache=args.from_cache,
            max_ilan=args.max_ilan,
            ilan_turleri=args.ilan_turleri,
            force=args.force,
            write=args.write,
            db_path=args.db,
        )
    elif args.command == "explain":
        return run_explain(
            db_path=args.db,
            telegram_id=args.telegram_id,
            seviye=args.seviye,
            program=args.program,
            kpss_list=args.kpss,
            genel=args.genel,
        )

    return 0


def _format_upsert_status(result) -> str:
    """Human-readable Turkish outcome of a job upsert."""
    if result.status == "created":
        return "oluşturuldu"
    if result.status == "updated":
        return f"güncellendi (değişen alanlar: {', '.join(result.changed_fields)})"
    if result.status == "quarantined":
        return "karantinaya alındı (kimlik çakışması)"
    return "değişiklik yok"


def _format_position_summary(result) -> str:
    return (
        f"Pozisyonlar: eklendi {result.positions_added}, güncellendi {result.positions_updated}, "
        f"değişmedi {result.positions_unchanged}, kaynakta yok: {result.positions_missing}"
    )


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
    result = j_repo.upsert_job_detailed(job, adapted_positions)
    saved_job = result.job
    print(f"\n[{_format_upsert_status(result)}] {len(adapted_positions)} pozisyon '{db_path}' veritabanında işlendi.")
    print(f"  - İlan ID:      {saved_job.source_job_id} (DB ID: {saved_job.id})")
    print(f"  - Kurum:        {saved_job.institution}")
    print(f"  - Son Başvuru:  {saved_job.application_end or 'belirtilmemiş'}")
    print(f"  - {_format_position_summary(result)}")
    return 0


def run_parse_real(mode: str, file_path: str) -> int:
    """Parse real Kariyer Kapısı JSON data offline and display formatted output."""
    file_p = Path(file_path)
    if not file_p.exists():
        print(f"HATA: Dosya bulunamadı: {file_path}", file=sys.stderr)
        return 1

    import json
    import re
    from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter

    with open(file_p, "r", encoding="utf-8-sig") as f:
        data = json.load(f)

    q_repo = QualificationRepository()
    adapter = KariyerKapisiAdapter(qualification_repo=q_repo)

    if mode == "liste":
        listings = adapter.parse_list(data)
        print(f"\n### Kariyer Kapısı İlan Arama Listesi ({len(listings)} İlan)\n")
        print("| # | İlan GUID | Kurum Adı | İlan Başlığı | İlan Türü | Başlangıç | Bitiş | Başvuru Linki |")
        print("|---|---|---|---|---|---|---|---|")
        for idx, item in enumerate(listings, 1):
            guid = item["guid"]
            kurum = item["kurum_adi"]
            baslik = item["ilan_baslik"]
            turu = item["ilan_turu"] or "-"
            bas = item["bas_tarih"] or "-"
            bit = item["bit_tarih"] or "-"
            link = item["basvuru_linki"] or "-"
            print(f"| {idx:02d} | {guid} | {kurum} | {baslik} | {turu} | {bas} | {bit} | {link} |")
        return 0

    elif mode == "onizleme":
        preview = adapter.parse_preview(data)
        print("\n### Kariyer Kapısı İlan Önizleme Detayı\n")
        print(f"- **İlan No (ilN_NO):** {preview.get('ilN_NO') or '-'}")
        print(f"- **Kontenjan:** {preview.get('kontenjan') or '-'}")
        print(f"- **e-Devlet Servis URL:** {preview.get('edevlet_url') or '-'}")
        metin = preview.get("ilan_metni") or ""
        metin_preview = (metin[:300] + "...") if len(metin) > 300 else metin
        print(f"- **İlan Metni:**\n{metin_preview}")
        return 0

    elif mode == "altilanlar":
        positions = adapter.parse_positions(data, ilan_guid="KK-REAL")
        print(f"\n### Kariyer Kapısı Alt İlanlar / Pozisyonlar ({len(positions)} Pozisyon)\n")
        print("| # | Pozisyon Kodu | Unvan | Öğrenim Düzeyi | Çözülen / Çözülemeyen Program Adları | KPSS Yıl / Tür / Gerekli mi | Kontenjan | Yükseköğretim Mezunu Olmama Şartı |")
        print("|---|---|---|---|---|---|---|---|")
        for idx, pos in enumerate(positions, 1):
            m = re.match(r"^(\d+)", pos.advertisement_title or "")
            pos_code = m.group(1) if m else (pos.source_position_id or "-")

            unvan = pos.title or "-"
            edu_level = pos.education_level or "-"

            tree = pos.education_condition_tree
            if tree and tree.get("node_type") == "UNRESOLVED":
                val = tree.get("value")
                if isinstance(val, list):
                    progs_str = ", ".join(val[:4])
                    if len(val) > 4:
                        progs_str += f" (+{len(val)-4} program)"
                    program_desc = f"Çözülemeyen: {progs_str}"
                else:
                    program_desc = f"Çözülemeyen: {str(val)[:40]}"
            elif pos.qualification_codes:
                codes_str = ", ".join(pos.qualification_codes)
                program_desc = f"Çözülen ({codes_str})"
            elif tree and tree.get("programs"):
                program_desc = f"Çözülen: {', '.join(tree['programs'])}"
            elif pos.is_education_unresolved:
                program_desc = "Çözülemeyen"
            else:
                program_desc = "-"

            if not pos.kpss_required:
                kpss_desc = "KPSS Aranmıyor (Sınavsız)"
            elif pos.kpss_year and pos.kpss_type:
                kpss_desc = f"{pos.kpss_year} {pos.kpss_type} (Gerekli)"
            elif pos.kpss_type:
                kpss_desc = f"{pos.kpss_type} (Gerekli)"
            elif pos.kpss_year:
                kpss_desc = f"{pos.kpss_year} (Gerekli)"
            else:
                kpss_desc = "Belirtilmemiş"

            quota_desc = str(pos.quota if pos.quota is not None else "-")
            no_higher_desc = "Var" if pos.prohibit_higher_education else "Yok"

            print(f"| {idx:02d} | {pos_code} | {unvan} | {edu_level} | {program_desc} | {kpss_desc} | {quota_desc} | {no_higher_desc} |")
        return 0

    else:
        print(f"HATA: Geçersiz mod '{mode}'. Geçerli modlar: liste, altilanlar, onizleme", file=sys.stderr)
        return 1


def run_import_real(
    altilanlar_path: str,
    db_path: str,
    liste_path: str | None = None,
    onizleme_path: str | None = None,
    ilan_guid: str | None = None,
    write: bool = False,
) -> int:
    """Import real Kariyer Kapısı feed files into a designated test database, strictly refusing production DB writes."""
    target_path = Path(db_path).resolve()
    configured_prod = Path(KAMUDAN_DB).resolve()

    if target_path == configured_prod:
        print(
            f"HATA: Belirtilen hedef veritabanı yolu ({target_path}), sistemde ayarlı KAMUDAN_DB ({configured_prod}) ile aynıdır!\n"
            "Üretim veritabanı koruması devrede: Ayarlı üretim veritabanına doğrudan gerçek veri içe aktarılamaz.\n"
            "Lütfen yalnızca farklı bir veritabanı dosyası belirtin (örn: --db data/test_real.sqlite3).",
            file=sys.stderr,
        )
        return 1

    altilanlar_p = Path(altilanlar_path)
    if not altilanlar_p.exists():
        print(f"HATA: Alt ilanlar dosyası bulunamadı: {altilanlar_path}", file=sys.stderr)
        return 1

    import json
    import re
    from kamudan.repositories.qualification_repository import normalize_tr
    from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter

    with open(altilanlar_p, "r", encoding="utf-8-sig") as f:
        positions_data = json.load(f)

    list_item = None
    if liste_path:
        liste_p = Path(liste_path)
        if not liste_p.exists():
            print(f"HATA: Liste dosyası bulunamadı: {liste_path}", file=sys.stderr)
            return 1
        with open(liste_p, "r", encoding="utf-8-sig") as f:
            liste_raw = json.load(f)
        temp_adapter = KariyerKapisiAdapter()
        all_listings = temp_adapter.parse_list(liste_raw)

        if ilan_guid:
            selected = next((it for it in all_listings if it["guid"] == ilan_guid.strip()), None)
            if not selected:
                print(f"HATA: Belirtilen --ilan-guid ('{ilan_guid}') liste dosyasında bulunamadı.", file=sys.stderr)
                print("Liste dosyasındaki mevcut ilanlar:", file=sys.stderr)
                for it in all_listings[:10]:
                    print(f"  - {it['guid']} | {it['kurum_adi']} | {it['ilan_baslik']}", file=sys.stderr)
                if len(all_listings) > 10:
                    print(f"  ... ve {len(all_listings)-10} ilan daha.", file=sys.stderr)
                return 1
            list_item = selected["raw"]
        else:
            # Check institution match against positions_data content / cities
            cities = set()
            for p in positions_data:
                for k in p.get("kontenjanList") or []:
                    il_str = k.get("il") or ""
                    city_main = il_str.split("/")[0].strip()
                    if city_main:
                        cities.add(normalize_tr(city_main))

            matched_candidates = []
            for it in all_listings:
                k_norm = normalize_tr(it["kurum_adi"])
                if any(c in k_norm for c in cities if len(c) >= 3):
                    matched_candidates.append(it)

            if len(matched_candidates) == 1:
                list_item = matched_candidates[0]["raw"]
            elif len(all_listings) == 1:
                list_item = all_listings[0]["raw"]
            else:
                if len(matched_candidates) > 1:
                    print(
                        f"HATA: Liste dosyasında alt ilanlarla eşleşen birden fazla kurum bulundu ({len(matched_candidates)} adet). "
                        "Lütfen --ilan-guid parametresi ile belirli bir ilan seçin.",
                        file=sys.stderr,
                    )
                    print("Eşleşen adaylar:", file=sys.stderr)
                    for c in matched_candidates:
                        print(f"  - {c['guid']} | {c['kurum_adi']} | {c['ilan_baslik']}", file=sys.stderr)
                else:
                    print(
                        "HATA: Liste dosyasında alt ilanlarla eşleşen bir kurum bulunamadı. "
                        "Lütfen --ilan-guid parametresi ile hedef ilanı belirtin.",
                        file=sys.stderr,
                    )
                    print("Liste dosyasındaki mevcut adaylar:", file=sys.stderr)
                    for it in all_listings[:10]:
                        print(f"  - {it['guid']} | {it['kurum_adi']} | {it['ilan_baslik']}", file=sys.stderr)
                    if len(all_listings) > 10:
                        print(f"  ... ve {len(all_listings)-10} ilan daha.", file=sys.stderr)
                return 1

    preview_data = None
    if onizleme_path:
        onizleme_p = Path(onizleme_path)
        if onizleme_p.exists():
            with open(onizleme_p, "r", encoding="utf-8-sig") as f:
                preview_data = json.load(f)

    if write:
        target_path.parent.mkdir(parents=True, exist_ok=True)
        init_db(str(target_path))
        q_repo = QualificationRepository(str(target_path))
        if q_repo.count() == 0:
            from kamudan.services.qualification_service import QualificationService
            service = QualificationService(repo=q_repo)
            service.import_all()
    else:
        q_repo = QualificationRepository()

    fallback_id = ilan_guid.strip() if ilan_guid else "KK-REAL-DUZCE"
    adapter = KariyerKapisiAdapter(qualification_repo=q_repo)
    job, positions = adapter.adapt_real_job(
        list_item=list_item,
        positions_data=positions_data,
        preview_data=preview_data,
        fallback_job_id=fallback_id,
    )

    if not write:
        print(f"\n[DRY-RUN] Gerçek veri okundu: {len(positions)} pozisyon ayrıştırıldı.")
        print(f"  - İlan ID:     {job.source_job_id}")
        print(f"  - Kurum:       {job.institution}")
        print(f"  - Başlık:      {job.title}")
        print(f"  - Başlangıç:   {job.application_start or 'belirtilmemiş'}")
        print(f"  - Bitiş:       {job.application_end or 'belirtilmemiş'}")
        print(f"  - Hedef DB:    {db_path}")
        print("  NOT: --write parametresi verilmediği için veritabanına yazılmadı.")
        return 0

    j_repo = JobRepository(str(target_path))
    result = j_repo.upsert_job_detailed(job, positions)
    saved_job = result.job
    print(f"\n[{_format_upsert_status(result)}] {len(positions)} pozisyon '{db_path}' veritabanında işlendi.")
    print(f"  - İlan ID:      {saved_job.source_job_id} (DB ID: {saved_job.id})")
    print(f"  - Kurum:        {saved_job.institution}")
    print(f"  - Başlık:       {saved_job.title}")
    print(f"  - Son Başvuru:  {saved_job.application_end or 'belirtilmemiş'}")
    print(f"  - {_format_position_summary(result)}")
    return 0


def get_job_short_name(job: Job) -> str:
    """Return concise institutional short name for table outputs."""
    inst = (job.institution or job.title or "İlan").strip()
    if "İstanbul Teknik" in inst or "İTÜ" in inst:
        return "İTÜ"
    if "Doğu Marmara" in inst or "MARKA" in inst:
        return "MARKA"
    if "Düzce" in inst:
        return "Düzce Ünv."
    return inst


def format_explain_reason(res) -> str:
    """Produce a concise, single-line explanation for CLI explain output."""
    from kamudan.models import MatchingStatus

    if res.is_general_quota_disallowed:
        return "Genel ilan tercihi: gizli"
    if res.status == MatchingStatus.ESLESIYOR:
        prog_match = next((n for n in res.evidence_notes if n.startswith("program adı eşleşti: ")), None)
        if prog_match:
            return f"Profil bilgilerinize göre eşleşiyor ({prog_match})"
        return "Profil bilgilerinize göre eşleşiyor."
    if res.status == MatchingStatus.UYUMSUZ:
        reasons = []
        if "no_higher_education" in res.conflicted_fields:
            reasons.append("Yükseköğretim mezunu olmama şartı karşılanmıyor")
        if "education_level" in res.conflicted_fields:
            reasons.append("Eğitim düzeyi uyumsuz")
        if "education" in res.conflicted_fields:
            if any("Düz lise mezuniyeti alan/dal şartını karşılamamaktadır" in n for n in res.evidence_notes):
                reasons.append("Düz lise mezuniyeti alan/dal şartını karşılamamaktadır")
            elif any("Bölümünüz ilandaki program listesinde yok" in n for n in res.evidence_notes):
                reasons.append("Bölümünüz ilandaki program listesinde yok")
            else:
                reasons.append("Öğrenim şartı / nitelik kodu uyuşmuyor")
        if "kpss" in res.conflicted_fields:
            kpss_note = next((n for n in res.evidence_notes if "istiyor, kaydınız" in n), None)
            if kpss_note:
                reasons.append(f"KPSS yıl/tür uymuyor: {kpss_note.rstrip('.')}")
            else:
                reasons.append("KPSS yıl veya puan türü uyuşmuyor")
        if "kpss_score" in res.conflicted_fields:
            reasons.append("KPSS puanınız ilanın aradığı en az puanın altında")
        if "city" in res.conflicted_fields:
            reasons.append("Şehir tercihleriniz dışındadır")
        if "allow_general" in res.conflicted_fields:
            reasons.append("Genel ilan tercihi: gizli")
        return ", ".join(reasons) if reasons else "Şartlar uyuşmuyor"
    if res.status in (MatchingStatus.BELIRSIZ, MatchingStatus.INCELEME_GEREKLI):
        reasons = []
        if "education" in res.unverified_fields or "education_code" in res.unverified_fields:
            reasons.append("Öğrenim şartı ilandaki program listesiyle doğrulanamadı")
        if "education_level" in res.unverified_fields:
            reasons.append("Eğitim düzeyi farkı")
        if "kpss" in res.unverified_fields:
            reasons.append("KPSS kaydı eksik veya puan türü belirsiz")
        if "kpss_score" in res.unverified_fields:
            reasons.append("KPSS puanı girilmemiş")
        if "city" in res.unverified_fields:
            reasons.append("İl bilgisi belirsiz")
        return ", ".join(reasons) if reasons else "Belirsiz şartlar var"
    return "İnceleme gerekli"


def run_explain(
    db_path: str | None = None,
    telegram_id: int | None = None,
    seviye: str | None = None,
    program: str | None = None,
    kpss_list: list[str] | None = None,
    genel: str | None = None,
) -> int:
    """Evaluate all positions in the database against a user profile (strictly read-only)."""
    import sqlite3
    import re
    from kamudan.matching import MatchingEngine

    def clean_display_title(title: str | None) -> str:
        if not title:
            return ""
        return re.sub(r"^\d+\s*[-–]\s*", "", title)
    from kamudan.models import (
        Profile,
        UserCity,
        UserKPSS,
        UserProgram,
        UserQualificationCode,
    )
    from kamudan.repositories.user_repository import UserRepository

    target_path = Path(db_path).resolve() if db_path else Path(KAMUDAN_DB).resolve()
    if not target_path.exists():
        print(f"HATA: Veritabanı dosyası bulunamadı: {target_path}", file=sys.stderr)
        return 1

    # Strictly read-only connection to check schema v5 and never run migrations
    try:
        conn = sqlite3.connect(f"file:{target_path.as_posix()}?mode=ro", uri=True)
    except Exception:
        conn = sqlite3.connect(str(target_path))

    try:
        cur = conn.cursor()
        cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name='schema_migrations'")
        if not cur.fetchone():
            print("HATA: Veritabanı şeması bulunamadı (şema v5 değil).", file=sys.stderr)
            return 1

        cur.execute("SELECT MAX(version) FROM schema_migrations")
        ver_row = cur.fetchone()
        version = ver_row[0] if ver_row else None
        if version != 5:
            print(f"HATA: Veritabanı şema sürümü v5 değil (mevcut: v{version if version is not None else 'yok'}).", file=sys.stderr)
            return 1
    finally:
        conn.close()

    # Determine profile: in-memory temporary profile if any override flag is given
    has_flags = any([seviye is not None, program is not None, kpss_list is not None, genel is not None])
    uid = telegram_id or 1

    if has_flags or not telegram_id:
        level = seviye or "lisans"
        if level == "yukseklisans":
            level = "yuksek_lisans"
        allow_gen = (genel != "hayir")

        programs = [UserProgram(user_id=uid, program_name=program)] if program else []
        q_repo = QualificationRepository(str(target_path))
        user_codes = []
        if program:
            try:
                found = q_repo.find_codes_by_program(program, level=level)
                for c in found:
                    user_codes.append(UserQualificationCode(user_id=uid, code=c.code, source_type="program"))
            except Exception:
                pass

        if allow_gen:
            if level == "ortaogretim":
                user_codes.append(UserQualificationCode(user_id=uid, code="2001", source_type="general"))
            elif level == "onlisans":
                user_codes.append(UserQualificationCode(user_id=uid, code="3001", source_type="general"))
            elif level == "lisans":
                user_codes.append(UserQualificationCode(user_id=uid, code="4001", source_type="general"))

        high_school_type = None
        if level == "ortaogretim":
            if not program or "duz" in program.lower() or "lise" in program.lower():
                high_school_type = "duz"
            else:
                high_school_type = "meslek"

        kpss_records = []
        if kpss_list:
            for k_entry in kpss_list:
                parts = k_entry.split(":")
                year = int(parts[0]) if parts[0].isdigit() else 2024
                k_type = parts[1].strip() if len(parts) > 1 and parts[1].strip() else None
                score = float(parts[2].strip().replace(",", ".")) if len(parts) > 2 and parts[2].strip() else None
                kpss_records.append(UserKPSS(user_id=uid, kpss_year=year, kpss_type=k_type, kpss_score=score))

        profile = Profile(
            user_id=uid,
            education_level=level,
            high_school_type=high_school_type,
            programs=programs,
            qualification_codes=user_codes,
            kpss_records=kpss_records,
            cities=[UserCity(user_id=uid, city_name="TÜMÜ", is_all=True)],
            allow_general=allow_gen,
        )
    else:
        u_repo = UserRepository(str(target_path))
        profile = u_repo.get_profile(telegram_id)
        if not profile:
            print(f"HATA: Telegram ID {telegram_id} için kayıtlı profil bulunamadı.", file=sys.stderr)
            return 1

    j_repo = JobRepository(str(target_path))
    jobs = j_repo.list_all_jobs(include_quarantined=False)

    engine = MatchingEngine()
    rows = []

    for job in jobs:
        short_inst = get_job_short_name(job)
        for pos in job.positions:
            res = engine.match(profile, pos)
            display_title = clean_display_title(pos.advertisement_title or pos.title)
            status_text = "GİZLİ" if res.is_general_quota_disallowed else res.status.value
            reason_text = format_explain_reason(res)
            rows.append((short_inst, display_title, status_text, reason_text))

    if not rows:
        print("Değerlendirilecek pozisyon bulunamadı.")
        return 0

    col1_w = max(len("İlan Kısa Adı"), max(len(r[0]) for r in rows))
    col2_w = max(len("Pozisyon Başlığı"), max(len(r[1]) for r in rows))
    col3_w = max(len("Durum"), max(len(r[2]) for r in rows))
    col4_w = max(len("Gerekçe"), max(len(r[3]) for r in rows))

    header = f"{'İlan Kısa Adı'.ljust(col1_w)} | {'Pozisyon Başlığı'.ljust(col2_w)} | {'Durum'.ljust(col3_w)} | {'Gerekçe'.ljust(col4_w)}"
    sep = f"{'-' * col1_w}-+-{'-' * col2_w}-+-{'-' * col3_w}-+-{'-' * col4_w}"

    print(header)
    print(sep)
    for r in rows:
        print(f"{r[0].ljust(col1_w)} | {r[1].ljust(col2_w)} | {r[2].ljust(col3_w)} | {r[3].ljust(col4_w)}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
