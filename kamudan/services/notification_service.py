"""Opt-in automatic notification repository, formatting, and dispatch service."""

from __future__ import annotations

from dataclasses import dataclass
import datetime
import html
import logging
from typing import Any

from telegram import InlineKeyboardButton, InlineKeyboardMarkup
from telegram.error import Forbidden, TelegramError

from kamudan.database import get_db_connection
from kamudan.handlers.ilanlar_handler import (
    IlanlarService,
    _compact_city,
    _compact_critical_warnings,
    _compact_reason,
    _format_short_deadline,
    _is_job_recent,
    _pretty_institution,
    browser_safe_ilan_link,
    build_position_action_buttons,
    clean_display_title,
    extract_job_links_and_meta,
    format_turkish_date,
    get_upcoming_start_info,
    is_sbb_job,
    matches_any_keyword,
)
from kamudan.models import Job, JobPosition, MatchingStatus, MatchResult
from kamudan.repositories.position_action_repository import (
    PositionActionRepository,
    position_action_key,
)
from kamudan.repositories.user_extras_repository import JobChangeEvent, UserExtrasRepository
from kamudan.repositories.user_repository import UserRepository

logger = logging.getLogger(__name__)


VALID_DIGEST_MODES = ("off", "daily", "weekly")


@dataclass(slots=True)
class NotificationSettings:
    """Per-user opt-in notification preferences."""

    user_id: int
    enabled: bool = False
    include_uncertain: bool = False
    remind_deadline: bool = True
    digest_mode: str = "off"  # 'off', 'daily', 'weekly'
    last_digest_at: str | None = None
    updated_at: str | None = None


