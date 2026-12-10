"""PostgreSQL compatibility wrapper mimicking sqlite3.Connection / Cursor semantics."""

from __future__ import annotations

import re
from typing import Any, Iterable, Sequence

_INSERT_OR_IGNORE_RE = re.compile(r"^\s*INSERT\s+OR\s+IGNORE\s+INTO\s+", re.IGNORECASE)
_DATETIME_NOW_RE = re.compile(r"datetime\s*\(\s*'now'\s*\)", re.IGNORECASE)
_PRAGMA_RE = re.compile(r"^\s*PRAGMA\s+", re.IGNORECASE)
_BEGIN_IMM_RE = re.compile(r"^\s*BEGIN\s+IMMEDIATE\s*;?\s*$", re.IGNORECASE)


def _replace_qmarks_outside_quotes(sql: str) -> str:
    """Replace SQLite `?` placeholders with psycopg `%s` outside single-quoted literals."""
    out: list[str] = []
    in_single = False
    i = 0
    n = len(sql)
    while i < n:
        ch = sql[i]
        if ch == "'":
            out.append(ch)
            if in_single and i + 1 < n and sql[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            in_single = not in_single
        elif ch == "?" and not in_single:
            out.append("%s")
        else:
            out.append(ch)
        i += 1
    return "".join(out)


def translate_sql_for_pg(sql: str) -> tuple[str, bool]:
    """Translate common SQLite SQL idioms to PostgreSQL.

    Returns (translated_sql, is_noop).
    """
    stripped = sql.strip()
    if not stripped or _PRAGMA_RE.match(stripped):
        return "", True
    if _BEGIN_IMM_RE.match(stripped):
        return "BEGIN", False

    had_insert_or_ignore = bool(_INSERT_OR_IGNORE_RE.match(stripped))
    if had_insert_or_ignore:
        stripped = _INSERT_OR_IGNORE_RE.sub("INSERT INTO ", stripped, count=1)

    stripped = _DATETIME_NOW_RE.sub("NOW()::text", stripped)
    stripped = _replace_qmarks_outside_quotes(stripped)

    if had_insert_or_ignore and "ON CONFLICT" not in stripped.upper():
        stripped = stripped.rstrip(";") + " ON CONFLICT DO NOTHING"

    return stripped, False


class PgRow(dict):
    """dict subclass that also supports integer indexing (row[0]) like sqlite3.Row."""

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return list(self.values())[key]
        return super().__getitem__(key)


def _wrap_row(row: Any) -> Any:
    if isinstance(row, dict) and not isinstance(row, PgRow):
        return PgRow(row)
    return row


class PgCursorWrapper:
    """Thin wrapper around a psycopg dict_row cursor with sqlite3-like interface."""

    def __init__(self, cur: Any = None, *, lastrowid: int | None = None) -> None:
        self._cur = cur
        self._noop = cur is None
        self.lastrowid = lastrowid

    @property
    def rowcount(self) -> int:
        if self._noop or self._cur is None:
            return 0
        return self._cur.rowcount

    def execute(self, sql: str, params: Sequence[Any] = ()) -> "PgCursorWrapper":
        pg_sql, is_noop = translate_sql_for_pg(sql)
        if is_noop:
            self._noop = True
            return self
        self._noop = False
        is_insert = pg_sql.lstrip().upper().startswith("INSERT ")
        if is_insert and "RETURNING" not in pg_sql.upper():
            try:
                self._cur.execute("SAVEPOINT _kamudan_ret")
                self._cur.execute(pg_sql.rstrip(";") + " RETURNING id", tuple(params) if params else ())
                row = self._cur.fetchone()
                self.lastrowid = row["id"] if row and "id" in row else None
                self._cur.execute("RELEASE SAVEPOINT _kamudan_ret")
                return self
            except Exception:
                self._cur.execute("ROLLBACK TO SAVEPOINT _kamudan_ret")
                self._cur.execute("RELEASE SAVEPOINT _kamudan_ret")
        self._cur.execute(pg_sql, tuple(params) if params else ())
        return self

    def executemany(self, sql: str, seq_of_params: Iterable[Sequence[Any]]) -> "PgCursorWrapper":
        pg_sql, is_noop = translate_sql_for_pg(sql)
        if is_noop:
            self._noop = True
            return self
        self._noop = False
        self._cur.executemany(pg_sql, [tuple(p) for p in seq_of_params])
        return self

    def fetchone(self) -> Any:
        if self._noop or self._cur is None:
            return None
        return _wrap_row(self._cur.fetchone())

    def fetchall(self) -> list[Any]:
        if self._noop or self._cur is None:
            return []
        return [_wrap_row(r) for r in self._cur.fetchall()]

    def __iter__(self):
        if self._noop or self._cur is None:
            return iter(())
        return (_wrap_row(r) for r in self._cur)


class PgConnectionWrapper:
    """Wraps a psycopg.Connection to behave like sqlite3.Connection for KAMUDAN."""

    def __init__(self, pg_conn: Any, *, pooled: bool = False) -> None:
        self._conn = pg_conn
        self._pooled = pooled

    def cursor(self) -> PgCursorWrapper:
        return PgCursorWrapper(self._conn.cursor())

    def execute(self, sql: str, params: Sequence[Any] = ()) -> PgCursorWrapper:
        pg_sql, is_noop = translate_sql_for_pg(sql)
        if is_noop:
            return PgCursorWrapper(None)
        cur = self.cursor()
        return cur.execute(sql, params)

    def executemany(self, sql: str, seq_of_params: Iterable[Sequence[Any]]) -> PgCursorWrapper:
        pg_sql, is_noop = translate_sql_for_pg(sql)
        if is_noop:
            return PgCursorWrapper(None)
        cur = self._conn.cursor()
        cur.executemany(pg_sql, [tuple(p) for p in seq_of_params])
        return PgCursorWrapper(cur)

    def executescript(self, sql_script: str) -> None:
        for stmt in sql_script.split(";"):
            stmt = stmt.strip()
            if stmt:
                self.execute(stmt)

    def commit(self) -> None:
        self._conn.commit()

    def rollback(self) -> None:
        self._conn.rollback()

    def close(self) -> None:
        if not self._pooled:
            self._conn.close()

    def __enter__(self) -> "PgConnectionWrapper":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        if exc_type is not None:
            self.rollback()
        else:
            self.commit()
        self.close()
