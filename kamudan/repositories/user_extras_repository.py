"""SQLite repository for keyword filters (blacklist/watchlist), position notes, and job change events."""

from __future__ import annotations

from dataclasses import dataclass
import datetime
from pathlib import Path

from kamudan.database import get_db_connection

VALID_FILTER_KINDS = frozenset({"exclude", "prefer"})


@dataclass(slots=True)
class JobChangeEvent:
    """Detected change on an existing job posting (e.g. deadline extension or quota update)."""

    id: int
    source_job_id: str
    change_type: str  # 'deadline_changed', 'quota_changed'
    old_value: str | None
    new_value: str | None
    detected_at: str


class UserExtrasRepository:
    """Manage user keyword filters, personal application notes, and job change delivery tracking."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = db_path

    # ---------------- Keyword Filters (Kara Liste / Takip) ----------------

    def add_keyword_filter(self, user_id: int, kind: str, keyword: str) -> bool:
        if kind not in VALID_FILTER_KINDS:
            raise ValueError(f"Unsupported filter kind: {kind}")
        clean_kw = keyword.strip()
        if not clean_kw:
            return False
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with get_db_connection(self.db_path) as conn:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO user_keyword_filters (user_id, kind, keyword, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (user_id, kind, clean_kw, now_iso),
            )
            return cur.rowcount > 0

    def remove_keyword_filter(self, user_id: int, kind: str, keyword: str) -> bool:
        if kind not in VALID_FILTER_KINDS:
            raise ValueError(f"Unsupported filter kind: {kind}")
        clean_kw = keyword.strip()
        with get_db_connection(self.db_path) as conn:
            cur = conn.execute(
                """
                DELETE FROM user_keyword_filters
                WHERE user_id = ? AND kind = ? AND LOWER(keyword) = LOWER(?)
                """,
                (user_id, kind, clean_kw),
            )
            return cur.rowcount > 0

    def get_keyword_filters(self, user_id: int) -> dict[str, list[str]]:
        res: dict[str, list[str]] = {"exclude": [], "prefer": []}
        with get_db_connection(self.db_path, read_only=True) as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT kind, keyword FROM user_keyword_filters WHERE user_id = ? ORDER BY id ASC",
                (user_id,),
            )
            for row in cur.fetchall():
                k = row["kind"]
                if k in res:
                    res[k].append(str(row["keyword"]))
        return res

    def clear_keyword_filters(self, user_id: int, kind: str | None = None) -> int:
        with get_db_connection(self.db_path) as conn:
            if kind:
                if kind not in VALID_FILTER_KINDS:
                    raise ValueError(f"Unsupported filter kind: {kind}")
                cur = conn.execute(
                    "DELETE FROM user_keyword_filters WHERE user_id = ? AND kind = ?",
                    (user_id, kind),
                )
            else:
                cur = conn.execute(
                    "DELETE FROM user_keyword_filters WHERE user_id = ?",
                    (user_id,),
                )
            return int(cur.rowcount)

    # ---------------- Application Tracking Notes ----------------

    def set_note(self, user_id: int, source_position_id: str, note: str) -> None:
        clean = note.strip()
        if not clean:
            self.delete_note(user_id, source_position_id)
            return
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with get_db_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT INTO user_position_notes (user_id, source_position_id, note, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(user_id, source_position_id) DO UPDATE SET
                    note = excluded.note,
                    updated_at = excluded.updated_at
                """,
                (user_id, source_position_id, clean[:500], now_iso),
            )

    def get_note(self, user_id: int, source_position_id: str) -> str | None:
        with get_db_connection(self.db_path, read_only=True) as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT note FROM user_position_notes WHERE user_id = ? AND source_position_id = ?",
                (user_id, source_position_id),
            )
            row = cur.fetchone()
            return str(row["note"]) if row else None

    def get_all_notes(self, user_id: int) -> dict[str, str]:
        with get_db_connection(self.db_path, read_only=True) as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT source_position_id, note FROM user_position_notes WHERE user_id = ?",
                (user_id,),
            )
            return {str(r["source_position_id"]): str(r["note"]) for r in cur.fetchall()}

    def delete_note(self, user_id: int, source_position_id: str) -> bool:
        with get_db_connection(self.db_path) as conn:
            cur = conn.execute(
                "DELETE FROM user_position_notes WHERE user_id = ? AND source_position_id = ?",
                (user_id, source_position_id),
            )
            return cur.rowcount > 0

    # ---------------- Job Change Events ----------------

    def list_unnotified_change_events(self, user_id: int) -> list[JobChangeEvent]:
        with get_db_connection(self.db_path, read_only=True) as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT e.id, e.source_job_id, e.change_type, e.old_value, e.new_value, e.detected_at
                FROM job_change_events e
                LEFT JOIN job_change_deliveries d
                    ON d.event_id = e.id AND d.user_id = ?
                WHERE d.id IS NULL
                ORDER BY e.id ASC
                """,
                (user_id,),
            )
            return [
                JobChangeEvent(
                    id=int(r["id"]),
                    source_job_id=str(r["source_job_id"]),
                    change_type=str(r["change_type"]),
                    old_value=r["old_value"],
                    new_value=r["new_value"],
                    detected_at=str(r["detected_at"]),
                )
                for r in cur.fetchall()
            ]

    def record_change_delivery(self, user_id: int, event_id: int) -> None:
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with get_db_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO job_change_deliveries (user_id, event_id, notified_at)
                VALUES (?, ?, ?)
                """,
                (user_id, event_id, now_iso),
            )

