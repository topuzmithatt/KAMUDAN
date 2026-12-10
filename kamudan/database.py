"""SQLite database connection management and idempotent migrations."""

from __future__ import annotations

from contextlib import contextmanager
import logging
from pathlib import Path
import sqlite3
from typing import Generator

from kamudan.config import KAMUDAN_DB, resolve_db_path

logger = logging.getLogger(__name__)

MIGRATION_V1_SQL = """
-- Users table
CREATE TABLE IF NOT EXISTS users (
    telegram_id INTEGER PRIMARY KEY,
    username TEXT,
    first_name TEXT,
    last_name TEXT,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- User Profiles table
CREATE TABLE IF NOT EXISTS user_profiles (
    user_id INTEGER PRIMARY KEY REFERENCES users(telegram_id) ON DELETE CASCADE,
    education_level TEXT NOT NULL,
    high_school_type TEXT,
    kpss_year INTEGER,
    kpss_score REAL,
    allow_general INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

-- User KPSS exam records (many-to-one)
CREATE TABLE IF NOT EXISTS user_kpss (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
    kpss_year INTEGER NOT NULL,
    kpss_type TEXT,
    kpss_score REAL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

-- User degree programs (many-to-one)
CREATE TABLE IF NOT EXISTS user_programs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
    program_name TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'confirmed'
);

-- User city preferences (many-to-one)
CREATE TABLE IF NOT EXISTS user_cities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
    city_name TEXT NOT NULL,
    is_all INTEGER NOT NULL DEFAULT 0
);

-- User qualification codes (many-to-one, optionally tied to a specific program_id)
CREATE TABLE IF NOT EXISTS user_qualification_codes (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
    code TEXT NOT NULL,
    source_type TEXT NOT NULL,
    program_id INTEGER REFERENCES user_programs(id) ON DELETE CASCADE
);

-- Qualification import sources metadata
CREATE TABLE IF NOT EXISTS qualification_sources (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    source_version TEXT UNIQUE NOT NULL,
    imported_at TEXT NOT NULL
);

-- Official Qualification codes dictionary
CREATE TABLE IF NOT EXISTS qualifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    level TEXT NOT NULL,
    code TEXT NOT NULL,
    education_condition_raw TEXT NOT NULL,
    field_code TEXT,
    branch_no TEXT,
    field_branch_name TEXT,
    program_names_derived TEXT,
    graduate_field_codes TEXT,
    source_version TEXT NOT NULL
);

-- Job Advertisements
CREATE TABLE IF NOT EXISTS jobs (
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
    updated_at TEXT NOT NULL,
    ilan_no TEXT,
    ilan_turu TEXT,
    birim_adi TEXT,
    edevlet_url TEXT,
    apply_url TEXT
);

-- Job Sub-Positions / Quotas
CREATE TABLE IF NOT EXISTS job_positions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id INTEGER NOT NULL REFERENCES jobs(id) ON DELETE CASCADE,
    source_position_id TEXT,
    title TEXT NOT NULL,
    education_level TEXT,
    education_condition_tree TEXT,
    kpss_type TEXT,
    kpss_min_score REAL,
    kpss_year INTEGER,
    quota INTEGER,
    city TEXT,
    general_conditions TEXT,
    field_statuses TEXT NOT NULL,
    source_evidences TEXT NOT NULL,
    advertisement_title TEXT
);

-- Job Position Qualification Codes
CREATE TABLE IF NOT EXISTS job_position_qualifications (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    position_id INTEGER NOT NULL REFERENCES job_positions(id) ON DELETE CASCADE,
    code TEXT NOT NULL
);

-- Indexes for performance
CREATE INDEX IF NOT EXISTS idx_users_active ON users(is_active);
CREATE INDEX IF NOT EXISTS idx_user_kpss_user ON user_kpss(user_id);
CREATE INDEX IF NOT EXISTS idx_user_programs_user ON user_programs(user_id);
CREATE INDEX IF NOT EXISTS idx_user_cities_user ON user_cities(user_id);
CREATE INDEX IF NOT EXISTS idx_user_qual_user ON user_qualification_codes(user_id);
CREATE INDEX IF NOT EXISTS idx_qualifications_code ON qualifications(code);
CREATE INDEX IF NOT EXISTS idx_qualifications_level ON qualifications(level);
CREATE INDEX IF NOT EXISTS idx_qualifications_field_branch ON qualifications(field_branch_name);
CREATE INDEX IF NOT EXISTS idx_jobs_source_id ON jobs(source_job_id);
CREATE INDEX IF NOT EXISTS idx_jobs_app_end ON jobs(application_end);
CREATE INDEX IF NOT EXISTS idx_job_positions_job_id ON job_positions(job_id);
CREATE INDEX IF NOT EXISTS idx_job_pos_qual_code ON job_position_qualifications(code);
"""


