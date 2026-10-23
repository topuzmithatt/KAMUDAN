"""Tests for qualification data importing and verification against real CSVs."""

from __future__ import annotations

from pathlib import Path
import pytest

from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.services.qualification_service import QualificationService


def test_import_all_qualifications(test_db: Path):
    """Test importing all three CSV files into SQLite database."""
    repo = QualificationRepository(test_db)
    service = QualificationService(repo=repo)

    results = service.import_all(source_version="t1d03072026")

    # Verify exact row counts matching specification
    assert results["ortaogretim"] == 158
    assert results["onlisans"] == 316
    assert results["lisans"] == 524
    assert results["total"] == 998

    # Verify counts in database
    assert repo.count("ortaogretim") == 158
    assert repo.count("onlisans") == 316
    assert repo.count("lisans") == 524
    assert repo.count() == 998

    # Verify specific real qualification codes and raw condition text
    # 1. 2001 (Ortaöğretim genel)
    q2001 = repo.find_by_code("2001")
    assert len(q2001) >= 1
    assert "herhangi bir alanından mezun olmak" in q2001[0].education_condition_raw

    # 2. 3249 (Bilgisayar Programcılığı ön lisans)
    q3249 = repo.find_by_code("3249")
    assert len(q3249) >= 1
    assert any("Bilgisayar Programcılığı" in p for p in q3249[0].program_names_derived)

    # 3. 4531 (Bilgisayar Mühendisliği lisans)
    q4531 = repo.find_by_code("4531")
    assert len(q4531) >= 1
    assert any("Bilgisayar Mühendisliği" in p for p in q4531[0].program_names_derived)

    # 4. Search vocational branch
    voc_results = repo.search_vocational_field("Bilişim")
    assert len(voc_results) >= 1
    assert any(q.code == "2011" for q in voc_results)
