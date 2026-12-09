"""Canonical Turkey time (UTC+3) parsing and deadline expiration helpers."""

from __future__ import annotations

import datetime

# Turkey permanently observes UTC+3 (no DST since 2016)
TR_TZ = datetime.timezone(datetime.timedelta(hours=3))


def now_tr() -> datetime.datetime:
    """Return current Turkey local date and time (UTC+3 aware)."""
    return datetime.datetime.now(TR_TZ)


def parse_tr_deadline(application_end: str | None) -> datetime.datetime | None:
    """
    Parse a job application_end string into a Turkey-timezone (UTC+3) datetime.

    - Date-only values (`YYYY-MM-DD` or `DD.MM.YYYY`) represent end-of-day `23:59:59` TRT.
    - Naive timestamps (`YYYY-MM-DDTHH:MM[:SS]`) are treated as TRT (`UTC+3`), matching
      Kariyer Kapısı and SBB Kamu İlan local Turkish times.
    - Timezone-aware timestamps are converted to `TR_TZ`.
    - Blank, `'belirtilmemiş'`, or unparseable strings return `None`.
    """
    if not application_end:
        return None
    s = str(application_end).strip()
    if not s or s.lower() == "belirtilmemiş":
        return None

    try:
        if len(s) == 10 and s[4] == "-" and s[7] == "-":
            d = datetime.date.fromisoformat(s)
            return datetime.datetime(d.year, d.month, d.day, 23, 59, 59, tzinfo=TR_TZ)

        if len(s) == 10 and "." in s and "T" not in s and " " not in s:
            parts = s.split(".")
            if len(parts) == 3:
                return datetime.datetime(
                    int(parts[2]), int(parts[1]), int(parts[0]), 23, 59, 59, tzinfo=TR_TZ
                )

        iso_cand = s.replace(" ", "T")
        if iso_cand.endswith("Z"):
            iso_cand = iso_cand[:-1] + "+00:00"
        dt = datetime.datetime.fromisoformat(iso_cand)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=TR_TZ)
        return dt.astimezone(TR_TZ)
    except (ValueError, TypeError, IndexError):
        return None


def normalize_tr_ref_time(
    now: datetime.datetime | datetime.date | str | None = None,
) -> tuple[datetime.datetime, bool]:
    """
    Normalize a reference time into `(ref_dt_in_tr_tz, is_date_only)`.

    When callers/tests pass a `datetime.date` or date-only `YYYY-MM-DD` string,
    `is_date_only` is True so date-only comparisons preserve existing behavior.
    """
    if now is None:
        return now_tr(), False

    if isinstance(now, datetime.datetime):
        if now.tzinfo is None:
            return now.replace(tzinfo=TR_TZ), False
        return now.astimezone(TR_TZ), False

    if isinstance(now, datetime.date):
        return datetime.datetime(now.year, now.month, now.day, 0, 0, 0, tzinfo=TR_TZ), True

    if isinstance(now, str):
        s = now.strip()
        if not s:
            return now_tr(), False
        try:
            if len(s) == 10 and s[4] == "-" and s[7] == "-":
                d = datetime.date.fromisoformat(s)
                return datetime.datetime(d.year, d.month, d.day, 0, 0, 0, tzinfo=TR_TZ), True
            iso_cand = s.replace(" ", "T")
            if iso_cand.endswith("Z"):
                iso_cand = iso_cand[:-1] + "+00:00"
            dt = datetime.datetime.fromisoformat(iso_cand)
            if dt.tzinfo is None:
                return dt.replace(tzinfo=TR_TZ), False
            return dt.astimezone(TR_TZ), False
        except (ValueError, TypeError):
            return now_tr(), False

    return now_tr(), False


def is_deadline_expired(
    application_end: str | None,
    now: datetime.datetime | datetime.date | str | None = None,
) -> bool:
    """
    Return True strictly when `application_end` has passed relative to `now` in TRT (UTC+3).
    Unparseable or missing deadlines return False (conservative fallback).
    """
    end_dt = parse_tr_deadline(application_end)
    if end_dt is None:
        return False

    ref_dt, is_date_only = normalize_tr_ref_time(now)
    if is_date_only:
        return end_dt.date() < ref_dt.date()
    return ref_dt > end_dt


def hours_until_deadline(
    application_end: str | None,
    now: datetime.datetime | datetime.date | str | None = None,
) -> float | None:
    """Return hours remaining until `application_end` in TRT (negative if expired), or None."""
    end_dt = parse_tr_deadline(application_end)
    if end_dt is None:
        return None
    ref_dt, _ = normalize_tr_ref_time(now)
    return (end_dt - ref_dt).total_seconds() / 3600.0
