"""Qualification codes database repository."""

from __future__ import annotations

import datetime
import difflib
import json
from pathlib import Path
import sqlite3
from typing import Sequence

from kamudan.database import get_db_connection
from kamudan.models import Qualification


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

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = db_path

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

    def find_by_code(self, code: str) -> list[Qualification]:
        """Fetch all qualification entries associated with a code."""
        with get_db_connection(self.db_path) as conn:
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

    def search_vocational_field(self, search_term: str) -> list[Qualification]:
        """Search ortaöğretim meslek lisesi alan / dal adı."""
        norm_search = normalize_tr(search_term)
        with get_db_connection(self.db_path) as conn:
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

    def search_programs(self, level: str, search_term: str) -> list[tuple[str, str, str]]:
        """
        Search programs by name in the given level.
        Returns list of tuples: (matched_program_name, qualification_code, education_condition_raw)
        """
        norm_search = normalize_tr(search_term)
        with get_db_connection(self.db_path) as conn:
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
        with get_db_connection(self.db_path) as conn:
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

    def count(self, level: str | None = None) -> int:
        """Count qualifications in database, optionally filtered by level."""
        with get_db_connection(self.db_path) as conn:
            cursor = conn.cursor()
            if level:
                cursor.execute("SELECT COUNT(*) FROM qualifications WHERE level = ?", (level,))
            else:
                cursor.execute("SELECT COUNT(*) FROM qualifications")
            return cursor.fetchone()[0]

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
