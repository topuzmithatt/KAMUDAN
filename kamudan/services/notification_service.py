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
    build_position_action_buttons,
    clean_display_title,
    extract_job_links_and_meta,
    format_turkish_date,
)
from kamudan.models import Job, JobPosition, MatchingStatus, MatchResult
from kamudan.repositories.position_action_repository import (
    PositionActionRepository,
    position_action_key,
)
from kamudan.repositories.user_repository import UserRepository

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class NotificationSettings:
    """Per-user opt-in notification preferences."""

    user_id: int
    enabled: bool = False
    include_uncertain: bool = False
    remind_deadline: bool = True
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
            select_cols = (
                "user_id, enabled, include_uncertain, remind_deadline, updated_at"
                if has_remind
                else "user_id, enabled, include_uncertain, updated_at"
            )
            cur.execute(
                f"SELECT {select_cols} FROM user_notification_settings WHERE user_id = ?",
                (user_id,),
            )
            row = cur.fetchone()
            if not row:
                return NotificationSettings(
                    user_id=user_id,
                    enabled=False,
                    include_uncertain=False,
                    remind_deadline=True,
                )
            return NotificationSettings(
                user_id=row["user_id"],
                enabled=bool(row["enabled"]),
                include_uncertain=bool(row["include_uncertain"]),
                remind_deadline=bool(row["remind_deadline"]) if has_remind else True,
                updated_at=row["updated_at"],
            )

    def set_settings(
        self,
        user_id: int,
        enabled: bool | None = None,
        include_uncertain: bool | None = None,
        remind_deadline: bool | None = None,
    ) -> NotificationSettings:
        current = self.get_settings(user_id)
        new_enabled = current.enabled if enabled is None else bool(enabled)
        new_uncertain = current.include_uncertain if include_uncertain is None else bool(include_uncertain)
        new_remind = current.remind_deadline if remind_deadline is None else bool(remind_deadline)
        now_iso = datetime.datetime.now(datetime.timezone.utc).isoformat()

        with get_db_connection(self.db_path) as conn:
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
            updated_at=now_iso,
        )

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
    inst = (job.institution or "belirtilmemiş").strip()
    deadline = format_turkish_date(job.application_end)
    city = (pos.city or "belirtilmemiş").strip()
    quota = str(pos.quota) if pos.quota is not None else "belirtilmemiş"
    ilan_url, basvuru_url, edevlet_url, iln_no = extract_job_links_and_meta(job)

    lines = [
        banner,
        "━━━━━━━━━━━━━━━━━━━━━",
        f"📌 <b>{html.escape(display_title)}</b>",
    ]
    if iln_no:
        lines.append(f"🆔 <b>İlan No:</b> {html.escape(iln_no)}")
    lines.extend(
        [
            f"🏢 <b>Kurum:</b> {html.escape(inst)}",
            f"📅 <b>Son Başvuru:</b> {html.escape(deadline)}",
            f"📍 <b>İl:</b> {html.escape(city)}",
            f"👥 <b>Kontenjan:</b> {html.escape(quota)}",
            f'🔗 <a href="{html.escape(ilan_url, quote=True)}">İlan Sayfası</a>',
        ]
    )
    if edevlet_url:
        lines.append(f'🔗 <a href="{html.escape(edevlet_url, quote=True)}">e-Devlet Başvurusu</a>')
    elif basvuru_url:
        lines.append(f'🔗 <a href="{html.escape(basvuru_url, quote=True)}">Başvuru Bağlantısı</a>')

    if res.explanation:
        lines.append(f"💬 {html.escape(res.explanation)}")

    if is_test:
        lines.append("\n<i>Bu bir test bildirimidir; yeni ilanlar sisteme düştüğünde benzer kartlarla otomatik haber alırsınız.</i>")

    rows: list[list[InlineKeyboardButton]] = []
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
    inst = (job.institution or "belirtilmemiş").strip()
    deadline = format_turkish_date(job.application_end)
    city = (pos.city or "belirtilmemiş").strip()
    ilan_url, basvuru_url, edevlet_url, iln_no = extract_job_links_and_meta(job)

    lines = [
        f"⏰ <b>SON BAŞVURU HATIRLATICI — {html.escape(time_label)}</b>",
        "━━━━━━━━━━━━━━━━━━━━━",
        f"📌 <b>{html.escape(display_title)}</b>",
    ]
    if iln_no:
        lines.append(f"🆔 <b>İlan No:</b> {html.escape(iln_no)}")
    lines.extend(
        [
            f"🏢 <b>Kurum:</b> {html.escape(inst)}",
            f"📅 <b>Son Başvuru:</b> {html.escape(deadline)}",
            f"📍 <b>İl:</b> {html.escape(city)}",
            f'🔗 <a href="{html.escape(ilan_url, quote=True)}">İlan Sayfası</a>',
        ]
    )
    if edevlet_url:
        lines.append(f'🔗 <a href="{html.escape(edevlet_url, quote=True)}">e-Devlet Başvurusu</a>')
    elif basvuru_url:
        lines.append(f'🔗 <a href="{html.escape(basvuru_url, quote=True)}">Başvuru Bağlantısı</a>')

    lines.append("\n<i>Başvuru yaptıysanız aşağıdaki ✅ Başvurdum düğmesine basarak hatırlatıcıyı kapatabilirsiniz.</i>")

    rows: list[list[InlineKeyboardButton]] = []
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


class NotificationService:
    """Evaluates pending active job notifications per user and dispatches them via Telegram Bot API."""

    def __init__(self, db_path: str | None = None) -> None:
        self.db_path = db_path
        self.notif_repo = NotificationRepository(db_path)
        self.action_repo = PositionActionRepository(db_path)
        self.user_repo = UserRepository(db_path)
        self.ilanlar_service = IlanlarService(db_path)

    def find_pending_notifications(
        self,
        user_id: int,
        now: datetime.datetime | None = None,
    ) -> list[tuple[Job, JobPosition, MatchResult]]:
        """Return active matched (and optionally uncertain) non-hidden positions not yet delivered."""
        profile = self.user_repo.get_profile(user_id)
        if not profile:
            return []

        settings = self.notif_repo.get_settings(user_id)
        already_sent = self.notif_repo.get_notified_position_ids(user_id)
        hidden_keys = self.action_repo.get_user_actions(user_id)["hidden"]

        matched, unverified, _, _, _ = self.ilanlar_service.evaluate_all_jobs(profile, now=now)

        candidates = list(matched)
        if settings.include_uncertain:
            candidates.extend(unverified)

        pending: list[tuple[Job, JobPosition, MatchResult]] = []
        for job, pos, res in candidates:
            pos_key = position_action_key(job, pos)
            if pos_key in hidden_keys or pos_key in already_sent:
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
        """Find matched or saved positions closing within hours_ahead not yet reminded, hidden, or applied."""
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

        matched, unverified, incompatible, _, _ = self.ilanlar_service.evaluate_all_jobs(profile, now=now)

        seen_keys: set[str] = set()
        candidates: list[tuple[Job, JobPosition]] = []
        for job, pos, _ in matched:
            k = position_action_key(job, pos)
            if k not in seen_keys:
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

    async def dispatch_all_pending(
        self,
        bot: Any,
        now: datetime.datetime | None = None,
        max_per_user: int = 10,
    ) -> dict[str, int]:
        """Dispatch pending notifications and deadline reminders for all subscribed users."""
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
            except Exception as exc:
                errors += 1
                logger.warning("Notification cycle error for user %s: %s", uid, type(exc).__name__)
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
