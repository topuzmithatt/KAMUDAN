"""Tests for Stage 16: Live Telegram UX fixes and opt-in automatic notifications (/bildirim)."""

from __future__ import annotations

import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from telegram import CallbackQuery, Message, Update, User
from telegram.error import Forbidden
from telegram.ext import CallbackQueryHandler, CommandHandler

from kamudan.bot import build_application
from kamudan.database import get_db_connection, init_db
from kamudan.handlers.bildirim_handler import bildirim_callback_handler, bildirim_command
from kamudan.handlers.durum_handler import (
    cancel_edit,
    finalize_edit,
    get_durum_conversation_handler,
)
from kamudan.handlers.ilanlar_handler import (
    format_all_conditions_message,
    split_telegram_message,
)
from kamudan.handlers.profile_handler import get_profile_conversation_handler
from kamudan.keyboards.profile_keyboards import get_main_menu_keyboard
from kamudan.models import (
    Job,
    JobPosition,
    MatchingStatus,
    MatchResult,
    Profile,
    UncontrolledCondition,
    UserCity,
    UserKPSS,
    UserProgram,
    UserQualificationCode,
)
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.user_repository import UserRepository
from kamudan.scrapers.live_fetcher import validate_write_target
from kamudan.services.notification_service import (
    NotificationRepository,
    NotificationService,
    format_notification_message,
)


def _make_update_message(user_id: int, text: str = "/bildirim") -> Update:
    update = MagicMock(spec=Update)
    user = MagicMock(spec=User)
    user.id = user_id
    user.username = f"u_{user_id}"
    user.first_name = "Test"
    user.last_name = "User"

    msg = MagicMock(spec=Message)
    msg.text = text
    msg.reply_text = AsyncMock()

    update.effective_user = user
    update.message = msg
    update.callback_query = None
    return update


def _make_update_callback(user_id: int, data: str) -> Update:
    update = MagicMock(spec=Update)
    user = MagicMock(spec=User)
    user.id = user_id
    user.username = f"u_{user_id}"
    user.first_name = "Test"
    user.last_name = "User"

    query = MagicMock(spec=CallbackQuery)
    query.data = data
    query.answer = AsyncMock()
    query.edit_message_text = AsyncMock()
    query.message = MagicMock(spec=Message)
    query.message.reply_text = AsyncMock()

    update.effective_user = user
    update.callback_query = query
    update.message = None
    return update


def _make_context() -> MagicMock:
    ctx = MagicMock()
    ctx.user_data = {}
    ctx.bot = MagicMock()
    ctx.bot.send_message = AsyncMock()
    return ctx


def _seed_user_and_jobs(db_path: str, user_id: int = 1001) -> tuple[Profile, Job]:
    """Create a user profile (onlisans, Bilgisayar Programcılığı, 2026 P93=82.54) and 2 active positions."""
    user_repo = UserRepository(db_path)
    user_repo.get_or_create_user(user_id, "tester", "Test", "User")
    profile = Profile(
        user_id=user_id,
        education_level="onlisans",
        allow_general=True,
        programs=[UserProgram(user_id=user_id, program_name="Bilgisayar Programcılığı")],
        qualification_codes=[
            UserQualificationCode(user_id=user_id, code="3001", source_type="general_2001_3001_4001"),
            UserQualificationCode(user_id=user_id, code="3249", source_type="program"),
        ],
        kpss_records=[UserKPSS(user_id=user_id, kpss_year=2026, kpss_type="P93", kpss_score=82.54)],
        cities=[UserCity(user_id=user_id, city_name="TÜMÜ", is_all=True)],
    )
    user_repo.save_profile(profile)

    future_end = (datetime.datetime.now() + datetime.timedelta(days=15)).strftime("%Y-%m-%dT23:59:00")
    job = Job(
        source_job_id="guid-stage16-job1",
        title="TEKNİKER ALIM İLANI",
        institution="ÖRNEK KURUM BAŞKANLIĞI",
        source_hash="hash-stage16-job1",
        raw_data="{}",
        application_end=future_end,
        link="https://kariyerkapisi.gov.tr/IlanDetay?i=guid-stage16-job1",
        ilan_no="ILN99990001",
        positions=[
            JobPosition(
                source_position_id="pos-match-1",
                title="TEKNİKER (BİLGİSAYAR)",
                advertisement_title="SÖZLEŞMELİ TEKNİKER (BİLGİSAYAR)",
                city="ANKARA",
                quota=3,
                education_level="onlisans",
                qualification_codes=["3249"],
                kpss_required=True,
                kpss_year=2026,
                kpss_type="P93",
                kpss_min_score=70.0,
            ),
            JobPosition(
                source_position_id="pos-uncertain-2",
                title="TEKNİKER (MAKİNE)",
                advertisement_title="TEKNİKER (MAKİNE)",
                city="KARS",
                quota=1,
                education_level="onlisans",
                is_education_unresolved=True,
                kpss_required=True,
                kpss_year=2026,
                kpss_type="P93",
                kpss_min_score=70.0,
            ),
        ],
    )
    job_repo = JobRepository(db_path)
    job_repo.upsert_job(job, job.positions)
    return profile, job


