"""Qualification codes database repository."""

from __future__ import annotations

import datetime
import difflib
import json
import os
from pathlib import Path
import sqlite3
import time
from typing import Sequence

from kamudan.config import KAMUDAN_DB
from kamudan.database import get_db_connection
from kamudan.models import Qualification, UserProgram, UserQualificationCode

_PG_QUAL_CACHE: dict[str, tuple[float, list[Qualification]]] = {}


def normalize_tr(text: str) -> str:
    """Normalize Turkish characters for case-insensitive matching."""
    if not text:
        return ""
    # Standard uppercase/lowercase mapping
    tr_map = {
        "İ": "i",
        "I": "ı",
        "ı": "ı",
        "i": "i",
        "Ğ": "ğ",
        "ğ": "ğ",
        "Ü": "ü",
        "ü": "ü",
        "Ş": "ş",
        "ş": "ş",
        "Ö": "ö",
        "ö": "ö",
        "Ç": "ç",
        "ç": "ç",
    }
    lowered = "".join(tr_map.get(c, c.lower()) for c in text.strip())
    return " ".join(lowered.split())


class QualificationRepository:
    """Repository handling official qualification codes (nitelik kodları)."""

    def __init__(self, db_path: Path | str | None = None, read_only: bool = False) -> None:
        self.db_path = db_path
        self.read_only = read_only

    def _connect(self):
        return get_db_connection(self.db_path, read_only=self.read_only)

    def record_source_version(self, source_version: str) -> None:
        """Record imported source version."""
        now = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                INSERT INTO qualification_sources (source_version, imported_at)
                VALUES (?, ?)
                ON CONFLICT(source_version) DO UPDATE SET imported_at = excluded.imported_at
                """,
                (source_version, now),
            )

    def add_qualifications(
        self,
        qualifications: Sequence[Qualification],
        source_version: str,
        clear_existing_version: bool = True,
    ) -> int:
        """Batch insert qualifications for a specific source version."""
        self.record_source_version(source_version)
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            if clear_existing_version:
                cursor.execute(
                    "DELETE FROM qualifications WHERE source_version = ?",
                    (source_version,),
                )

            batch = [
                (
                    q.level,
                    q.code,
                    q.education_condition_raw,
                    q.field_code,
                    q.branch_no,
                    q.field_branch_name,
                    json.dumps(q.program_names_derived, ensure_ascii=False),
                    json.dumps(q.graduate_field_codes, ensure_ascii=False),
                    q.source_version or source_version,
                )
                for q in qualifications
            ]
            cursor.executemany(
                """
                INSERT INTO qualifications (
                    level, code, education_condition_raw, field_code, branch_no,
                    field_branch_name, program_names_derived, graduate_field_codes, source_version
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                batch,
            )
            return len(batch)

    def _load_all_cached_if_pg(self) -> list[Qualification] | None:
        """Serve static 998 OSYM qualifications from in-memory TTL cache when using remote PostgreSQL."""
        db_url = os.getenv("DATABASE_URL", "").strip()
        if not db_url or (self.db_path is not None and self.db_path != KAMUDAN_DB):
            return None
        cached = _PG_QUAL_CACHE.get(db_url)
        if cached and (time.monotonic() - cached[0]) < 600.0:
            return cached[1]
        with self._connect() as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, level, code, education_condition_raw, field_code, branch_no,
                       field_branch_name, program_names_derived, graduate_field_codes, source_version
                FROM qualifications
                """
            )
            items = [self._row_to_model(row) for row in cursor.fetchall()]
        if items:
            _PG_QUAL_CACHE[db_url] = (time.monotonic(), items)
        return items

    def find_by_code(self, code: str) -> list[Qualification]:
        """Fetch all qualification entries associated with a code."""
        cached = self._load_all_cached_if_pg()
        if cached is not None:
            target = code.strip()
            return [q for q in cached if q.code == target]
        try:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT id, level, code, education_condition_raw, field_code, branch_no,
                           field_branch_name, program_names_derived, graduate_field_codes, source_version
                    FROM qualifications
                    WHERE code = ?
                    """,
                    (code.strip(),),
                )
                return [self._row_to_model(row) for row in cursor.fetchall()]
        except (FileNotFoundError, sqlite3.OperationalError):
            if self.read_only:
                return []
            raise

    def search_vocational_field(self, search_term: str) -> list[Qualification]:
        """Search ortaöğretim meslek lisesi alan / dal adı."""
        norm_search = normalize_tr(search_term)
        try:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT id, level, code, education_condition_raw, field_code, branch_no,
                           field_branch_name, program_names_derived, graduate_field_codes, source_version
                    FROM qualifications
                    WHERE level = 'ortaogretim'
                    """
                )
                results: list[Qualification] = []
                for row in cursor.fetchall():
                    fb_name = row["field_branch_name"] or ""
                    if norm_search in normalize_tr(fb_name):
                        results.append(self._row_to_model(row))
                return results
        except (FileNotFoundError, sqlite3.OperationalError):
            if self.read_only:
                return []
            raise

    def search_programs(self, level: str, search_term: str) -> list[tuple[str, str, str]]:
        """
        Search programs by name in the given level.
        Returns list of tuples: (matched_program_name, qualification_code, education_condition_raw)
        """
        norm_search = normalize_tr(search_term)
        try:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    """
                    SELECT code, education_condition_raw, program_names_derived
                    FROM qualifications
                    WHERE level = ?
                    """,
                    (level,),
                )
                exact_matches: list[tuple[str, str, str]] = []
                partial_matches: list[tuple[str, str, str]] = []

                for row in cursor.fetchall():
                    code = row["code"]
                    cond_raw = row["education_condition_raw"]
                    programs: list[str] = json.loads(row["program_names_derived"] or "[]")

                    for prog in programs:
                        norm_prog = normalize_tr(prog)
                        if norm_prog == norm_search:
                            exact_matches.append((prog, code, cond_raw))
                        elif norm_search in norm_prog or norm_prog in norm_search:
                            partial_matches.append((prog, code, cond_raw))

                # Prioritize exact matches over substring matches
                return exact_matches if exact_matches else partial_matches
        except (FileNotFoundError, sqlite3.OperationalError):
            if self.read_only:
                return []
            raise

    def suggest_similar_programs(self, level: str, search_term: str, limit: int = 5) -> list[str]:
        """Suggest close program names when no direct match is found."""
        norm_search = normalize_tr(search_term)
        all_progs = self.get_all_distinct_programs(level)
        prog_map = {normalize_tr(p): p for p in all_progs}

        matches = difflib.get_close_matches(
            norm_search,
            list(prog_map.keys()),
            n=limit,
            cutoff=0.4,
        )
        return [prog_map[m] for m in matches]

    def get_all_distinct_programs(self, level: str) -> list[str]:
        """Fetch all distinct derived program names for an education level."""
        try:
            with self._connect() as conn:
                cursor = conn.cursor()
                cursor.execute(
                    "SELECT program_names_derived FROM qualifications WHERE level = ?",
                    (level,),
                )
                distinct: set[str] = set()
                for row in cursor.fetchall():
                    progs: list[str] = json.loads(row["program_names_derived"] or "[]")
                    distinct.update(p.strip() for p in progs if p.strip())
                return sorted(distinct)
        except (FileNotFoundError, sqlite3.OperationalError):
            if self.read_only:
                return []
            raise

    def count(self, level: str | None = None) -> int:
        """Count qualifications in database, optionally filtered by level."""
        cached = self._load_all_cached_if_pg()
        if cached is not None:
            return sum(1 for q in cached if level is None or q.level == level)
        try:
            with self._connect() as conn:
                cursor = conn.cursor()
                if level:
                    cursor.execute("SELECT COUNT(*) FROM qualifications WHERE level = ?", (level,))
                else:
                    cursor.execute("SELECT COUNT(*) FROM qualifications")
                return cursor.fetchone()[0]
        except (FileNotFoundError, sqlite3.OperationalError):
            if self.read_only:
                return 0
            raise

    def _row_to_model(self, row: sqlite3.Row) -> Qualification:
        return Qualification(
            id=row["id"],
            level=row["level"],
            code=row["code"],
            education_condition_raw=row["education_condition_raw"],
            field_code=row["field_code"],
            branch_no=row["branch_no"],
            field_branch_name=row["field_branch_name"],
            program_names_derived=json.loads(row["program_names_derived"] or "[]"),
            graduate_field_codes=json.loads(row["graduate_field_codes"] or "[]"),
            source_version=row["source_version"],
        )

    def find_codes_by_program(self, program: str, level: str | None = None) -> list[Qualification]:
        """Lookup qualifications matching a program name."""
        norm_prog = normalize_tr(program)
        try:
            with self._connect() as conn:
                cursor = conn.cursor()
                if level:
                    cursor.execute(
                        "SELECT id, level, code, education_condition_raw, field_code, branch_no, field_branch_name, program_names_derived, graduate_field_codes, source_version FROM qualifications WHERE level = ?",
                        (level,),
                    )
                else:
                    cursor.execute(
                        "SELECT id, level, code, education_condition_raw, field_code, branch_no, field_branch_name, program_names_derived, graduate_field_codes, source_version FROM qualifications"
                    )
                results = []
                for row in cursor.fetchall():
                    progs = json.loads(row["program_names_derived"] or "[]")
                    if any(norm_prog == normalize_tr(p) or norm_prog in normalize_tr(p) for p in progs):
                        results.append(self._row_to_model(row))
                return results
        except (FileNotFoundError, sqlite3.OperationalError):
            if self.read_only:
                return []
            raise

    def resolve_qualification_codes(
        self,
        level: str,
        program: str | None = None,
        high_school_type: str | None = None,
        user_id: int = 1,
    ) -> tuple[list[UserProgram], list[UserQualificationCode]]:
        """Resolve program and qualification codes matching bot profile creation logic."""
        programs: list[UserProgram] = []
        codes: list[UserQualificationCode] = []

        if level == "ortaogretim":
            is_duz = False
            if high_school_type == "duz":
                is_duz = True
            elif not program or "duz" in program.lower() or "lise" in program.lower():
                is_duz = True

            if is_duz:
                programs.append(UserProgram(user_id=user_id, program_name=program or "Düz Lise", status="confirmed"))
                codes.append(UserQualificationCode(user_id=user_id, code="2001", source_type="general_2001_3001_4001"))
            else:
                meslek_name = program or "Meslek Lisesi"
                programs.append(UserProgram(user_id=user_id, program_name=meslek_name, status="confirmed"))
                matches = self.search_vocational_field(meslek_name)
                matched_codes = sorted({q.code for q in matches})
                for c in matched_codes:
                    codes.append(UserQualificationCode(user_id=user_id, code=c, source_type="high_school"))
                codes.append(UserQualificationCode(user_id=user_id, code="2001", source_type="general_2001_3001_4001"))
        else:
            if program:
                results = self.search_programs(level, program)
                if results:
                    matched_name, code, _ = results[0]
                    programs.append(UserProgram(user_id=user_id, program_name=matched_name, status="confirmed"))
                    codes.append(UserQualificationCode(user_id=user_id, code=code, source_type="program"))
                else:
                    programs.append(UserProgram(user_id=user_id, program_name=program, status="unresolved"))

            gen_code = "3001" if level == "onlisans" else ("4001" if level == "lisans" else None)
            if gen_code:
                codes.append(UserQualificationCode(user_id=user_id, code=gen_code, source_type="general_2001_3001_4001"))

        return programs, codes
