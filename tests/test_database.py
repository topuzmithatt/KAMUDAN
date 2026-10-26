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


def test_migration_v5_upgrades_v4_database_without_data_loss(temp_db_path: Path):
    """Migration v5 must upgrade a v4 database to v5, adding columns to jobs without losing data."""
    # 1. Setup a clean v4 database manually
    with sqlite3.connect(str(temp_db_path)) as conn:
        conn.execute(
            """
            CREATE TABLE schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL,
                name TEXT NOT NULL
            );
            """
        )
        conn.executemany(
            "INSERT INTO schema_migrations (version, applied_at, name) VALUES (?, datetime('now'), ?);",
            [
                (1, "v1_initial_schema"),
                (2, "v2_program_id_link"),
                (3, "v3_multi_user_kpss"),
                (4, "v4_advertisement_title"),
            ],
        )
        # v4 jobs table definition (does not have ilan_no, ilan_turu, birim_adi, edevlet_url, apply_url)
        conn.execute(
            """
            CREATE TABLE jobs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                source_job_id TEXT UNIQUE NOT NULL,
                title TEXT NOT NULL,
                institution TEXT NOT NULL,
                application_start TEXT,
                application_end TEXT,
                link TEXT,
                source_hash TEXT NOT NULL,
                raw_data TEXT NOT NULL,
                is_quarantined INTEGER NOT NULL DEFAULT 0,
                quarantine_reason TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        # Insert test job under v4 schema
        conn.execute(
            """
            INSERT INTO jobs (
                source_job_id, title, institution, application_start, application_end,
                link, source_hash, raw_data, is_quarantined, quarantine_reason, created_at, updated_at
            ) VALUES (
                'V4-JOB-001', 'Örnek v4 İlanı', 'Adalet Bakanlığı', '2026-10-01', '2026-10-31',
                'https://kariyerkapisi.gov.tr', 'hash123', '{"data": "v4"}', 0, NULL, '2026-10-01', '2026-10-01'
            )
            """
        )
        conn.commit()

    # 2. Run init_db to execute migration v5
    init_db(temp_db_path)

    # 3. Verify schema version and added columns
    with get_db_connection(temp_db_path) as conn:
        cur = conn.cursor()
        cur.execute("SELECT MAX(version) FROM schema_migrations")
        assert cur.fetchone()[0] == 5

        cur.execute("SELECT name FROM schema_migrations WHERE version = 5")
        assert cur.fetchone()["name"] == "v5_job_meta_and_links"

        cur.execute("PRAGMA table_info(jobs)")
        cols = {row["name"] for row in cur.fetchall()}
        expected_cols = {"ilan_no", "ilan_turu", "birim_adi", "edevlet_url", "apply_url"}
        assert expected_cols.issubset(cols)

        # 4. Verify original record was preserved without data loss and has NULL in new columns
        cur.execute("SELECT * FROM jobs WHERE source_job_id = 'V4-JOB-001'")
        job_row = cur.fetchone()
        assert job_row is not None
        assert job_row["title"] == "Örnek v4 İlanı"
        assert job_row["institution"] == "Adalet Bakanlığı"
        assert job_row["source_hash"] == "hash123"
        assert job_row["ilan_no"] is None
        assert job_row["ilan_turu"] is None
        assert job_row["birim_adi"] is None
        assert job_row["edevlet_url"] is None
        assert job_row["apply_url"] is None

    # 5. Idempotency: re-running init_db must not fail
    init_db(temp_db_path)
    with get_db_connection(temp_db_path) as conn:
        cur = conn.cursor()
        cur.execute("SELECT COUNT(*) FROM schema_migrations WHERE version = 5")
        assert cur.fetchone()[0] == 1