# ---------------------------------------------------------------------------
# 1. Live Telegram UX Fix Tests
# ---------------------------------------------------------------------------


def test_conversation_handlers_allow_reentry() -> None:
    """Fix #1: Both /durum and /profil ConversationHandlers must allow reentry."""
    assert get_durum_conversation_handler().allow_reentry is True
    assert get_profile_conversation_handler().allow_reentry is True


def test_split_telegram_message_preserves_card_boundaries_and_section_headers() -> None:
    """Fix #2: Never split inside a job card; keep section headers attached to the card that follows."""
    header = "📋 <b>KAMU PERSONELİ ALIM İLANLARI</b>\n<b>Özet:</b> 2 Eşleşen, 1 Doğrulanamayan\n<b>🟢 Eşleşenler (2)</b>"
    card1 = "━━━━━━━━━━━━━━━━━━━━━\n<b>1. İLAN BİR</b>\n" + ("Detay satırı A\n" * 18)
    card2 = "━━━━━━━━━━━━━━━━━━━━━\n<b>2. İLAN İKİ</b>\n" + ("Detay satırı B\n" * 18)
    sec2 = "<b>🟡 Doğrulanamayanlar (1)</b>"
    card3 = (
        "━━━━━━━━━━━━━━━━━━━━━\n"
        "<b>3. TEKNİKER (MAKİNE)</b>\n"
        "🔗 <a href=\"https://a\">İlan Sayfası</a>\n"
        "🔗 <a href=\"https://b\">e-Devlet Başvurusu</a>\n"
        "💬 Açıklama satırı"
    )
    full_text = "\n".join([header, card1, card2, sec2, card3])

    chunks = split_telegram_message(full_text, max_length=700)
    assert len(chunks) >= 2
    for chunk in chunks:
        assert len(chunk) <= 700
        # Section heading should never sit orphaned at the very end of a chunk
        assert not chunk.rstrip().endswith("<b>🟡 Doğrulanamayanlar (1)</b>")

    # Card 3 must remain intact in the same chunk as its section heading
    card3_chunks = [c for c in chunks if "TEKNİKER (MAKİNE)" in c]
    assert len(card3_chunks) == 1
    assert "<b>🟡 Doğrulanamayanlar (1)</b>" in card3_chunks[0]
    assert "İlan Sayfası" in card3_chunks[0]
    assert "e-Devlet Başvurusu" in card3_chunks[0]


