"""User and Profile database repository."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
import sqlite3
from typing import Any

from kamudan.database import get_db_connection
from kamudan.models import (
    Profile,
    User,
    UserCity,
    UserKPSS,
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
            cursor.execute("PRAGMA table_info(user_profiles)")
            prof_cols = {c["name"] for c in cursor.fetchall()}
            has_extra = "birth_year" in prof_cols
            has_extra_json = "extra_profile_json" in prof_cols
            extra_sel = ", birth_year, has_yds, yds_score, driver_licenses" if has_extra else ""
            if has_extra_json:
                extra_sel += ", extra_profile_json"
            cursor.execute(
                f"""
                SELECT user_id, education_level, high_school_type, kpss_year, kpss_score, allow_general, created_at, updated_at{extra_sel}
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

            # Fetch multi-record KPSS exams
            cursor.execute(
                "SELECT id, user_id, kpss_year, kpss_type, kpss_score, created_at FROM user_kpss WHERE user_id = ? ORDER BY id ASC",
                (telegram_id,),
            )
            kpss_records = [
                UserKPSS(
                    id=k["id"],
                    user_id=k["user_id"],
                    kpss_year=k["kpss_year"],
                    kpss_type=k["kpss_type"],
                    kpss_score=k["kpss_score"],
                    created_at=k["created_at"],
                )
                for k in cursor.fetchall()
            ]
            if not kpss_records and prof_row["kpss_year"] is not None:
                kpss_records = [
                    UserKPSS(
                        user_id=prof_row["user_id"],
                        kpss_year=prof_row["kpss_year"],
                        kpss_type=None,
                        kpss_score=prof_row["kpss_score"],
                    )
                ]

            birth_year = prof_row["birth_year"] if has_extra else None
            raw_has_yds = prof_row["has_yds"] if has_extra else None
            has_yds = None if raw_has_yds is None else bool(raw_has_yds)
            yds_score = prof_row["yds_score"] if has_extra else None
            raw_dl = prof_row["driver_licenses"] if has_extra else None
            if raw_dl is None:
                driver_licenses = None
            elif str(raw_dl).strip() == "":
                driver_licenses = []
            else:
                driver_licenses = [x.strip().upper() for x in str(raw_dl).split(",") if x.strip()]

            extra_blob: dict[str, Any] = {}
            if has_extra_json and prof_row["extra_profile_json"]:
                try:
                    parsed = json.loads(prof_row["extra_profile_json"])
                    if isinstance(parsed, dict):
                        extra_blob = parsed
                except (json.JSONDecodeError, TypeError):
                    extra_blob = {}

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
                kpss_records=kpss_records,
                created_at=prof_row["created_at"],
                updated_at=prof_row["updated_at"],
                birth_year=birth_year,
                has_yds=has_yds,
                yds_score=yds_score,
                driver_licenses=driver_licenses,
                gender=extra_blob.get("gender"),
                experience_years=extra_blob.get("experience_years"),
                accepts_shift=extra_blob.get("accepts_shift"),
                accepts_travel=extra_blob.get("accepts_travel"),
                military_status=extra_blob.get("military_status"),
                is_formal_student=extra_blob.get("is_formal_student"),
                height_cm=extra_blob.get("height_cm"),
                weight_kg=extra_blob.get("weight_kg"),
                certificates=extra_blob.get("certificates"),
                is_disabled=bool(extra_blob.get("is_disabled", False)),
                is_ex_convict=bool(extra_blob.get("is_ex_convict", False)),
            )

    def list_registered_users_summary(self) -> list[dict[str, Any]]:
        """List summary of all registered user profiles (user_id, education_level, programs)."""
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT user_id, education_level FROM user_profiles ORDER BY user_id ASC")
            rows = cursor.fetchall()
            summaries: list[dict[str, Any]] = []
            for r in rows:
                uid = r["user_id"]
                cursor.execute("SELECT program_name FROM user_programs WHERE user_id = ?", (uid,))
                progs = [p_row["program_name"] for p_row in cursor.fetchall() if p_row["program_name"]]
                summaries.append({
                    "user_id": uid,
                    "education_level": r["education_level"],
                    "programs": progs,
                })
            return summaries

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

            # Sync legacy fields from kpss_records if available
            eff_kpss_year = profile.kpss_records[0].kpss_year if profile.kpss_records else profile.kpss_year
            eff_kpss_score = profile.kpss_records[0].kpss_score if profile.kpss_records else profile.kpss_score

            # Upsert profile record
            has_yds_db = None if profile.has_yds is None else (1 if profile.has_yds else 0)
            if profile.driver_licenses is None:
                dl_db = None
            else:
                dl_db = ",".join(sorted({x.strip().upper() for x in profile.driver_licenses if x.strip()}))

            extra_payload = {
                "gender": profile.gender,
                "experience_years": profile.experience_years,
                "accepts_shift": profile.accepts_shift,
                "accepts_travel": profile.accepts_travel,
                "military_status": profile.military_status,
                "is_formal_student": profile.is_formal_student,
                "height_cm": profile.height_cm,
                "weight_kg": profile.weight_kg,
                "certificates": profile.certificates,
                "is_disabled": bool(getattr(profile, "is_disabled", False)),
                "is_ex_convict": bool(getattr(profile, "is_ex_convict", False)),
            }
            extra_json_str = (
                json.dumps(extra_payload, ensure_ascii=False)
                if any(v is not None for v in extra_payload.values())
                else None
            )

            cursor.execute("PRAGMA table_info(user_profiles)")
            prof_cols = {c["name"] for c in cursor.fetchall()}
            if "extra_profile_json" in prof_cols:
                cursor.execute(
                    """
                    INSERT INTO user_profiles (
                        user_id, education_level, high_school_type, kpss_year, kpss_score, allow_general,
                        created_at, updated_at, birth_year, has_yds, yds_score, driver_licenses, extra_profile_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        education_level = excluded.education_level,
                        high_school_type = excluded.high_school_type,
                        kpss_year = excluded.kpss_year,
                        kpss_score = excluded.kpss_score,
                        allow_general = excluded.allow_general,
                        updated_at = excluded.updated_at,
                        birth_year = excluded.birth_year,
                        has_yds = excluded.has_yds,
                        yds_score = excluded.yds_score,
                        driver_licenses = excluded.driver_licenses,
                        extra_profile_json = excluded.extra_profile_json
                    """,
                    (
                        profile.user_id,
                        profile.education_level,
                        profile.high_school_type,
                        eff_kpss_year,
                        eff_kpss_score,
                        1 if profile.allow_general else 0,
                        profile.created_at or now,
                        now,
                        profile.birth_year,
                        has_yds_db,
                        profile.yds_score,
                        dl_db,
                        extra_json_str,
                    ),
                )
            elif "birth_year" in prof_cols:
                cursor.execute(
                    """
                    INSERT INTO user_profiles (
                        user_id, education_level, high_school_type, kpss_year, kpss_score, allow_general,
                        created_at, updated_at, birth_year, has_yds, yds_score, driver_licenses
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        education_level = excluded.education_level,
                        high_school_type = excluded.high_school_type,
                        kpss_year = excluded.kpss_year,
                        kpss_score = excluded.kpss_score,
                        allow_general = excluded.allow_general,
                        updated_at = excluded.updated_at,
                        birth_year = excluded.birth_year,
                        has_yds = excluded.has_yds,
                        yds_score = excluded.yds_score,
                        driver_licenses = excluded.driver_licenses
                    """,
                    (
                        profile.user_id,
                        profile.education_level,
                        profile.high_school_type,
                        eff_kpss_year,
                        eff_kpss_score,
                        1 if profile.allow_general else 0,
                        profile.created_at or now,
                        now,
                        profile.birth_year,
                        has_yds_db,
                        profile.yds_score,
                        dl_db,
                    ),
                )
            else:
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
                        eff_kpss_year,
                        eff_kpss_score,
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

            # Atomically replace KPSS records
            cursor.execute("DELETE FROM user_kpss WHERE user_id = ?", (profile.user_id,))
            for rec in profile.kpss_records:
                cursor.execute(
                    """
                    INSERT INTO user_kpss (user_id, kpss_year, kpss_type, kpss_score, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (profile.user_id, rec.kpss_year, rec.kpss_type, rec.kpss_score, rec.created_at or now),
                )
                rec.id = cursor.lastrowid

    def delete_profile(self, telegram_id: int) -> bool:
        """Delete profile and associated relational rows."""
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM user_profiles WHERE user_id = ?", (telegram_id,))
            cursor.execute("DELETE FROM user_programs WHERE user_id = ?", (telegram_id,))
            cursor.execute("DELETE FROM user_cities WHERE user_id = ?", (telegram_id,))
            cursor.execute("DELETE FROM user_qualification_codes WHERE user_id = ?", (telegram_id,))
            cursor.execute("DELETE FROM user_kpss WHERE user_id = ?", (telegram_id,))
            return cursor.rowcount > 0

    def add_kpss_record(
        self,
        user_id: int,
        kpss_year: int,
        kpss_type: str | None = None,
        kpss_score: float | None = None,
    ) -> UserKPSS:
        """Add a single KPSS record for a user."""
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            norm_type = kpss_type.upper().strip() if kpss_type else None
            cursor.execute(
                """
                INSERT INTO user_kpss (user_id, kpss_year, kpss_type, kpss_score, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (user_id, kpss_year, norm_type, kpss_score, now),
            )
            rec_id = cursor.lastrowid
            cursor.execute(
                "UPDATE user_profiles SET kpss_year = ?, kpss_score = ?, updated_at = ? WHERE user_id = ?",
                (kpss_year, kpss_score, now, user_id),
            )
            return UserKPSS(
                id=rec_id,
                user_id=user_id,
                kpss_year=kpss_year,
                kpss_type=norm_type,
                kpss_score=kpss_score,
                created_at=now,
            )

    def update_kpss_record(
        self,
        record_id: int,
        user_id: int,
        kpss_year: int,
        kpss_type: str | None = None,
        kpss_score: float | None = None,
    ) -> bool:
        """Update an existing KPSS record."""
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            norm_type = kpss_type.upper().strip() if kpss_type else None
            cursor.execute(
                """
                UPDATE user_kpss
                SET kpss_year = ?, kpss_type = ?, kpss_score = ?
                WHERE id = ? AND user_id = ?
                """,
                (kpss_year, norm_type, kpss_score, record_id, user_id),
            )
            cursor.execute(
                "UPDATE user_profiles SET kpss_year = ?, kpss_score = ?, updated_at = ? WHERE user_id = ?",
                (kpss_year, kpss_score, now, user_id),
            )
            return cursor.rowcount > 0

    def delete_kpss_record(self, record_id: int, user_id: int) -> bool:
        """Delete a single KPSS record."""
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                "DELETE FROM user_kpss WHERE id = ? AND user_id = ?",
                (record_id, user_id),
            )
            deleted = cursor.rowcount > 0
            cursor.execute(
                "SELECT kpss_year, kpss_score FROM user_kpss WHERE user_id = ? ORDER BY id ASC LIMIT 1",
                (user_id,),
            )
            first_rem = cursor.fetchone()
            if first_rem:
                cursor.execute(
                    "UPDATE user_profiles SET kpss_year = ?, kpss_score = ?, updated_at = ? WHERE user_id = ?",
                    (first_rem["kpss_year"], first_rem["kpss_score"], now, user_id),
                )
            else:
                cursor.execute(
                    "UPDATE user_profiles SET kpss_year = NULL, kpss_score = NULL, updated_at = ? WHERE user_id = ?",
                    (now, user_id),
                )
            return deleted

    def clear_kpss_records(self, user_id: int) -> bool:
        """Remove all KPSS records for a user."""
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute("DELETE FROM user_kpss WHERE user_id = ?", (user_id,))
            cursor.execute(
                "UPDATE user_profiles SET kpss_year = NULL, kpss_score = NULL, updated_at = ? WHERE user_id = ?",
                (now, user_id),
            )
            return True


