"""Lightweight command-line interface for database inspection and imports."""

from __future__ import annotations

import argparse
import sys
from typing import Sequence

from kamudan.config import KAMUDAN_DB, QUALIFICATION_SOURCE_VERSION
from kamudan.database import init_db
from kamudan.logging_config import setup_logging
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository


def show_db_status(db_path: str | None = None) -> None:
    """Display read-only summary of the current database state."""
    init_db(db_path)
    q_repo = QualificationRepository(db_path)
    j_repo = JobRepository(db_path)

    print("=== KAMUDAN DB Durumu ===")
    print(f"Veritabanı Yolu: {db_path or KAMUDAN_DB}")
    print(f"Toplam Nitelik Kodu: {q_repo.count()}")
    print(f"  - Ortaöğretim: {q_repo.count('ortaogretim')}")
    print(f"  - Ön lisans:   {q_repo.count('onlisans')}")
    print(f"  - Lisans:      {q_repo.count('lisans')}")
    print(f"Toplam Aktif İlan: {j_repo.count_jobs(active_only=True)}")
    print(f"Toplam Kayıtlı İlan: {j_repo.count_jobs(active_only=False)}")


def main(argv: Sequence[str] | None = None) -> int:
    """CLI entrypoint."""
    setup_logging()
    parser = argparse.ArgumentParser(
        prog="kamudan-cli",
        description="KAMUDAN Telegram Bot Veritabanı ve Yönetim Aracı",
    )
    subparsers = parser.add_subparsers(dest="command", help="Komutlar")

    # status command (read-only by default)
    subparsers.add_parser("status", help="Veritabanı durumunu ve sayaçları gösterir (Salt okunur)")

    # import-qualifications command (explicit write)
    subparsers.add_parser("import-qualifications", help="Nitelik kodları CSV dosyalarını içe aktarır")

    # import-jobs command (explicit write)
    import_jobs_parser = subparsers.add_parser("import-jobs", help="İlan JSON dosyasını içe aktarır")
    import_jobs_parser.add_argument("file", help="İlan JSON dosya yolu")

    args = parser.parse_args(argv)

    if args.command == "status" or not args.command:
        show_db_status()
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

    return 0


if __name__ == "__main__":
    sys.exit(main())