@pytest.mark.asyncio
async def test_durum_finalize_and_cancel_no_double_profile_heading(tmp_path: Path, monkeypatch) -> None:
    """Fix #3: finalize_edit and cancel_edit must not stack 'Güncel/Mevcut Profiliniz' twice."""
    db_file = str(tmp_path / "ux3.sqlite3")
    init_db(db_file)
    monkeypatch.setattr("kamudan.database.KAMUDAN_DB", Path(db_file))
    monkeypatch.setattr("kamudan.config.KAMUDAN_DB", Path(db_file))

    profile, _ = _seed_user_and_jobs(db_file, user_id=2001)
    ctx = _make_context()
    ctx.user_data["current_profile"] = profile

    upd_msg = _make_update_message(2001, "82.54")
    await finalize_edit(upd_msg, ctx, "KPSS sınav kaydınız başarıyla güncellendi.")
    sent_text = upd_msg.message.reply_text.call_args.args[0]
    assert "Güncel Profiliniz" not in sent_text
    assert sent_text.count("Mevcut Profiliniz") == 1

    upd_cb = _make_update_callback(2001, "cancel:edit")
    await cancel_edit(upd_cb, ctx)
    cancel_text = upd_cb.callback_query.edit_message_text.call_args.args[0]
    assert cancel_text.count("Mevcut Profiliniz") == 1


def test_profile_handler_has_no_hardcoded_2024_example() -> None:
    """Fix #4: KPSS year prompts must use dynamic current year instead of hardcoded 'Örn: 2024'."""
    src = (Path(__file__).resolve().parent.parent / "kamudan" / "handlers" / "profile_handler.py").read_text(
        encoding="utf-8"
    )
    assert "Örn: 2024" not in src
    assert "Örn: {curr_year}" in src


def test_format_all_conditions_cleans_double_bullets_and_bare_headings() -> None:
    """Fix #5: Unparsed conditions must strip '- ' prefixes and drop bare section headings."""
    job = Job(
        source_job_id="g1",
        title="TEST",
        institution="GELİR İDARESİ BAŞKANLIĞI",
        source_hash="h1",
        raw_data="{}",
        ilan_no="ILN00003026",
    )
    pos = JobPosition(
        id=42,
        title="SÖZLEŞMELİ TEKNİKER (BİLGİSAYAR)",
        uncontrolled_conditions=[
            UncontrolledCondition(type="yas", raw_text="Yaş Şartı (en fazla 35 yaş)"),
            UncontrolledCondition(type="ayristirilamayan", raw_text="SINAV BAŞVURU ŞARTLARI"),
            UncontrolledCondition(type="ayristirilamayan", raw_text="Genel Şartlar"),
            UncontrolledCondition(
                type="ayristirilamayan",
                raw_text="- 657 sayılı Devlet Memurları Kanununun 48 inci maddesinin (A) bendinde yer alan genel şartları taşımak",
            ),
            UncontrolledCondition(type="ayristirilamayan", raw_text="• - Süresi içinde başvuru yapmış olmak."),
            UncontrolledCondition(type="ayristirilamayan", raw_text="Özel Şartlar"),
            UncontrolledCondition(type="ayristirilamayan", raw_text="- Tekniker (Bilgisayar) pozisyonu için"),
        ],
    )
    text = format_all_conditions_message(job, pos)
    assert "• - " not in text
    assert "SINAV BAŞVURU ŞARTLARI" not in text
    assert "Genel Şartlar" not in text
    assert "Özel Şartlar" not in text
    assert "pozisyonu için" not in text
    assert "• 657 sayılı Devlet Memurları Kanununun 48 inci maddesinin (A) bendinde yer alan genel şartları taşımak" in text
    assert "• Süresi içinde başvuru yapmış olmak." in text
    assert "• Yaş Şartı (en fazla 35 yaş)" in text


# ---------------------------------------------------------------------------
# 2. Schema v6 + Notification Repository & Service Tests
# ---------------------------------------------------------------------------


