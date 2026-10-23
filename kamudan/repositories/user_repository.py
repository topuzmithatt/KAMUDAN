"""User and Profile database repository."""

from __future__ import annotations

import datetime
from pathlib import Path
import sqlite3

from kamudan.database import get_db_connection
from kamudan.models import (
    Profile,
    User,
    UserCity,
    UserProgram,
    UserQualificationCode,
)


class UserRepository:
    """Repository handling persistence for Users, Profiles, and related preferences."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = db_path

    def get_or_create_user(
        self,
        telegram_id: int,
        username: str | None = None,
        first_name: str | None = None,
        last_name: str | None = None,
    ) -> tuple[User, bool]:
        """Safely find or create a user. Re-execution NEVER resets or deletes profile data."""
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT telegram_id, username, first_name, last_name, created_at, updated_at, is_active FROM users WHERE telegram_id = ?",
                (telegram_id,),
            )
            row = cursor.fetchone()
            if row:
                cursor.execute(
                    """
                    UPDATE users
                    SET username = ?, first_name = ?, last_name = ?, updated_at = ?, is_active = 1
                    WHERE telegram_id = ?
                    """,
                    (username, first_name, last_name, now, telegram_id),
                )
                user = User(
                    telegram_id=row["telegram_id"],
                    username=username,
                    first_name=first_name,
                    last_name=last_name,
                    created_at=row["created_at"],
                    updated_at=now,
                    is_active=True,
                )
                return user, False
            else:
                cursor.execute(
                    """
                    INSERT INTO users (telegram_id, username, first_name, last_name, is_active, created_at, updated_at)
                    VALUES (?, ?, ?, ?, 1, ?, ?)
                    """,
                    (telegram_id, username, first_name, last_name, now, now),
                )
                user = User(
                    telegram_id=telegram_id,
                    username=username,
                    first_name=first_name,
                    last_name=last_name,
                    created_at=now,
                    updated_at=now,
                    is_active=True,
                )
                return user, True

    def get_user(self, telegram_id: int) -> User | None:
        """Fetch a user by telegram id."""
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT telegram_id, username, first_name, last_name, created_at, updated_at, is_active FROM users WHERE telegram_id = ?",
                (telegram_id,),
            )
            row = cursor.fetchone()
            if not row:
                return None
            return User(
                telegram_id=row["telegram_id"],
                username=row["username"],
                first_name=row["first_name"],
                last_name=row["last_name"],
                created_at=row["created_at"],
                updated_at=row["updated_at"],
                is_active=bool(row["is_active"]),
            )

    def has_profile(self, telegram_id: int) -> bool:
        """Check if a complete profile exists for the given user."""
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT user_id FROM user_profiles WHERE user_id = ?",
                (telegram_id,),
            )
            return cursor.fetchone() is not None

    def get_profile(self, telegram_id: int) -> Profile | None:
        """Retrieve full user profile with relational programs, cities, and qualification codes."""
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT user_id, education_level, high_school_type, kpss_year, kpss_score, allow_general, created_at, updated_at
                FROM user_profiles
                WHERE user_id = ?
                """,
                (telegram_id,),
            )
            prof_row = cursor.fetchone()
            if not prof_row:
                return None

            # Fetch programs
            cursor.execute(
                "SELECT id, user_id, program_name, status FROM user_programs WHERE user_id = ?",
                (telegram_id,),
            )
            programs = [
                UserProgram(
                    id=p["id"],
                    user_id=p["user_id"],
                    program_name=p["program_name"],
                    status=p["status"],
                )
                for p in cursor.fetchall()
            ]

            # Fetch cities
            cursor.execute(
                "SELECT id, user_id, city_name, is_all FROM user_cities WHERE user_id = ?",
                (telegram_id,),
            )
            cities = [
                UserCity(
                    id=c["id"],
                    user_id=c["user_id"],
                    city_name=c["city_name"],
                    is_all=bool(c["is_all"]),
                )
                for c in cursor.fetchall()
            ]

            # Fetch qualification codes
            cursor.execute(
                "SELECT id, user_id, code, source_type, program_id FROM user_qualification_codes WHERE user_id = ?",
                (telegram_id,),
            )
            codes = [
                UserQualificationCode(
                    id=q["id"],
                    user_id=q["user_id"],
                    code=q["code"],
                    source_type=q["source_type"],
                    program_id=q["program_id"],
                )
                for q in cursor.fetchall()
            ]

            return Profile(
                user_id=prof_row["user_id"],
                education_level=prof_row["education_level"],
                high_school_type=prof_row["high_school_type"],
                kpss_year=prof_row["kpss_year"],
                kpss_score=prof_row["kpss_score"],
                allow_general=bool(prof_row["allow_general"]),
                programs=programs,
                cities=cities,
                qualification_codes=codes,
                created_at=prof_row["created_at"],
                updated_at=prof_row["updated_at"],
            )

    def save_profile(self, profile: Profile) -> None:
        """Atomically save or update a user profile and all child relational records."""
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()

            # Ensure user exists first
            cursor.execute("SELECT telegram_id FROM users WHERE telegram_id = ?", (profile.user_id,))
            if not cursor.fetchone():
                cursor.execute(
                    "INSERT INTO users (telegram_id, is_active, created_at, updated_at) VALUES (?, 1, ?, ?)",
                    (profile.user_id, now, now),
                )

            # Upsert profile record
            cursor.execute(
                """
                INSERT INTO user_profiles (
                    user_id, education_level, high_school_type, kpss_year, kpss_score, allow_general, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    education_level = excluded.education_level,
                    high_school_type = excluded.high_school_type,
                    kpss_year = excluded.kpss_year,
                    kpss_score = excluded.kpss_score,
                    allow_general = excluded.allow_general,
                    updated_at = excluded.updated_at
                """,
                (
                    profile.user_id,
                    profile.education_level,
                    profile.high_school_type,
                    profile.kpss_year,
                    profile.kpss_score,
                    1 if profile.allow_general else 0,
                    profile.created_at or now,
                    now,
                ),
            )

            # Atomically replace programs and map names to assigned IDs
            cursor.execute("DELETE FROM user_programs WHERE user_id = ?", (profile.user_id,))
            prog_name_to_id: dict[str, int] = {}
            for prog in profile.programs:
                cursor.execute(
                    """
                    INSERT INTO user_programs (user_id, program_name, status)
                    VALUES (?, ?, ?)
                    """,
                    (profile.user_id, prog.program_name, prog.status),
                )
                prog.id = cursor.lastrowid
                prog_name_to_id[prog.program_name] = prog.id

            # Atomically replace cities
            cursor.execute("DELETE FROM user_cities WHERE user_id = ?", (profile.user_id,))
            for city in profile.cities:
                cursor.execute(
                    """
                    INSERT INTO user_cities (user_id, city_name, is_all)
                    VALUES (?, ?, ?)
                    """,
                    (profile.user_id, city.city_name, 1 if city.is_all else 0),
                )

            # Atomically replace qualification codes
            cursor.execute("DELETE FROM user_qualification_codes WHERE user_id = ?", (profile.user_id,))
            for code in profile.qualification_codes:
                cursor.execute(
                    """
                    INSERT INTO user_qualification_codes (user_id, code, source_type, program_id)
                    VALUES (?, ?, ?, ?)
                    """,
                    (profile.user_id, code.code, code.source_type, code.program_id),
                )

    def delete_profile(self, telegram_id: int) -> bool:
        """Delete profile and associated relational rows."""
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM user_profiles WHERE user_id = ?", (telegram_id,))
            cursor.execute("DELETE FROM user_programs WHERE user_id = ?", (telegram_id,))
            cursor.execute("DELETE FROM user_cities WHERE user_id = ?", (telegram_id,))
            cursor.execute("DELETE FROM user_qualification_codes WHERE user_id = ?", (telegram_id,))
            return cursor.rowcount > 0
