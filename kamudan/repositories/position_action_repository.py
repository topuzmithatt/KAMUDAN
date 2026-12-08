"""SQLite repository for per-user position actions (saved, hidden, applied)."""

from __future__ import annotations

import datetime
from pathlib import Path

from kamudan.database import get_db_connection
from kamudan.models import Job, JobPosition

VALID_ACTIONS = frozenset({"saved", "hidden", "applied"})


def position_action_key(job: Job, pos: JobPosition) -> str:
    """Stable key identifying a position across listings, actions, and notifications."""
    if pos.source_position_id:
        return str(pos.source_position_id)
    return f"job:{job.id}:pos:{pos.id}"


class PositionActionRepository:
    """Manage user-level bookmark (saved), hide (hidden), and applied flags on positions."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = db_path

    def toggle_action(self, user_id: int, source_position_id: str, action: str) -> bool:
        """Toggle an action for (user_id, source_position_id). Returns True if now enabled."""
        if action not in VALID_ACTIONS:
            raise ValueError(f"Unsupported action: {action}")
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with get_db_connection(self.db_path) as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT id FROM user_position_actions
                WHERE user_id = ? AND source_position_id = ? AND action = ?
                """,
                (user_id, source_position_id, action),
            )
            existing = cur.fetchone()
            if existing:
                conn.execute("DELETE FROM user_position_actions WHERE id = ?", (existing["id"],))
                return False
            conn.execute(
                """
                INSERT INTO user_position_actions (user_id, source_position_id, action, created_at)
                VALUES (?, ?, ?, ?)
                """,
                (user_id, source_position_id, action, now_iso),
            )
            return True

    def get_user_actions(self, user_id: int) -> dict[str, set[str]]:
        """Return all actions for user_id grouped by action name."""
        result: dict[str, set[str]] = {"saved": set(), "hidden": set(), "applied": set()}
        with get_db_connection(self.db_path, read_only=True) as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT source_position_id, action FROM user_position_actions WHERE user_id = ?",
                (user_id,),
            )
            for row in cur.fetchall():
                act = row["action"]
                if act in result:
                    result[act].add(str(row["source_position_id"]))
        return result

    def get_position_actions(self, user_id: int, source_position_id: str) -> set[str]:
        """Return active action flags for a single position."""
        with get_db_connection(self.db_path, read_only=True) as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT action FROM user_position_actions
                WHERE user_id = ? AND source_position_id = ?
                """,
                (user_id, source_position_id),
            )
            return {str(r["action"]) for r in cur.fetchall()}

    def clear_actions(self, user_id: int, action: str | None = None) -> int:
        """Delete actions for user_id (optionally scoped to one action type)."""
        with get_db_connection(self.db_path) as conn:
            if action:
                if action not in VALID_ACTIONS:
                    raise ValueError(f"Unsupported action: {action}")
                cur = conn.execute(
                    "DELETE FROM user_position_actions WHERE user_id = ? AND action = ?",
                    (user_id, action),
                )
            else:
                cur = conn.execute(
                    "DELETE FROM user_position_actions WHERE user_id = ?",
                    (user_id,),
                )
            return int(cur.rowcount)