def test_migration_v6_idempotent_and_compatible_with_live_fetcher(tmp_path: Path) -> None:
    """Migration v6 creates notification tables idempotently and passes v5+ schema validation."""
    db_file = tmp_path / "v6_test.sqlite3"
    init_db(str(db_file))
    init_db(str(db_file))  # Idempotent re-run

    with get_db_connection(str(db_file), read_only=True) as conn:
        cur = conn.cursor()
        cur.execute("SELECT MAX(version) FROM schema_migrations")
        assert cur.fetchone()[0] >= 6
        cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
        tables = {r[0] for r in cur.fetchall()}
        assert "user_notification_settings" in tables
        assert "notification_deliveries" in tables

    valid, err = validate_write_target(str(db_file), allow_production=True)
    assert valid is True
    assert err is None


@pytest.mark.asyncio
async def test_notification_service_deduplication_and_uncertain_toggle(tmp_path: Path) -> None:
    """Opt-in dispatch sends matched items once, respects include_uncertain, and deduplicates."""
    db_file = str(tmp_path / "notif_svc.sqlite3")
    init_db(db_file)
    _seed_user_and_jobs(db_file, user_id=3001)

    repo = NotificationRepository(db_file)
    svc = NotificationService(db_file)
    bot = MagicMock()
    bot.send_message = AsyncMock()

    # Default opt-in is OFF -> dispatch_all_pending sends nothing
    assert repo.get_settings(3001).enabled is False
    summary0 = await svc.dispatch_all_pending(bot)
    assert summary0 == {"users_checked": 0, "messages_sent": 0, "errors": 0}
    bot.send_message.assert_not_awaited()

    # Enable notifications (include_uncertain=False by default) -> sends only 1 matched position
    repo.set_settings(3001, enabled=True)
    summary1 = await svc.dispatch_all_pending(bot)
    assert summary1 == {"users_checked": 1, "messages_sent": 1, "errors": 0}
    assert repo.count_deliveries(3001) == 1
    sent_html = bot.send_message.call_args.kwargs["text"]
    assert "YENİ EŞLEŞEN İLAN" in sent_html
    assert "TEKNİKER (BİLGİSAYAR)" in sent_html

    # Second run -> deduplicated, 0 sent
    bot.send_message.reset_mock()
    summary2 = await svc.dispatch_all_pending(bot)
    assert summary2 == {"users_checked": 1, "messages_sent": 0, "errors": 0}
    bot.send_message.assert_not_awaited()

    # Turn on include_uncertain -> sends the 1 uncertain position only (matched one stays deduplicated)
    repo.set_settings(3001, include_uncertain=True)
    summary3 = await svc.dispatch_all_pending(bot)
    assert summary3 == {"users_checked": 1, "messages_sent": 1, "errors": 0}
    assert repo.count_deliveries(3001) == 2
    sent_html_2 = bot.send_message.call_args.kwargs["text"]
    assert "YENİ DOĞRULANAMAYAN İLAN" in sent_html_2
    assert "TEKNİKER (MAKİNE)" in sent_html_2


@pytest.mark.asyncio
async def test_notification_service_test_preview_does_not_record_delivery(tmp_path: Path) -> None:
    """send_test_notification sends a preview card without inserting into notification_deliveries."""
    db_file = str(tmp_path / "notif_test.sqlite3")
    init_db(db_file)
    _seed_user_and_jobs(db_file, user_id=3002)

    repo = NotificationRepository(db_file)
    svc = NotificationService(db_file)
    bot = MagicMock()
    bot.send_message = AsyncMock()

    sent = await svc.send_test_notification(bot, 3002)
    assert sent is True
    assert repo.count_deliveries(3002) == 0
    assert "TEST BİLDİRİMİ" in bot.send_message.call_args.kwargs["text"]


@pytest.mark.asyncio
async def test_notification_service_disables_on_forbidden(tmp_path: Path) -> None:
    """If a user blocked the bot (Forbidden), notifications are automatically disabled."""
    db_file = str(tmp_path / "notif_forbid.sqlite3")
    init_db(db_file)
    _seed_user_and_jobs(db_file, user_id=3003)

    repo = NotificationRepository(db_file)
    repo.set_settings(3003, enabled=True)
    svc = NotificationService(db_file)

    bot = MagicMock()
    bot.send_message = AsyncMock(side_effect=Forbidden("Forbidden: bot was blocked by the user"))

    sent = await svc.dispatch_for_user(bot, 3003)
    assert sent == 0
    assert repo.get_settings(3003).enabled is False
    assert repo.count_deliveries(3003) == 0