import threading

_PG_THREAD_LOCAL = threading.local()


def get_pooled_pg_connection(db_url: str):
    """Return a warm thread-local psycopg connection (reconnecting if closed/broken or URL changed)."""
    import psycopg
    from psycopg.rows import dict_row

    conn = getattr(_PG_THREAD_LOCAL, "conn", None)
    cached_url = getattr(_PG_THREAD_LOCAL, "url", None)
    if conn is not None and cached_url == db_url and not conn.closed and not conn.broken:
        return conn
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass
    conn = psycopg.connect(db_url, row_factory=dict_row, prepare_threshold=None)
    _PG_THREAD_LOCAL.conn = conn
    _PG_THREAD_LOCAL.url = db_url
    return conn


def discard_pooled_pg_connection() -> None:
    """Close and discard the current thread's cached PostgreSQL connection."""
    conn = getattr(_PG_THREAD_LOCAL, "conn", None)
    _PG_THREAD_LOCAL.conn = None
    _PG_THREAD_LOCAL.url = None
    if conn is not None:
        try:
            conn.close()
        except Exception:
            pass


@contextmanager
def get_db_connection(
    db_path: Path | str | None = None,
    read_only: bool = False,
) -> Generator[Any, None, None]:
    """Provide a database connection (PostgreSQL if DATABASE_URL is set, else SQLite)."""
    import os
    db_url = os.getenv("DATABASE_URL", "").strip()
    if db_url and (db_path is None or resolve_db_path(str(db_path)) == KAMUDAN_DB):
        import psycopg
        from kamudan.db_compat import PgConnectionWrapper

        pg_conn = get_pooled_pg_connection(db_url)
        wrapper = PgConnectionWrapper(pg_conn, pooled=True)
        try:
            yield wrapper
            if not read_only:
                wrapper.commit()
            else:
                wrapper.rollback()
        except (psycopg.OperationalError, psycopg.InterfaceError):
            discard_pooled_pg_connection()
            raise
        except Exception:
            try:
                wrapper.rollback()
            except Exception:
                discard_pooled_pg_connection()
            raise
        finally:
            wrapper.close()
        return

    resolved = resolve_db_path(str(db_path)) if db_path else KAMUDAN_DB
    if read_only:
        if not resolved.exists():
            raise FileNotFoundError(f"Veritabanı dosyası bulunamadı: {resolved}")
        conn = sqlite3.connect(
            f"file:{resolved.as_posix()}?mode=ro",
            uri=True,
            timeout=30.0,
            detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES,
        )
        conn.row_factory = sqlite3.Row
        try:
            yield conn
        finally:
            conn.close()
        return

    conn = sqlite3.connect(
        str(resolved),
        timeout=30.0,
        detect_types=sqlite3.PARSE_DECLTYPES | sqlite3.PARSE_COLNAMES,
    )
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        # Bilinçli: İşlem hatasında veritabanı rollback yapılıp hata yukarı fırlatılır
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: Path | str | None = None) -> None:
    """Apply idempotent database schema migrations."""
    with get_db_connection(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS schema_migrations (
                version INTEGER PRIMARY KEY,
                applied_at TEXT NOT NULL,
                name TEXT NOT NULL
            );
            """
        )
        cur = conn.cursor()
        cur.execute("SELECT version FROM schema_migrations WHERE version = 1")
        if not cur.fetchone():
            logger.info("Applying migration v1 (initial idempotent schema)...")
            conn.executescript(MIGRATION_V1_SQL)
            conn.execute(
                """
                INSERT INTO schema_migrations (version, applied_at, name)
                VALUES (1, datetime('now'), 'v1_initial_schema');
                """
            )
            logger.info("Migration v1 applied successfully.")

        # Migration v2: Link qualification codes to user_programs via program_id and drop qualification_code from user_programs
        cur.execute("SELECT version FROM schema_migrations WHERE version = 2")
        if not cur.fetchone():
            logger.info("Applying migration v2 (program_id on user_qualification_codes)...")
            # Check user_programs columns
            cur.execute("PRAGMA table_info(user_programs)")
            user_prog_cols = {col["name"] for col in cur.fetchall()}
            if "qualification_code" in user_prog_cols:
                conn.execute("ALTER TABLE user_programs DROP COLUMN qualification_code;")

            # Check user_qualification_codes columns
            cur.execute("PRAGMA table_info(user_qualification_codes)")
            qual_code_cols = {col["name"] for col in cur.fetchall()}
            if "program_id" not in qual_code_cols:
                conn.execute(
                    "ALTER TABLE user_qualification_codes ADD COLUMN program_id INTEGER REFERENCES user_programs(id) ON DELETE CASCADE;"
                )

            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_user_qual_program ON user_qualification_codes(program_id);"
            )
            conn.execute(
                """
                INSERT INTO schema_migrations (version, applied_at, name)
                VALUES (2, datetime('now'), 'v2_program_id_link');
                """
            )
            logger.info("Migration v2 applied successfully.")

        # Migration v3: Multi-record user_kpss table with year, type, and optional score
        cur.execute("SELECT version FROM schema_migrations WHERE version = 3")
        if not cur.fetchone():
            logger.info("Applying migration v3 (multi-record user_kpss table)...")
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS user_kpss (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL REFERENCES users(telegram_id) ON DELETE CASCADE,
                    kpss_year INTEGER NOT NULL,
                    kpss_type TEXT,
                    kpss_score REAL,
                    created_at TEXT NOT NULL DEFAULT (datetime('now'))
                );
                """
            )
            conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_user_kpss_user ON user_kpss(user_id);"
            )

            # Idempotently migrate any existing records from user_profiles
            cur.execute("SELECT user_id, kpss_year, kpss_score FROM user_profiles WHERE kpss_year IS NOT NULL")
            existing_profiles = cur.fetchall()
            for prof in existing_profiles:
                cur.execute(
                    "SELECT id FROM user_kpss WHERE user_id = ? AND kpss_year = ?",
                    (prof["user_id"], prof["kpss_year"]),
                )
                if not cur.fetchone():
                    cur.execute(
                        """
                        INSERT INTO user_kpss (user_id, kpss_year, kpss_type, kpss_score)
                        VALUES (?, ?, NULL, ?)
                        """,
                        (prof["user_id"], prof["kpss_year"], prof["kpss_score"]),
                    )

            conn.execute(
                """
                INSERT INTO schema_migrations (version, applied_at, name)
                VALUES (3, datetime('now'), 'v3_multi_user_kpss');
                """
            )
            logger.info("Migration v3 applied successfully.")

        # Migration v4: Add advertisement_title column to job_positions
        cur.execute("SELECT version FROM schema_migrations WHERE version = 4")
        if not cur.fetchone():
            logger.info("Applying migration v4 (advertisement_title on job_positions)...")
            cur.execute("PRAGMA table_info(job_positions)")
            jp_cols = {col["name"] for col in cur.fetchall()}
            if "advertisement_title" not in jp_cols:
                conn.execute("ALTER TABLE job_positions ADD COLUMN advertisement_title TEXT;")
            conn.execute(
                """
                INSERT INTO schema_migrations (version, applied_at, name)
                VALUES (4, datetime('now'), 'v4_advertisement_title');
                """
            )
            logger.info("Migration v4 applied successfully.")

        # Migration v5: Add job metadata and link columns (ilan_no, ilan_turu, birim_adi, edevlet_url, apply_url)
        cur.execute("SELECT version FROM schema_migrations WHERE version = 5")
        if not cur.fetchone():
            logger.info("Applying migration v5 (job metadata and link columns)...")
            cur.execute("PRAGMA table_info(jobs)")
            job_cols = {col["name"] for col in cur.fetchall()}
            for col in ["ilan_no", "ilan_turu", "birim_adi", "edevlet_url", "apply_url"]:
                if col not in job_cols:
                    conn.execute(f"ALTER TABLE jobs ADD COLUMN {col} TEXT;")
            conn.execute(
                """
                INSERT INTO schema_migrations (version, applied_at, name)
                VALUES (5, datetime('now'), 'v5_job_meta_and_links');
                """
            )
            logger.info("Migration v5 applied successfully.")

        # Migration v6: Opt-in automatic notification settings and delivery deduplication tables
        cur.execute("SELECT version FROM schema_migrations WHERE version = 6")
        if not cur.fetchone():
            logger.info("Applying migration v6 (notification settings and delivery deduplication)...")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS user_notification_settings (
                    user_id INTEGER PRIMARY KEY,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    include_uncertain INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(telegram_id) ON DELETE CASCADE
                );

                CREATE TABLE IF NOT EXISTS notification_deliveries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    source_position_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    notified_at TEXT NOT NULL,
                    UNIQUE(user_id, source_position_id),
                    FOREIGN KEY (user_id) REFERENCES users(telegram_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_notification_deliveries_user
                    ON notification_deliveries(user_id);
                """
            )
            conn.execute(
                """
                INSERT INTO schema_migrations (version, applied_at, name)
                VALUES (6, datetime('now'), 'v6_notifications');
                """
            )
            logger.info("Migration v6 applied successfully.")

        # Migration v7: User position actions (saved/hidden/applied) & deadline reminders
        cur.execute("SELECT version FROM schema_migrations WHERE version = 7")
        if not cur.fetchone():
            logger.info("Applying migration v7 (user position actions and deadline reminders)...")
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS user_position_actions (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    source_position_id TEXT NOT NULL,
                    action TEXT NOT NULL CHECK(action IN ('saved', 'hidden', 'applied')),
                    created_at TEXT NOT NULL,
                    UNIQUE(user_id, source_position_id, action),
                    FOREIGN KEY (user_id) REFERENCES users(telegram_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_user_position_actions_user
                    ON user_position_actions(user_id);

                CREATE TABLE IF NOT EXISTS deadline_reminder_deliveries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    source_position_id TEXT NOT NULL,
                    reminder_window TEXT NOT NULL,
                    reminded_at TEXT NOT NULL,
                    UNIQUE(user_id, source_position_id, reminder_window),
                    FOREIGN KEY (user_id) REFERENCES users(telegram_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_deadline_reminders_user
                    ON deadline_reminder_deliveries(user_id);
                """
            )
            cur.execute("PRAGMA table_info(user_notification_settings)")
            notif_cols = {col["name"] for col in cur.fetchall()}
            if "remind_deadline" not in notif_cols:
                conn.execute(
                    "ALTER TABLE user_notification_settings ADD COLUMN remind_deadline INTEGER NOT NULL DEFAULT 1;"
                )
            conn.execute(
                """
                INSERT INTO schema_migrations (version, applied_at, name)
                VALUES (7, datetime('now'), 'v7_position_actions_and_deadline_reminders');
                """
            )
            logger.info("Migration v7 applied successfully.")

        # Migration v8: Optional extra profile fields, keyword filters, position notes, digests, and job change events
        cur.execute("SELECT version FROM schema_migrations WHERE version = 8")
        if not cur.fetchone():
            logger.info("Applying migration v8 (extra profile fields, keyword filters, notes, digests, change events)...")
            cur.execute("PRAGMA table_info(user_profiles)")
            prof_cols = {col["name"] for col in cur.fetchall()}
            if prof_cols:
                if "birth_year" not in prof_cols:
                    conn.execute("ALTER TABLE user_profiles ADD COLUMN birth_year INTEGER;")
                if "has_yds" not in prof_cols:
                    conn.execute("ALTER TABLE user_profiles ADD COLUMN has_yds INTEGER;")
                if "yds_score" not in prof_cols:
                    conn.execute("ALTER TABLE user_profiles ADD COLUMN yds_score REAL;")
                if "driver_licenses" not in prof_cols:
                    conn.execute("ALTER TABLE user_profiles ADD COLUMN driver_licenses TEXT;")

            cur.execute("PRAGMA table_info(user_notification_settings)")
            notif_cols = {col["name"] for col in cur.fetchall()}
            if "digest_mode" not in notif_cols:
                conn.execute(
                    "ALTER TABLE user_notification_settings ADD COLUMN digest_mode TEXT NOT NULL DEFAULT 'off';"
                )
            if "last_digest_at" not in notif_cols:
                conn.execute("ALTER TABLE user_notification_settings ADD COLUMN last_digest_at TEXT;")

            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS user_keyword_filters (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    kind TEXT NOT NULL CHECK(kind IN ('exclude', 'prefer')),
                    keyword TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE(user_id, kind, keyword),
                    FOREIGN KEY (user_id) REFERENCES users(telegram_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_user_keyword_filters_user
                    ON user_keyword_filters(user_id);

                CREATE TABLE IF NOT EXISTS user_position_notes (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    source_position_id TEXT NOT NULL,
                    note TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(user_id, source_position_id),
                    FOREIGN KEY (user_id) REFERENCES users(telegram_id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_user_position_notes_user
                    ON user_position_notes(user_id);

                CREATE TABLE IF NOT EXISTS job_change_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_job_id TEXT NOT NULL,
                    change_type TEXT NOT NULL,
                    old_value TEXT,
                    new_value TEXT,
                    detected_at TEXT NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_job_change_events_job
                    ON job_change_events(source_job_id);

                CREATE TABLE IF NOT EXISTS job_change_deliveries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    user_id INTEGER NOT NULL,
                    event_id INTEGER NOT NULL,
                    notified_at TEXT NOT NULL,
                    UNIQUE(user_id, event_id),
                    FOREIGN KEY (user_id) REFERENCES users(telegram_id) ON DELETE CASCADE,
                    FOREIGN KEY (event_id) REFERENCES job_change_events(id) ON DELETE CASCADE
                );

                CREATE INDEX IF NOT EXISTS idx_job_change_deliveries_user
                    ON job_change_deliveries(user_id);
                """
            )
            conn.execute(
                """
                INSERT INTO schema_migrations (version, applied_at, name)
                VALUES (8, datetime('now'), 'v8_extra_profile_filters_notes_digests_changes');
                """
            )
            logger.info("Migration v8 applied successfully.")

        # Migration v9: Extended optional profile attributes JSON (gender, experience, shift, travel, military, student, height/weight, certificates)
        cur.execute("SELECT version FROM schema_migrations WHERE version = 9")
        if not cur.fetchone():
            logger.info("Applying migration v9 (extended extra_profile_json on user_profiles)...")
            cur.execute("PRAGMA table_info(user_profiles)")
            prof_cols = {col["name"] for col in cur.fetchall()}
            if prof_cols and "extra_profile_json" not in prof_cols:
                conn.execute("ALTER TABLE user_profiles ADD COLUMN extra_profile_json TEXT;")
            conn.execute(
                """
                INSERT INTO schema_migrations (version, applied_at, name)
                VALUES (9, datetime('now'), 'v9_extended_extra_profile_json');
                """
            )
            logger.info("Migration v9 applied successfully.")