class NotificationRepository:
    """SQLite persistence for user notification preferences and delivered position deduplication."""

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = db_path

    def get_settings(self, user_id: int) -> NotificationSettings:
        with get_db_connection(self.db_path, read_only=True) as conn:
            cur = conn.cursor()
            cur.execute("PRAGMA table_info(user_notification_settings)")
            cols = {c["name"] for c in cur.fetchall()}
            has_remind = "remind_deadline" in cols
            has_digest = "digest_mode" in cols
            select_cols = ["user_id", "enabled", "include_uncertain", "updated_at"]
            if has_remind:
                select_cols.append("remind_deadline")
            if has_digest:
                select_cols.extend(["digest_mode", "last_digest_at"])
            cur.execute(
                f"SELECT {', '.join(select_cols)} FROM user_notification_settings WHERE user_id = ?",
                (user_id,),
            )
            row = cur.fetchone()
            if not row:
                return NotificationSettings(
                    user_id=user_id,
                    enabled=False,
                    include_uncertain=False,
                    remind_deadline=True,
                    digest_mode="off",
                )
            return NotificationSettings(
                user_id=row["user_id"],
                enabled=bool(row["enabled"]),
                include_uncertain=bool(row["include_uncertain"]),
                remind_deadline=bool(row["remind_deadline"]) if has_remind else True,
                digest_mode=str(row["digest_mode"] or "off") if has_digest else "off",
                last_digest_at=row["last_digest_at"] if has_digest else None,
                updated_at=row["updated_at"],
            )

    def set_settings(
        self,
        user_id: int,
        enabled: bool | None = None,
        include_uncertain: bool | None = None,
        remind_deadline: bool | None = None,
        digest_mode: str | None = None,
        last_digest_at: str | None = None,
    ) -> NotificationSettings:
        current = self.get_settings(user_id)
        new_enabled = current.enabled if enabled is None else bool(enabled)
        new_uncertain = current.include_uncertain if include_uncertain is None else bool(include_uncertain)
        new_remind = current.remind_deadline if remind_deadline is None else bool(remind_deadline)
        new_digest = current.digest_mode if digest_mode is None else (
            digest_mode if digest_mode in VALID_DIGEST_MODES else "off"
        )
        new_last_digest = current.last_digest_at if last_digest_at is None else last_digest_at
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

        with get_db_connection(self.db_path) as conn:
            cur = conn.cursor()
            cur.execute("PRAGMA table_info(user_notification_settings)")
            cols = {c["name"] for c in cur.fetchall()}
            if "digest_mode" in cols:
                conn.execute(
                    """
                    INSERT INTO user_notification_settings
                        (user_id, enabled, include_uncertain, remind_deadline, digest_mode, last_digest_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        enabled = excluded.enabled,
                        include_uncertain = excluded.include_uncertain,
                        remind_deadline = excluded.remind_deadline,
                        digest_mode = excluded.digest_mode,
                        last_digest_at = excluded.last_digest_at,
                        updated_at = excluded.updated_at
                    """,
                    (user_id, int(new_enabled), int(new_uncertain), int(new_remind), new_digest, new_last_digest, now_iso),
                )
            else:
                conn.execute(
                    """
                    INSERT INTO user_notification_settings (user_id, enabled, include_uncertain, remind_deadline, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(user_id) DO UPDATE SET
                        enabled = excluded.enabled,
                        include_uncertain = excluded.include_uncertain,
                        remind_deadline = excluded.remind_deadline,
                        updated_at = excluded.updated_at
                    """,
                    (user_id, int(new_enabled), int(new_uncertain), int(new_remind), now_iso),
                )
        return NotificationSettings(
            user_id=user_id,
            enabled=new_enabled,
            include_uncertain=new_uncertain,
            remind_deadline=new_remind,
            digest_mode=new_digest,
            last_digest_at=new_last_digest,
            updated_at=now_iso,
        )

    def list_digest_user_ids(self) -> list[int]:
        with get_db_connection(self.db_path, read_only=True) as conn:
            cur = conn.cursor()
            cur.execute("PRAGMA table_info(user_notification_settings)")
            cols = {c["name"] for c in cur.fetchall()}
            if "digest_mode" not in cols:
                return []
            cur.execute(
                "SELECT user_id FROM user_notification_settings WHERE digest_mode IN ('daily', 'weekly') ORDER BY user_id"
            )
            return [int(r["user_id"]) for r in cur.fetchall()]

    def list_enabled_user_ids(self) -> list[int]:
        with get_db_connection(self.db_path, read_only=True) as conn:
            cur = conn.cursor()
            cur.execute("SELECT user_id FROM user_notification_settings WHERE enabled = 1 ORDER BY user_id")
            return [int(r["user_id"]) for r in cur.fetchall()]

    def get_notified_position_ids(self, user_id: int) -> set[str]:
        with get_db_connection(self.db_path, read_only=True) as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT source_position_id FROM notification_deliveries WHERE user_id = ?",
                (user_id,),
            )
            return {str(r["source_position_id"]) for r in cur.fetchall()}

    def count_deliveries(self, user_id: int) -> int:
        with get_db_connection(self.db_path, read_only=True) as conn:
            cur = conn.cursor()
            cur.execute(
                "SELECT COUNT(*) AS cnt FROM notification_deliveries WHERE user_id = ?",
                (user_id,),
            )
            row = cur.fetchone()
            return int(row["cnt"]) if row else 0

    def record_delivery(self, user_id: int, source_position_id: str, status: str) -> None:
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with get_db_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO notification_deliveries (user_id, source_position_id, status, notified_at)
                VALUES (?, ?, ?, ?)
                """,
                (user_id, source_position_id, status, now_iso),
            )

    def get_reminded_position_ids(self, user_id: int, reminder_window: str = "48h") -> set[str]:
        with get_db_connection(self.db_path, read_only=True) as conn:
            cur = conn.cursor()
            cur.execute(
                """
                SELECT source_position_id FROM deadline_reminder_deliveries
                WHERE user_id = ? AND reminder_window = ?
                """,
                (user_id, reminder_window),
            )
            return {str(r["source_position_id"]) for r in cur.fetchall()}

    def record_deadline_reminder(
        self,
        user_id: int,
        source_position_id: str,
        reminder_window: str = "48h",
    ) -> None:
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()
        with get_db_connection(self.db_path) as conn:
            conn.execute(
                """
                INSERT OR IGNORE INTO deadline_reminder_deliveries
                    (user_id, source_position_id, reminder_window, reminded_at)
                VALUES (?, ?, ?, ?)
                """,
                (user_id, source_position_id, reminder_window, now_iso),
            )

    def clear_deliveries(self, user_id: int) -> int:
        with get_db_connection(self.db_path) as conn:
            cur = conn.execute(
                "DELETE FROM notification_deliveries WHERE user_id = ?",
                (user_id,),
            )
            cleared = int(cur.rowcount)
            conn.execute(
                "DELETE FROM deadline_reminder_deliveries WHERE user_id = ?",
                (user_id,),
            )
            return cleared


def format_notification_message(
    job: Job,
    pos: JobPosition,
    res: MatchResult,
    is_test: bool = False,
    user_id: int | None = None,
    active_actions: set[str] | None = None,
) -> tuple[str, InlineKeyboardMarkup | None]:
    """Build a compact HTML Telegram push notification message and action buttons."""
    if is_test:
        banner = "🧪 <b>TEST BİLDİRİMİ — Örnek Eşleşen İlan</b>"
    elif res.status == MatchingStatus.ESLESIYOR:
        banner = "🔔 <b>YENİ EŞLEŞEN İLAN!</b>"
    else:
        banner = "🔔 <b>YENİ DOĞRULANAMAYAN İLAN</b>"

    display_title = clean_display_title(pos.advertisement_title or pos.title)
    inst = _pretty_institution(job.institution)
    short_deadline = _format_short_deadline(job.application_end)
    short_city = _compact_city(pos.city)
    ilan_url, basvuru_url, edevlet_url, iln_no = extract_job_links_and_meta(job)
    is_nokpss = (not getattr(pos, "kpss_required", True)) or (pos.kpss_type is None and pos.kpss_year is None)

    safe_ilan_url, safe_ilan_lbl = browser_safe_ilan_link(job, ilan_url, short_label=True)
    apply_target = edevlet_url or basvuru_url
    link_parts: list[str] = []
    if safe_ilan_url:
        link_parts.append(f'<a href="{html.escape(safe_ilan_url, quote=True)}">{html.escape(safe_ilan_lbl)}</a>')
    if apply_target:
        link_parts.append(f'<a href="{html.escape(apply_target, quote=True)}">Başvuru</a>')

    inst_line = f"🏢 {html.escape(inst)}" + (f" · <code>{html.escape(iln_no)}</code>" if iln_no else "")
    meta_bits: list[str] = []
    if short_city:
        meta_bits.append(f"📍 {html.escape(short_city)}")
    if pos.quota is not None:
        meta_bits.append(f"👥 {pos.quota}")
    upcoming = get_upcoming_start_info(job.application_start)
    if upcoming:
        meta_bits.append(f"⏳ {html.escape(upcoming['badge_text'])}")
    meta_bits.append(f"📅 {html.escape(short_deadline)}")
    if is_nokpss:
        meta_bits.append("KPSS'siz")

    icon = "🟢" if res.status == MatchingStatus.ESLESIYOR else "🟡"
    lines = [
        banner,
        "━━━━━━━━━━━━━━━━━━━━━",
        f"<b>{icon} {html.escape(display_title)}</b>",
        inst_line,
        " · ".join(meta_bits),
    ]

    if res.status == MatchingStatus.ESLESIYOR:
        extra_bits: list[str] = []
        prog_note = next((n for n in res.evidence_notes if n.startswith("program adı eşleşti: ")), None)
        if prog_note:
            extra_bits.append(f"✅ {prog_note.replace('program adı eşleşti: ', '')}")
        crit_warns = _compact_critical_warnings(pos)
        if extra_bits or crit_warns:
            parts_w: list[str] = []
            if extra_bits:
                parts_w.append(html.escape(" · ".join(extra_bits)))
            if crit_warns:
                parts_w.append(f"⚠️ Kontrol: {html.escape(' · '.join(crit_warns))}")
            lines.append(" | ".join(parts_w))
    else:
        reason_txt = _compact_reason(res)
        if reason_txt:
            lines.append(f"💬 {html.escape(reason_txt)}")

    if link_parts:
        lines.append("🔗 " + " · ".join(link_parts))

    if is_test:
        lines.append("\n<i>Test bildirimi — yeni ilanlar sisteme düştüğünde benzer kompakt kartlarla haber alırsınız.</i>")

    rows: list[list[InlineKeyboardButton]] = []
    if is_sbb_job(job) and job.id is not None and user_id is not None:
        rows.append([InlineKeyboardButton("📄 Resmî PDF'i İndir", callback_data=f"ilan_pdf:{user_id}:{job.id}")])
    if pos.id is not None:
        p_id_str = str(pos.id)[:50]
        rows.append([InlineKeyboardButton("📋 Şartların tamamı", callback_data=f"sart:{p_id_str}")])
        if user_id is not None:
            rows.append(
                build_position_action_buttons(
                    user_id=user_id,
                    pos_id=pos.id,
                    active_actions=active_actions or set(),
                    origin="notif",
                )
            )

    keyboard = InlineKeyboardMarkup(rows) if rows else None
    return "\n".join(lines), keyboard


def format_deadline_reminder_message(
    job: Job,
    pos: JobPosition,
    hours_left: float,
    user_id: int | None = None,
    active_actions: set[str] | None = None,
) -> tuple[str, InlineKeyboardMarkup | None]:
    """Build a deadline warning notification card for a position closing within 48 hours."""
    hrs = max(1, int(round(hours_left)))
    if hrs <= 24:
        time_label = f"yaklaşık {hrs} saat kaldı!"
    else:
        days = hrs // 24
        rem = hrs % 24
        time_label = f"yaklaşık {days} gün {rem} saat kaldı!" if rem else f"yaklaşık {days} gün kaldı!"

    display_title = clean_display_title(pos.advertisement_title or pos.title)
    inst = _pretty_institution(job.institution)
    deadline = format_turkish_date(job.application_end)
    short_city = _compact_city(pos.city)
    ilan_url, basvuru_url, edevlet_url, iln_no = extract_job_links_and_meta(job)

    inst_line = f"🏢 {html.escape(inst)}" + (f" · <code>{html.escape(iln_no)}</code>" if iln_no else "")
    meta_bits: list[str] = []
    if short_city:
        meta_bits.append(f"📍 {html.escape(short_city)}")
    meta_bits.append(f"📅 {html.escape(deadline)}")

    safe_ilan_url, safe_ilan_lbl = browser_safe_ilan_link(job, ilan_url, short_label=True)
    apply_target = edevlet_url or basvuru_url
    link_parts: list[str] = []
    if safe_ilan_url:
        link_parts.append(f'<a href="{html.escape(safe_ilan_url, quote=True)}">{html.escape(safe_ilan_lbl)}</a>')
    if apply_target:
        link_parts.append(f'<a href="{html.escape(apply_target, quote=True)}">Başvuru</a>')

    lines = [
        f"⏰ <b>SON BAŞVURU HATIRLATICI — {html.escape(time_label)}</b>",
        "━━━━━━━━━━━━━━━━━━━━━",
        f"<b>📌 {html.escape(display_title)}</b>",
        inst_line,
        " · ".join(meta_bits),
    ]
    if link_parts:
        lines.append("🔗 " + " · ".join(link_parts))

    lines.append("\n<i>Başvurduysanız aşağıdaki ✅ Başvurdum düğmesiyle hatırlatıcıyı kapatabilirsiniz.</i>")

    rows: list[list[InlineKeyboardButton]] = []
    if is_sbb_job(job) and job.id is not None and user_id is not None:
        rows.append([InlineKeyboardButton("📄 Resmî PDF'i İndir", callback_data=f"ilan_pdf:{user_id}:{job.id}")])
    if pos.id is not None:
        rows.append([InlineKeyboardButton("📋 Şartların tamamı", callback_data=f"sart:{str(pos.id)[:50]}")])
        if user_id is not None:
            rows.append(
                build_position_action_buttons(
                    user_id=user_id,
                    pos_id=pos.id,
                    active_actions=active_actions or set(),
                    origin="notif",
                )
            )
    keyboard = InlineKeyboardMarkup(rows) if rows else None
    return "\n".join(lines), keyboard


def _hours_until_deadline(
    application_end: str | None,
    now: datetime.datetime | None = None,
) -> float | None:
    """Return hours remaining until application_end (or None if unparseable)."""
    if not application_end or not str(application_end).strip():
        return None
    s = str(application_end).strip()
    try:
        if len(s) == 10 and s[4] == "-" and s[7] == "-":
            end_dt = datetime.datetime.fromisoformat(f"{s}T23:59:59")
        else:
            end_dt = datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None)
    except ValueError:
        return None
    ref = (now or datetime.datetime.now()).replace(tzinfo=None)
    return (end_dt - ref).total_seconds() / 3600.0


def format_job_change_message(job: Job, event: JobChangeEvent) -> str:
    """Format a compact Telegram alert when a tracked/matched job's deadline or quota changes."""
    inst = _pretty_institution(job.institution)
    title = clean_display_title(job.title)
    ilan_url, basvuru_url, edevlet_url, iln_no = extract_job_links_and_meta(job)

    if event.change_type == "deadline_changed":
        banner = "🔄 <b>İLAN GÜNCELLENDİ — SON BAŞVURU TARİHİ DEĞİŞTİ!</b>"
        old_s = format_turkish_date(event.old_value)
        new_s = format_turkish_date(event.new_value)
        diff_line = f"📅 {html.escape(old_s)} ➡️ <b>{html.escape(new_s)}</b>"
    else:
        banner = "🔄 <b>İLAN GÜNCELLENDİ — KONTENJAN DEĞİŞTİ!</b>"
        diff_line = f"👥 Kontenjan: {html.escape(str(event.old_value or '-'))} ➡️ <b>{html.escape(str(event.new_value or '-'))}</b>"

    inst_line = f"🏢 {html.escape(inst)}" + (f" · <code>{html.escape(iln_no)}</code>" if iln_no else "")
    safe_ilan_url, safe_ilan_lbl = browser_safe_ilan_link(job, ilan_url, short_label=True)
    apply_target = edevlet_url or basvuru_url
    link_parts: list[str] = []
    if safe_ilan_url:
        link_parts.append(f'<a href="{html.escape(safe_ilan_url, quote=True)}">{html.escape(safe_ilan_lbl)}</a>')
    if apply_target:
        link_parts.append(f'<a href="{html.escape(apply_target, quote=True)}">Başvuru</a>')

    lines = [
        banner,
        "━━━━━━━━━━━━━━━━━━━━━",
        f"<b>📌 {html.escape(title)}</b>",
        inst_line,
        diff_line,
    ]
    if link_parts:
        lines.append("🔗 " + " · ".join(link_parts))
    return "\n".join(lines)


