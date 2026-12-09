"""SQLite repository for 6-digit one-time Web <-> Telegram account linking codes (10 min TTL).

Self-initializes the `web_link_codes` table on demand via `CREATE TABLE IF NOT EXISTS`
without modifying `schema_migrations` (keeps schema v9 migrations 100% backward-compatible).
"""

from __future__ import annotations

from contextlib import contextmanager
import datetime
from pathlib import Path
import secrets
from typing import Any, Generator

from kamudan.config import KAMUDAN_DB, resolve_db_path
from kamudan.database import get_db_connection

DEFAULT_TTL_SECONDS = 600  # 10 minutes

_CREATE_TABLE_STMTS = (
    """
    CREATE TABLE IF NOT EXISTS web_link_codes (
        code TEXT PRIMARY KEY,
        telegram_id BIGINT,
        created_at TEXT NOT NULL,
        expires_at TEXT NOT NULL,
        used_at TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_web_link_codes_expires ON web_link_codes(expires_at)",
)


class WebLinkRepository:
    """Cross-process (Bot + Web) storage for 6-digit single-use account linking codes."""

    def __init__(self, db_path: Path | str | None = None) -> None:
        self.db_path = resolve_db_path(str(db_path)) if db_path else KAMUDAN_DB

    @contextmanager
    def _open(self) -> Generator[Any, None, None]:
        with get_db_connection(self.db_path) as conn:
            for stmt in _CREATE_TABLE_STMTS:
                conn.execute(stmt)
            yield conn

    def _generate_unique_code(self, conn: Any) -> str:
        for _ in range(20):
            candidate = f"{secrets.randbelow(900000) + 100000:06d}"
            row = conn.execute("SELECT code FROM web_link_codes WHERE code = ?", (candidate,)).fetchone()
            if not row:
                return candidate
        return f"{secrets.randbelow(90000000) + 10000000:08d}"

    def _prune_expired(self, conn: Any, now_iso: str) -> None:
        conn.execute(
            "DELETE FROM web_link_codes WHERE expires_at < ? OR used_at IS NOT NULL",
            (now_iso,),
        )

    def create_code_for_telegram(
        self,
        telegram_id: int,
        ttl_seconds: int = DEFAULT_TTL_SECONDS,
    ) -> dict[str, Any]:
        """Generate a 6-digit code in Telegram (`/web`) already bound to `telegram_id`."""
        now = datetime.datetime.now(datetime.timezone.utc)
        exp = now + datetime.timedelta(seconds=max(60, int(ttl_seconds)))
        now_iso = now.isoformat()
        exp_iso = exp.isoformat()

        with self._open() as conn:
            self._prune_expired(conn, now_iso)
            code = self._generate_unique_code(conn)
            conn.execute(
                """
                INSERT INTO web_link_codes (code, telegram_id, created_at, expires_at, used_at)
                VALUES (?, ?, ?, ?, NULL)
                """,
                (code, int(telegram_id), now_iso, exp_iso),
            )
            return {"code": code, "telegram_id": int(telegram_id), "expires_at": exp_iso, "ttl_seconds": ttl_seconds}

    def create_pending_web_code(self, ttl_seconds: int = DEFAULT_TTL_SECONDS) -> dict[str, Any]:
        """Generate an unbound 6-digit code on Web that the user approves in Telegram via `/web <code>`."""
        now = datetime.datetime.now(datetime.timezone.utc)
        exp = now + datetime.timedelta(seconds=max(60, int(ttl_seconds)))
        now_iso = now.isoformat()
        exp_iso = exp.isoformat()

        with self._open() as conn:
            self._prune_expired(conn, now_iso)
            code = self._generate_unique_code(conn)
            conn.execute(
                """
                INSERT INTO web_link_codes (code, telegram_id, created_at, expires_at, used_at)
                VALUES (?, NULL, ?, ?, NULL)
                """,
                (code, now_iso, exp_iso),
            )
            return {"code": code, "expires_at": exp_iso, "ttl_seconds": ttl_seconds}

    def bind_telegram_to_code(self, code: str, telegram_id: int) -> bool:
        """Bind a Telegram user_id to an existing unexpired Web-initiated code (`/web <code>`)."""
        clean = "".join(ch for ch in (code or "") if ch.isdigit())
        if not clean:
            return False
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

        with self._open() as conn:
            row = conn.execute(
                """
                SELECT code, telegram_id, expires_at, used_at
                FROM web_link_codes
                WHERE code = ?
                """,
                (clean,),
            ).fetchone()
            if not row:
                return False
            if row["used_at"] is not None or str(row["expires_at"]) < now_iso:
                return False
            if row["telegram_id"] is not None and int(row["telegram_id"]) != int(telegram_id):
                return False
            conn.execute(
                "UPDATE web_link_codes SET telegram_id = ? WHERE code = ?",
                (int(telegram_id), clean),
            )
            return True

    def consume_code(self, code: str) -> int | None:
        """Validate and atomically consume a 6-digit code, returning its bound `telegram_id` or None."""
        clean = "".join(ch for ch in (code or "") if ch.isdigit())
        if not clean:
            return None
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

        with self._open() as conn:
            row = conn.execute(
                """
                SELECT code, telegram_id, expires_at, used_at
                FROM web_link_codes
                WHERE code = ?
                """,
                (clean,),
            ).fetchone()
            if not row:
                return None
            if row["used_at"] is not None:
                return None
            if str(row["expires_at"]) < now_iso:
                return None
            if row["telegram_id"] is None:
                return None

            cur = conn.execute(
                "UPDATE web_link_codes SET used_at = ? WHERE code = ? AND used_at IS NULL",
                (now_iso, clean),
            )
            if cur.rowcount != 1:
                return None
            return int(row["telegram_id"])