# ---------------------------------------------------------------------------
# 3. /bildirim Handler & Application Wiring Tests
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_bildirim_command_and_callbacks_end_to_end(tmp_path: Path, monkeypatch) -> None:
    """Full /bildirim UX flow: menu, toggle, toggle_uncertain, test, check_now, reset."""
    db_file = str(tmp_path / "bildirim_flow.sqlite3")
    init_db(db_file)
    monkeypatch.setattr("kamudan.database.KAMUDAN_DB", Path(db_file))
    monkeypatch.setattr("kamudan.config.KAMUDAN_DB", Path(db_file))
    _seed_user_and_jobs(db_file, user_id=4001)

    ctx = _make_context()

    # 1. /bildirim opens panel with KAPALI status
    upd_cmd = _make_update_message(4001, "/bildirim")
    await bildirim_command(upd_cmd, ctx)
    panel_text = upd_cmd.message.reply_text.call_args.args[0]
    assert "OTOMATİK İLAN BİLDİRİM AYARLARI" in panel_text
    assert "KAPALI" in panel_text

    # 2. Toggle ON
    upd_toggle = _make_update_callback(4001, "bildirim:toggle")
    await bildirim_callback_handler(upd_toggle, ctx)
    assert "AÇIK" in upd_toggle.callback_query.edit_message_text.call_args.args[0]
    assert NotificationRepository(db_file).get_settings(4001).enabled is True

    # 3. Send Test Notification (does not record delivery)
    upd_test = _make_update_callback(4001, "bildirim:test")
    await bildirim_callback_handler(upd_test, ctx)
    assert ctx.bot.send_message.await_count == 1
    assert "TEST BİLDİRİMİ" in ctx.bot.send_message.call_args.kwargs["text"]
    assert NotificationRepository(db_file).count_deliveries(4001) == 0

    # 4. Check Now -> sends 1 real match & records delivery
    ctx.bot.send_message.reset_mock()
    upd_check = _make_update_callback(4001, "bildirim:check_now")
    await bildirim_callback_handler(upd_check, ctx)
    assert ctx.bot.send_message.await_count == 1
    assert "1 yeni uygun pozisyon" in upd_check.callback_query.message.reply_text.call_args.args[0]
    assert NotificationRepository(db_file).count_deliveries(4001) == 1

    # 5. Reset history -> clears deliveries
    upd_reset = _make_update_callback(4001, "bildirim:reset")
    await bildirim_callback_handler(upd_reset, ctx)
    assert NotificationRepository(db_file).count_deliveries(4001) == 0


def test_main_menu_and_application_register_bildirim_handlers() -> None:
    """Main menu includes Bildirim Ayarları and build_application registers /bildirim + callbacks."""
    kb = get_main_menu_keyboard(has_profile=True)
    callbacks = [btn.callback_data for row in kb.inline_keyboard for btn in row]
    assert "menu:bildirim" in callbacks

    app_default = build_application(token="123456:TESTTOKEN", enable_auto_notify=False)
    handlers = app_default.handlers[0]
    cmd_names = {cmd for h in handlers if isinstance(h, CommandHandler) for cmd in h.commands}
    assert "bildirim" in cmd_names

    cb_patterns = [h.pattern.pattern for h in handlers if isinstance(h, CallbackQueryHandler) and h.pattern]
    assert any("bildirim" in p for p in cb_patterns)
    assert app_default.post_init is not None
    assert app_default.bot_data["auto_notify_enabled"] is False

    app_auto = build_application(token="123456:TESTTOKEN", enable_auto_notify=True, notify_interval_minutes=30)
    assert app_auto.post_init is not None
    assert app_auto.post_shutdown is not None
    assert app_auto.bot_data["auto_notify_enabled"] is True
