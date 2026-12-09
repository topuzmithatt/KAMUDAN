"""Shared pytest fixtures."""

from __future__ import annotations

import os
from pathlib import Path
import pytest

from kamudan.database import init_db
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.repositories.user_repository import UserRepository

# Safety: tests must NEVER touch the production Supabase database.
os.environ.pop("DATABASE_URL", None)


@pytest.fixture(autouse=True)
def _isolate_from_production_postgres(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    yield


@pytest.fixture
def temp_db_path(tmp_path: Path) -> Path:
    """Provide a unique temporary SQLite database path for isolated testing."""
    db_file = tmp_path / "test_kamudan.sqlite3"
    return db_file


@pytest.fixture
def test_db(temp_db_path: Path) -> Path:
    """Initialize a fresh SQLite database and return its path."""
    init_db(temp_db_path)
    return temp_db_path


@pytest.fixture
def user_repo(test_db: Path) -> UserRepository:
    """Provide an isolated UserRepository instance."""
    return UserRepository(test_db)


@pytest.fixture
def qualification_repo(test_db: Path) -> QualificationRepository:
    """Provide an isolated QualificationRepository instance."""
    return QualificationRepository(test_db)


@pytest.fixture
def job_repo(test_db: Path) -> JobRepository:
    """Provide an isolated JobRepository instance."""
    return JobRepository(test_db)