class NotificationService:
    """Evaluates pending active job notifications, deadline reminders, job changes, and digests."""

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = db_path
        self.notif_repo = NotificationRepository(db_path)
        self.action_repo = PositionActionRepository(db_path)
        self.extras_repo = UserExtrasRepository(db_path)
        self.user_repo = UserRepository(db_path)
        self.ilanlar_service = IlanlarService(db_path)

    def find_pending_notifications(
        self,
        user_id: int,
        now: datetime.datetime | None = None,
    ) -> list[tuple[Job, JobPosition, MatchResult]]:
        """Return active matched (and optionally uncertain) non-hidden, non-blacklisted positions not yet delivered."""
        profile = self.user_repo.get_profile(user_id)
        if not profile:
            return []

        settings = self.notif_repo.get_settings(user_id)
        already_sent = self.notif_repo.get_notified_position_ids(user_id)
        hidden_keys = self.action_repo.get_user_actions(user_id)["hidden"]
        try:
            exclude_kws = self.extras_repo.get_keyword_filters(user_id)["exclude"]
        except Exception:
            exclude_kws = []

        matched, unverified, _, _, _ = self.ilanlar_service.evaluate_all_jobs(profile, now=now)

        candidates = list(matched)
        if settings.include_uncertain:
            candidates.extend(unverified)

        pending: list[tuple[Job, JobPosition, MatchResult]] = []
        for job, pos, res in candidates:
            pos_key = position_action_key(job, pos)
            if pos_key in hidden_keys or pos_key in already_sent or matches_any_keyword(job, pos, exclude_kws):
                continue
            pending.append((job, pos, res))
        return pending

    def find_pending_deadline_reminders(
        self,
        user_id: int,
        hours_ahead: float = 48.0,
        now: datetime.datetime | None = None,
        reminder_window: str = "48h",
    ) -> list[tuple[Job, JobPosition, float]]:
        """Find matched or saved positions closing within hours_ahead not yet reminded, hidden, blacklisted, or applied."""
        profile = self.user_repo.get_profile(user_id)
        if not profile:
            return []

        settings = self.notif_repo.get_settings(user_id)
        if not settings.remind_deadline:
            return []

        already_reminded = self.notif_repo.get_reminded_position_ids(user_id, reminder_window=reminder_window)
        actions = self.action_repo.get_user_actions(user_id)
        saved_keys = actions["saved"]
        hidden_keys = actions["hidden"]
        applied_keys = actions["applied"]
        try:
            exclude_kws = self.extras_repo.get_keyword_filters(user_id)["exclude"]
        except Exception:
            exclude_kws = []

        matched, unverified, incompatible, _, _ = self.ilanlar_service.evaluate_all_jobs(profile, now=now)

        seen_keys: set[str] = set()
        candidates: list[tuple[Job, JobPosition]] = []
        for job, pos, _ in matched:
            k = position_action_key(job, pos)
            if k not in seen_keys and not matches_any_keyword(job, pos, exclude_kws):
                seen_keys.add(k)
                candidates.append((job, pos))
        # Also include explicitly saved (⭐) positions even if uncertain/other
        for job, pos, _ in (unverified + incompatible):
            k = position_action_key(job, pos)
            if k in saved_keys and k not in seen_keys:
                seen_keys.add(k)
                candidates.append((job, pos))

        pending: list[tuple[Job, JobPosition, float]] = []
        for job, pos in candidates:
            pos_key = position_action_key(job, pos)
            if pos_key in hidden_keys or pos_key in applied_keys or pos_key in already_reminded:
                continue
            hours_left = _hours_until_deadline(job.application_end, now=now)
            if hours_left is not None and 0.0 < hours_left <= hours_ahead:
                pending.append((job, pos, hours_left))
        return pending

    async def dispatch_for_user(
        self,
        bot: Any,
        user_id: int,
        now: datetime.datetime | None = None,
        max_per_run: int = 10,
    ) -> int:
        """Send up to max_per_run pending notifications to user_id and record deliveries."""
        pending = self.find_pending_notifications(user_id, now=now)
        if not pending:
            return 0

        actions = self.action_repo.get_user_actions(user_id)
        sent = 0
        for job, pos, res in pending[:max_per_run]:
            pos_key = position_action_key(job, pos)
            active_acts = {a for a, keys in actions.items() if pos_key in keys}
            text, markup = format_notification_message(
                job, pos, res, is_test=False, user_id=user_id, active_actions=active_acts
            )
            try:
                await bot.send_message(
                    chat_id=user_id,
                    text=text,
                    reply_markup=markup,
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )
                self.notif_repo.record_delivery(user_id, pos_key, res.status.value)
                sent += 1
            except Forbidden:
                logger.warning("User %s blocked the bot; disabling automatic notifications.", user_id)
                self.notif_repo.set_settings(user_id, enabled=False)
                break
            except TelegramError as exc:
                logger.warning("Notification delivery failed for user %s: %s", user_id, type(exc).__name__)
                break

        return sent

    async def dispatch_deadline_reminders_for_user(
        self,
        bot: Any,
        user_id: int,
        now: datetime.datetime | None = None,
        hours_ahead: float = 48.0,
        max_per_run: int = 10,
        reminder_window: str = "48h",
    ) -> int:
        """Send deadline warning notifications for matched/saved jobs closing within hours_ahead."""
        pending = self.find_pending_deadline_reminders(
            user_id,
            hours_ahead=hours_ahead,
            now=now,
            reminder_window=reminder_window,
        )
        if not pending:
            return 0

        actions = self.action_repo.get_user_actions(user_id)
        sent = 0
        for job, pos, hours_left in pending[:max_per_run]:
            pos_key = position_action_key(job, pos)
            active_acts = {a for a, keys in actions.items() if pos_key in keys}
            text, markup = format_deadline_reminder_message(
                job,
                pos,
                hours_left,
                user_id=user_id,
                active_actions=active_acts,
            )
            try:
                await bot.send_message(
                    chat_id=user_id,
                    text=text,
                    reply_markup=markup,
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )
                self.notif_repo.record_deadline_reminder(user_id, pos_key, reminder_window=reminder_window)
                sent += 1
            except Forbidden:
                logger.warning("User %s blocked the bot; disabling automatic notifications.", user_id)
                self.notif_repo.set_settings(user_id, enabled=False)
                break
            except TelegramError as exc:
                logger.warning("Deadline reminder delivery failed for user %s: %s", user_id, type(exc).__name__)
                break

        return sent

    async def dispatch_job_change_notifications_for_user(
        self,
        bot: Any,
        user_id: int,
        now: datetime.datetime | None = None,
        max_per_run: int = 10,
    ) -> int:
        """Notify user about deadline extensions or quota changes on matched, saved, or applied jobs."""
        profile = self.user_repo.get_profile(user_id)
        if not profile:
            return 0
        try:
            events = self.extras_repo.list_unnotified_change_events(user_id)
        except Exception:
            return 0
        if not events:
            return 0

        actions = self.action_repo.get_user_actions(user_id)
        tracked_pos_keys = actions["saved"] | actions["applied"]
        hidden_keys = actions["hidden"]
        matched, unverified, incompatible, _, _ = self.ilanlar_service.evaluate_all_jobs(profile, now=now)

        relevant_jobs: dict[str, Job] = {}
        for job, pos, _ in matched:
            if position_action_key(job, pos) not in hidden_keys:
                relevant_jobs[job.source_job_id] = job
        for job, pos, _ in (unverified + incompatible):
            if position_action_key(job, pos) in tracked_pos_keys:
                relevant_jobs[job.source_job_id] = job

        sent = 0
        for ev in events:
            if sent >= max_per_run:
                break
            job = relevant_jobs.get(ev.source_job_id)
            if job is None:
                continue
            text = format_job_change_message(job, ev)
            try:
                await bot.send_message(
                    chat_id=user_id,
                    text=text,
                    parse_mode="HTML",
                    disable_web_page_preview=True,
                )
                self.extras_repo.record_change_delivery(user_id, ev.id)
                sent += 1
            except Forbidden:
                logger.warning("User %s blocked the bot; disabling automatic notifications.", user_id)
                self.notif_repo.set_settings(user_id, enabled=False)
                break
            except TelegramError as exc:
                logger.warning("Job change notification failed for user %s: %s", user_id, type(exc).__name__)
                break
        return sent

    def build_digest_message(
        self,
        user_id: int,
        now: datetime.datetime | None = None,
        title_banner: str = "📰 <b>KAMUDAN İLAN ÖZET BÜLTENİ</b>",
    ) -> tuple[str, InlineKeyboardMarkup] | None:
        """Build a concise executive digest covering matches, new jobs, urgent deadlines, and near-misses."""
        profile = self.user_repo.get_profile(user_id)
        if not profile:
            return None

        matched, unverified, incompatible, _, _ = self.ilanlar_service.evaluate_all_jobs(profile, now=now)
        actions = self.action_repo.get_user_actions(user_id)
        hidden_keys = actions["hidden"]
        saved_keys = actions["saved"]
        applied_keys = actions["applied"]
        try:
            exclude_kws = self.extras_repo.get_keyword_filters(user_id)["exclude"]
        except Exception:
            exclude_kws = []

        visible_matched = [
            (j, p, r)
            for j, p, r in matched
            if position_action_key(j, p) not in hidden_keys and not matches_any_keyword(j, p, exclude_kws)
        ]
        visible_unverified = [
            (j, p, r)
            for j, p, r in unverified
            if position_action_key(j, p) not in hidden_keys and not matches_any_keyword(j, p, exclude_kws)
        ]
        near_misses = [
            (j, p, r)
            for j, p, r in incompatible
            if getattr(r, "near_miss_reasons", None)
            and position_action_key(j, p) not in hidden_keys
            and not matches_any_keyword(j, p, exclude_kws)
        ]
        recent_matched = [(j, p, r) for j, p, r in visible_matched if _is_job_recent(j, now=now, days=7)]

        urgent: list[tuple[Job, JobPosition, float]] = []
        seen_urgent: set[str] = set()
        for j, p, _ in visible_matched:
            k = position_action_key(j, p)
            if k in applied_keys or k in seen_urgent:
                continue
            hrs = _hours_until_deadline(j.application_end, now=now)
            if hrs is not None and 0.0 < hrs <= 72.0:
                seen_urgent.add(k)
                urgent.append((j, p, hrs))

        all_active_keys = {position_action_key(j, p) for j, p, _ in (matched + unverified + incompatible)}
        lines = [
            title_banner,
            "━━━━━━━━━━━━━━━━━━━━━",
            f"🟢 <b>Eşleşen Aktif Pozisyon:</b> {len(visible_matched)}",
            f"🟡 <b>Doğrulanamayan:</b> {len(visible_unverified)}",
            f"💡 <b>Yakın İlanlar (… olsaydı):</b> {len(near_misses)}",
            f"⭐ <b>Kayıtlı:</b> {len(saved_keys & all_active_keys)}  |  ✅ <b>Başvurulan:</b> {len(applied_keys & all_active_keys)}",
        ]

        if urgent:
            lines.append("\n⏰ <b>Yaklaşan Son Başvurular (72 saat içinde):</b>")
            for j, p, hrs in urgent[:5]:
                t = clean_display_title(p.advertisement_title or p.title)
                lines.append(
                    f"• <b>{html.escape(t)}</b> ({html.escape(j.institution or '-')}) — <i>~{max(1, int(round(hrs)))} saat kaldı</i>"
                )

        if recent_matched:
            lines.append(f"\n🆕 <b>Son 7 Günde Açılan Eşleşenler ({len(recent_matched)}):</b>")
            for j, p, _ in recent_matched[:5]:
                t = clean_display_title(p.advertisement_title or p.title)
                lines.append(f"• <b>{html.escape(t)}</b> — {html.escape(j.institution or '-')}")

        if near_misses:
            lines.append(f"\n💡 <b>Sadece Ek Şartla Kaçırdıklarınız ({len(near_misses)}):</b>")
            for j, p, r in near_misses[:3]:
                t = clean_display_title(p.advertisement_title or p.title)
                reason = r.near_miss_reasons[0]
                lines.append(f"• <b>{html.escape(t)}</b>: <i>{html.escape(reason)}</i>")

        kb = InlineKeyboardMarkup(
            [
                [
                    InlineKeyboardButton("📢 İlanları Aç", callback_data="menu:jobs"),
                    InlineKeyboardButton("📅 Takvim (.ics)", callback_data="menu:takvim"),
                ],
                [InlineKeyboardButton("🔔 Bildirim & Bülten Ayarları", callback_data="menu:bildirim")],
            ]
        )
        return "\n".join(lines), kb

    def is_digest_due(self, settings: NotificationSettings, now: datetime.datetime | None = None) -> bool:
        """Check if a scheduled daily (20:00) or weekly (Sunday 20:00) digest is due now."""
        if settings.digest_mode not in ("daily", "weekly"):
            return False
        ref = (now or datetime.datetime.now()).replace(tzinfo=None)
        if ref.hour < 20:
            return False
        if settings.digest_mode == "weekly" and ref.weekday() != 6:  # 6 = Sunday
            return False

        if settings.last_digest_at:
            try:
                last_dt = datetime.datetime.fromisoformat(
                    settings.last_digest_at.replace("Z", "+00:00")
                ).replace(tzinfo=None)
                if settings.digest_mode == "daily" and last_dt.date() == ref.date():
                    return False
                if settings.digest_mode == "weekly" and (ref - last_dt).total_seconds() < 5 * 86400:
                    return False
            except ValueError:
                pass
        return True

    async def dispatch_due_digest_for_user(
        self,
        bot: Any,
        user_id: int,
        now: datetime.datetime | None = None,
    ) -> bool:
        """Send scheduled daily/weekly digest if due and record last_digest_at."""
        settings = self.notif_repo.get_settings(user_id)
        if not self.is_digest_due(settings, now=now):
            return False
        banner = (
            "📰 <b>HAFTALIK KAMUDAN ÖZET BÜLTENİ</b>"
            if settings.digest_mode == "weekly"
            else "📰 <b>GÜNLÜK KAMUDAN ÖZET BÜLTENİ</b>"
        )
        built = self.build_digest_message(user_id, now=now, title_banner=banner)
        if not built:
            return False
        text, kb = built
        try:
            await bot.send_message(
                chat_id=user_id,
                text=text,
                reply_markup=kb,
                parse_mode="HTML",
                disable_web_page_preview=True,
            )
            stamp = (now or datetime.datetime.now(datetime.timezone.utc)).isoformat()
            self.notif_repo.set_settings(user_id, last_digest_at=stamp)
            return True
        except Forbidden:
            self.notif_repo.set_settings(user_id, enabled=False, digest_mode="off")
            return False
        except TelegramError as exc:
            logger.warning("Digest delivery failed for user %s: %s", user_id, type(exc).__name__)
            return False

    async def dispatch_all_pending(
        self,
        bot: Any,
        now: datetime.datetime | None = None,
        max_per_user: int = 10,
    ) -> dict[str, int]:
        """Dispatch pending notifications, deadline reminders, job change alerts, and due digests."""
        user_ids = self.notif_repo.list_enabled_user_ids()
        total_sent = 0
        errors = 0
        for uid in user_ids:
            try:
                total_sent += await self.dispatch_for_user(bot, uid, now=now, max_per_run=max_per_user)
                if self.notif_repo.get_settings(uid).enabled:
                    total_sent += await self.dispatch_deadline_reminders_for_user(
                        bot, uid, now=now, max_per_run=max_per_user
                    )
                    total_sent += await self.dispatch_job_change_notifications_for_user(
                        bot, uid, now=now, max_per_run=max_per_user
                    )
            except Exception as exc:
                errors += 1
                logger.warning("Notification cycle error for user %s: %s", uid, type(exc).__name__)

        # Check scheduled daily/weekly digests (works even if instant alerts are off)
        for uid in self.notif_repo.list_digest_user_ids():
            try:
                if await self.dispatch_due_digest_for_user(bot, uid, now=now):
                    total_sent += 1
            except Exception as exc:
                errors += 1
                logger.warning("Digest cycle error for user %s: %s", uid, type(exc).__name__)

        return {
            "users_checked": len(user_ids),
            "messages_sent": total_sent,
            "errors": errors,
        }

    async def send_test_notification(
        self,
        bot: Any,
        user_id: int,
        now: datetime.datetime | None = None,
    ) -> bool:
        """Send a single live preview notification for the user's top active matching position without recording delivery."""
        profile = self.user_repo.get_profile(user_id)
        if not profile:
            return False

        matched, unverified, _, _, _ = self.ilanlar_service.evaluate_all_jobs(profile, now=now)
        sample = matched[0] if matched else (unverified[0] if unverified else None)
        if not sample:
            return False

        job, pos, res = sample
        pos_key = position_action_key(job, pos)
        active_acts = self.action_repo.get_position_actions(user_id, pos_key)
        text, markup = format_notification_message(
            job, pos, res, is_test=True, user_id=user_id, active_actions=active_acts
        )
        await bot.send_message(
            chat_id=user_id,
            text=text,
            reply_markup=markup,
            parse_mode="HTML",
            disable_web_page_preview=True,
        )
        return True
