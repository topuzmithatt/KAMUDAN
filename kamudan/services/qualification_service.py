"""Service to parse and import official qualification CSV files into database."""

from __future__ import annotations

import csv
import logging
from pathlib import Path

from kamudan.config import DATA_DIR, QUALIFICATION_SOURCE_VERSION
from kamudan.models import Qualification
from kamudan.repositories.qualification_repository import QualificationRepository

logger = logging.getLogger(__name__)


class QualificationService:
    """Service to coordinate qualification data imports and lookups."""

    def __init__(
        self,
        repo: QualificationRepository | None = None,
        data_dir: Path | None = None,
    ) -> None:
        self.data_dir = data_dir or DATA_DIR
        self.repo = repo or QualificationRepository()

    def import_ortaogretim(self, source_version: str = QUALIFICATION_SOURCE_VERSION) -> int:
        """Import nitelik_ortaogretim.csv into qualifications table."""
        file_path = self.data_dir / "nitelik_ortaogretim.csv"
        if not file_path.exists():
            raise FileNotFoundError(f"Ortaöğretim CSV bulunamadı: {file_path}")

        records: list[Qualification] = []
        with open(file_path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                code = row.get("nitelik_kodu", "").strip()
                cond_raw = row.get("ogrenim_kosulu_ham", "").strip()
                alan_kodu = row.get("alan_kodu", "").strip() or None
                dal_no = row.get("dal_no", "").strip() or None
                alan_dal_adi = row.get("alan_dal_adi", "").strip() or None

                records.append(
                    Qualification(
                        level="ortaogretim",
                        code=code,
                        education_condition_raw=cond_raw,
                        field_code=alan_kodu,
                        branch_no=dal_no,
                        field_branch_name=alan_dal_adi,
                        source_version=source_version,
                    )
                )

        return self.repo.add_qualifications(records, source_version, clear_existing_version=False)

    def import_onlisans(self, source_version: str = QUALIFICATION_SOURCE_VERSION) -> int:
        """Import nitelik_onlisans.csv into qualifications table."""
        file_path = self.data_dir / "nitelik_onlisans.csv"
        if not file_path.exists():
            raise FileNotFoundError(f"Ön lisans CSV bulunamadı: {file_path}")

        records: list[Qualification] = []
        with open(file_path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                code = row.get("nitelik_kodu", "").strip()
                cond_raw = row.get("ogrenim_kosulu_ham", "").strip()
                alan_kodlari_raw = row.get("mezuniyet_alan_kodlari", "").strip()
                grad_codes = [c.strip() for c in alan_kodlari_raw.split(";") if c.strip()]
                progs_raw = row.get("program_adlari_turetilmis", "").strip()
                progs = [p.strip() for p in progs_raw.split("|") if p.strip()]

                records.append(
                    Qualification(
                        level="onlisans",
                        code=code,
                        education_condition_raw=cond_raw,
                        graduate_field_codes=grad_codes,
                        program_names_derived=progs,
                        source_version=source_version,
                    )
                )

        return self.repo.add_qualifications(records, source_version, clear_existing_version=False)

    def import_lisans(self, source_version: str = QUALIFICATION_SOURCE_VERSION) -> int:
        """Import nitelik_lisans.csv into qualifications table."""
        file_path = self.data_dir / "nitelik_lisans.csv"
        if not file_path.exists():
            raise FileNotFoundError(f"Lisans CSV bulunamadı: {file_path}")

        records: list[Qualification] = []
        with open(file_path, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f)
            for row in reader:
                code = row.get("nitelik_kodu", "").strip()
                cond_raw = row.get("ogrenim_kosulu_ham", "").strip()
                alan_kodlari_raw = row.get("mezuniyet_alan_kodlari", "").strip()
                grad_codes = [c.strip() for c in alan_kodlari_raw.split(";") if c.strip()]
                progs_raw = row.get("program_adlari_turetilmis", "").strip()
                progs = [p.strip() for p in progs_raw.split("|") if p.strip()]

                records.append(
                    Qualification(
                        level="lisans",
                        code=code,
                        education_condition_raw=cond_raw,
                        graduate_field_codes=grad_codes,
                        program_names_derived=progs,
                        source_version=source_version,
                    )
                )

        return self.repo.add_qualifications(records, source_version, clear_existing_version=False)

    def import_all(self, source_version: str = QUALIFICATION_SOURCE_VERSION) -> dict[str, int]:
        """Import all three qualification CSVs into the database."""
        # Record source version and clear existing records for this version once before batch
        with self.repo.get_connection() if hasattr(self.repo, "get_connection") else self._clear_version(source_version):
            pass

        count_orta = self.import_ortaogretim(source_version)
        count_onlisans = self.import_onlisans(source_version)
        count_lisans = self.import_lisans(source_version)

        return {
            "ortaogretim": count_orta,
            "onlisans": count_onlisans,
            "lisans": count_lisans,
            "total": count_orta + count_onlisans + count_lisans,
        }

    def _clear_version(self, source_version: str):
        from kamudan.database import get_db_connection
        with get_db_connection(self.repo.db_path) as conn:
            conn.execute("DELETE FROM qualifications WHERE source_version = ?", (source_version,))
        class _DummyCtx:
            def __enter__(self): return self
            def __exit__(self, *args): pass
        return _DummyCtx()