def build_profile_from_specs(
    level: str | None = None,
    program: str | None = None,
    kpss_list: list[str] | None = None,
    allow_general: bool = True,
    user_id: int = 1,
    db_path: Path | str | None = None,
) -> Profile:
    """Build a complete Profile object using bot-identical resolution logic."""
    from kamudan.repositories.qualification_repository import QualificationRepository

    ed_level = (level or "lisans").strip().lower()
    if ed_level == "yukseklisans":
        ed_level = "yuksek_lisans"

    high_school_type = None
    if ed_level == "ortaogretim":
        if not program or "duz" in program.lower() or "lise" in program.lower():
            high_school_type = "duz"
        else:
            high_school_type = "meslek"

    q_repo = QualificationRepository(db_path)
    programs, codes = q_repo.resolve_qualification_codes(
        level=ed_level,
        program=program,
        high_school_type=high_school_type,
        user_id=user_id,
    )

    kpss_records: list[UserKPSS] = []
    if kpss_list:
        for k_entry in kpss_list:
            parts = k_entry.split(":")
            year = int(parts[0]) if parts[0].isdigit() else 2024
            k_type = parts[1].strip() if len(parts) > 1 and parts[1].strip() else None
            score = float(parts[2].strip().replace(",", ".")) if len(parts) > 2 and parts[2].strip() else None
            kpss_records.append(UserKPSS(user_id=user_id, kpss_year=year, kpss_type=k_type, kpss_score=score))

    cities = [UserCity(user_id=user_id, city_name="TÜMÜ", is_all=True)]

    return Profile(
        user_id=user_id,
        education_level=ed_level,
        high_school_type=high_school_type,
        programs=programs,
        qualification_codes=codes,
        kpss_records=kpss_records,
        cities=cities,
        allow_general=allow_general,
    )
