"""RFC 5545 iCalendar (.ics) exporter compatible with Google, Apple, and Samsung Calendar."""

from __future__ import annotations

import datetime
import hashlib
from typing import Iterable

from kamudan.models import Job, JobPosition

# Turkey Standard Time is permanently UTC+3 (no DST since 2016)
_TR_TZ = datetime.timezone(datetime.timedelta(hours=3))


def _ics_escape(text: str) -> str:
    """Escape RFC 5545 special characters in text fields."""
    return (
        text.replace("\\", "\\\\")
        .replace(";", "\\;")
        .replace(",", "\\,")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
    )


def _fold_ics_line(line: str) -> str:
    """Fold lines exceeding 75 octets per RFC 5545 Section 3.1 (Samsung/Apple/Google strict compliance)."""
    encoded = line.encode("utf-8")
    if len(encoded) <= 75:
        return line
    out: list[str] = []
    curr = ""
    curr_bytes = 0
    limit = 75
    for ch in line:
        b = len(ch.encode("utf-8"))
        if curr_bytes + b > limit:
            out.append(curr)
            curr = " " + ch
            curr_bytes = 1 + b
            limit = 75
        else:
            curr += ch
            curr_bytes += b
    if curr:
        out.append(curr)
    return "\r\n".join(out)


def _parse_tr_deadline_to_utc(raw_end: str | None) -> datetime.datetime | None:
    """Parse Turkey local deadline string into an aware UTC datetime for universal calendar compatibility."""
    if not raw_end or not str(raw_end).strip():
        return None
    s = str(raw_end).strip()
    try:
        if len(s) == 10 and s[4] == "-" and s[7] == "-":
            local_dt = datetime.datetime.fromisoformat(f"{s}T23:59:00").replace(tzinfo=_TR_TZ)
        else:
            dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00"))
            local_dt = dt.replace(tzinfo=_TR_TZ) if dt.tzinfo is None else dt
        return local_dt.astimezone(datetime.timezone.utc)
    except ValueError:
        return None


def build_ics_calendar(
    items: Iterable[tuple[Job, JobPosition, str | None]],
    cal_name: str = "KAMUDAN Son Başvuru Takvimi",
    now_utc: datetime.datetime | None = None,
) -> bytes:
    """
    Build a standards-compliant RFC 5545 .ics file (UTF-8, CRLF, UTC Z timestamps, METHOD:PUBLISH, VALARM)
    that imports cleanly into Google Calendar, Apple Calendar, Outlook, and Samsung Calendar.

    Each item is (job, position, optional_personal_note).
    """
    stamp_dt = (now_utc or datetime.datetime.now(datetime.timezone.utc)).astimezone(datetime.timezone.utc)
    dtstamp = stamp_dt.strftime("%Y%m%dT%H%M%SZ")

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//KAMUDAN Bot//Kamu Ilan Takvimi//TR",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        f"X-WR-CALNAME:{_ics_escape(cal_name)}",
        "X-WR-TIMEZONE:Europe/Istanbul",
    ]

    event_count = 0
    for job, pos, note in items:
        end_utc = _parse_tr_deadline_to_utc(job.application_end)
        if end_utc is None:
            continue

        # 1-hour event ending at exact application deadline
        start_utc = end_utc - datetime.timedelta(hours=1)
        pos_title = (pos.advertisement_title or pos.title or job.title or "Kamu İlanı").strip()
        inst = (job.institution or "Kamu Kurumu").strip()
        summary = f"Son Başvuru: {pos_title} ({inst})"

        desc_parts = [
            f"Kurum: {inst}",
            f"Pozisyon: {pos_title}",
        ]
        if job.ilan_no:
            desc_parts.append(f"İlan No: {job.ilan_no}")
        if pos.city:
            desc_parts.append(f"İl: {pos.city}")
        if pos.quota is not None:
            desc_parts.append(f"Kontenjan: {pos.quota}")
        if job.link:
            desc_parts.append(f"İlan Sayfası: {job.link}")
        if job.edevlet_url:
            desc_parts.append(f"e-Devlet: {job.edevlet_url}")
        if note:
            desc_parts.append(f"Kişisel Not: {note}")
        description = "\n".join(desc_parts)

        uid_seed = f"{job.source_job_id}:{pos.source_position_id or pos.id}:{end_utc.isoformat()}"
        uid = hashlib.sha256(uid_seed.encode("utf-8")).hexdigest()[:24] + "@kamudan.bot"

        lines.extend(
            [
                "BEGIN:VEVENT",
                f"UID:{uid}",
                f"DTSTAMP:{dtstamp}",
                f"DTSTART:{start_utc.strftime('%Y%m%dT%H%M%SZ')}",
                f"DTEND:{end_utc.strftime('%Y%m%dT%H%M%SZ')}",
                f"SUMMARY:{_ics_escape(summary)}",
                f"DESCRIPTION:{_ics_escape(description)}",
                f"LOCATION:{_ics_escape(pos.city or inst)}",
            ]
        )
        if job.link:
            lines.append(f"URL:{job.link}")
        lines.extend(
            [
                "STATUS:CONFIRMED",
                "TRANSP:OPAQUE",
                # Reminder 1: 48 hours before deadline
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                f"DESCRIPTION:{_ics_escape('48 saat kaldı: ' + summary)}",
                "TRIGGER:-P2D",
                "END:VALARM",
                # Reminder 2: 3 hours before deadline
                "BEGIN:VALARM",
                "ACTION:DISPLAY",
                f"DESCRIPTION:{_ics_escape('3 saat kaldı: ' + summary)}",
                "TRIGGER:-PT3H",
                "END:VALARM",
                "END:VEVENT",
            ]
        )
        event_count += 1

    lines.append("END:VCALENDAR")
    folded = "\r\n".join(_fold_ics_line(ln) for ln in lines) + "\r\n"
    return folded.encode("utf-8") if event_count > 0 else b""

