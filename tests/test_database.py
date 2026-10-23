"""Tests for database connections and idempotent migrations."""

from __future__ import annotations

from pathlib import Path
import sqlite3
import pytest

from kamudan.database import get_db_connection, init_db


def test_init_db_is_idempotent(temp_db_path: Path):
    """Calling init_db multiple times must not raise errors or duplicate tables."""
    init_db(temp_db_path)
    # Second execution must succeed idempotently
    init_db(temp_db_path)

    with get_db_connection(temp_db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {row["name"] for row in cursor.fetchall()}

        expected_tables = {
            "schema_migrations",
            "users",
            "user_profiles",
            "user_programs",
            "user_cities",
            "user_qualification_codes",
            "qualification_sources",
            "qualifications",
            "jobs",
            "job_positions",
            "job_position_qualifications",
        }
        assert expected_tables.issubset(tables)

        cursor.execute("SELECT version, name FROM schema_migrations WHERE version = 1")
        mig = cursor.fetchone()
        assert mig is not None
        assert mig["name"] == "v1_initial_schema"


def test_foreign_keys_enforced(test_db: Path):
    """Foreign key constraints must be active and enforced."""
    with get_db_connection(test_db) as conn:
        cursor = conn.cursor()
        # Inserting a profile for a non-existent user must raise IntegrityError
        with pytest.raises(sqlite3.IntegrityError):
            cursor.execute(
                """
                INSERT INTO user_profiles (
                    user_id, education_level, created_at, updated_at
                ) VALUES (999999999, 'lisans', '2026-01-01', '2026-01-01')
                """
            )
