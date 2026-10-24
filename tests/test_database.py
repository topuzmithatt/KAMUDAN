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
            "user_kpss",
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


def test_schema_has_program_id_and_no_qualification_code_in_programs(test_db: Path):
    """Verify that user_programs has no qualification_code and user_qualification_codes has program_id."""
    with get_db_connection(test_db) as conn:
        cursor = conn.cursor()
        cursor.execute("PRAGMA table_info(user_programs)")
        prog_cols = {col["name"] for col in cursor.fetchall()}
        assert "qualification_code" not in prog_cols
        assert "program_name" in prog_cols

        cursor.execute("PRAGMA table_info(user_qualification_codes)")
        qual_cols = {col["name"] for col in cursor.fetchall()}
        assert "program_id" in qual_cols
        assert "code" in qual_cols


def test_migration_v3_creates_user_kpss_and_migrates_legacy_data(temp_db_path: Path):
    """Migration v3 must idempotently create user_kpss and migrate user_profiles kpss_year/kpss_score with kpss_type=NULL."""
    # 1. Initialize DB fresh
    init_db(temp_db_path)

    # 2. Insert test user and profile with legacy kpss_year/kpss_score directly
    with get_db_connection(temp_db_path) as conn:
        conn.execute(
            """
            INSERT INTO users (telegram_id, username, created_at, updated_at)
            VALUES (12345, 'kpss_test', datetime('now'), datetime('now'))
            """
        )
        conn.execute(
            """
            INSERT INTO user_profiles (user_id, education_level, kpss_year, kpss_score, created_at, updated_at)
            VALUES (12345, 'lisans', 2024, 86.25, datetime('now'), datetime('now'))
            """
        )
        # Clear user_kpss table to simulate an existing legacy database before migration v3
        conn.execute("DELETE FROM user_kpss WHERE user_id = 12345")
        # Clear migration v3 entry if present
        conn.execute("DELETE FROM schema_migrations WHERE version = 3")
        conn.commit()

    # 3. Re-run init_db to execute migration v3
    init_db(temp_db_path)

    # 4. Verify migrated record
    with get_db_connection(temp_db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT user_id, kpss_year, kpss_type, kpss_score FROM user_kpss WHERE user_id = 12345")
        rows = cursor.fetchall()
        assert len(rows) == 1
        migrated = rows[0]
        assert migrated["user_id"] == 12345
        assert migrated["kpss_year"] == 2024
        assert migrated["kpss_type"] is None  # kpss_type must be NULL because legacy data didn't have type!
        assert migrated["kpss_score"] == 86.25

    # 5. Re-run again to test idempotency
    init_db(temp_db_path)
    with get_db_connection(temp_db_path) as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT COUNT(*) as cnt FROM user_kpss WHERE user_id = 12345")
        assert cursor.fetchone()["cnt"] == 1
