"""Tests for Stage 17: Selective /durum editing, /ilanlar filters & actions, deadline reminders, and command menu."""

from __future__ import annotations

import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from telegram import CallbackQuery, Message, Update, User

from kamudan.bot import BOT_COMMANDS, _register_bot_commands
from kamudan.database import get_db_connection, init_db
from kamudan.handlers.bildirim_handler import bildirim_callback_handler
from kamudan.handlers.durum_handler import (
    STATE_DURUM_MENU,
    STATE_EDIT_CITIES_CONFIRM,
    STATE_EDIT_CITIES_INPUT,
    STATE_EDIT_KPSS_FIELD_MENU,
    STATE_EDIT_KPSS_SCORE,
    STATE_EDIT_KPSS_TYPE,
    STATE_EDIT_KPSS_YEAR,
    edit_cities_action,
    edit_cities_confirm,
    edit_cities_input,
    edit_kpss_field_choice,
    edit_kpss_score_input,
    edit_kpss_select_record,
    edit_kpss_type_input,
    edit_kpss_year_input,
    handle_edit_menu_choice,
)
from kamudan.handlers.ilanlar_handler import (
    FILTER_APPLIED,
    FILTER_HIDDEN,
    FILTER_MATCH,
    FILTER_NEW,
    FILTER_NOKPSS,
    FILTER_SAVED,
    IlanlarService,
    ilanlar_callback_handler,
    ilanlar_command,
    render_ilanlar_page,
)
from kamudan.models import (
    Job,
    JobPosition,
    Profile,
    UserCity,
    UserKPSS,
    UserProgram,
    UserQualificationCode,
)
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.position_action_repository import PositionActionRepository
from kamudan.repositories.user_repository import UserRepository
from kamudan.services.notification_service import NotificationRepository, NotificationService


def _mk_msg_update(user_id: int, text: str) -> Update:
    upd = MagicMock(spec=Update)
    user = MagicMock(spec=User)
    user.id = user_id
    user.username = f"u_{user_id}"
    user.first_name = "Test"
    user.last_name = "User"
    msg = MagicMock(spec=Message)
    msg.text = text
    msg.reply_text = AsyncMock()
    upd.effective_user = user
    upd.message = msg
    upd.callback_query = None
    return upd


def _mk_cb_update(user_id: int, data: str) -> Update:
    upd = MagicMock(spec=Update)
    user = MagicMock(spec=User)
    user.id = user_id
    user.username = f"u_{user_id}"
    user.first_name = "Test"
    user.last_name = "User"
    q = MagicMock(spec=CallbackQuery)
    q.data = data
    q.answer = AsyncMock()
    q.edit_message_text = AsyncMock()
    q.edit_message_reply_markup = AsyncMock()
    q.message = MagicMock(spec=Message)
    q.message.reply_text = AsyncMock()
    upd.effective_user = user
    upd.callback_query = q
    upd.message = None
    return upd


def _mk_ctx(args: list[str] | None = None) -> MagicMock:
    ctx = MagicMock()
    ctx.user_data = {}
    ctx.args = args or []
    ctx.bot = MagicMock()
    ctx.bot.send_message = AsyncMock()
    ctx.bot.set_my_commands = AsyncMock()
    return ctx


def _seed_stage17_db(db_path: str, user_id: int = 7001) -> tuple[Profile, list[Job]]:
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
        kpss_records=[UserKPSS(user_id=user_id, kpss_year=2024, kpss_type="P93", kpss_score=85.50)],
        cities=[
            UserCity(user_id=user_id, city_name="ANKARA", is_all=False),
            UserCity(user_id=user_id, city_name="İSTANBUL", is_all=False),
        ],
    )
    user_repo.save_profile(profile)

    now = datetime.datetime.now()
    soon_end = (now + datetime.timedelta(hours=20)).strftime("%Y-%m-%dT%H:%M:%S")
    later_end = (now + datetime.timedelta(days=12)).strftime("%Y-%m-%dT23:59:00")
    recent_start = (now - datetime.timedelta(days=1)).strftime("%Y-%m-%d")
    old_start = (now - datetime.timedelta(days=10)).strftime("%Y-%m-%d")

    job_recent = Job(
        source_job_id="s17-job-recent",
        title="TEKNİKER ALIMI",
        institution="TARIM VE ORMAN BAKANLIĞI",
        source_hash="h-s17-1",
        raw_data="{}",
        application_start=recent_start,
        application_end=soon_end,
        link="https://kariyerkapisi.gov.tr/IlanDetay?i=s17-job-recent",
        ilan_no="ILN170001",
        positions=[
            JobPosition(
                source_position_id="s17-pos-match-soon",
                title="TEKNİKER (BİLGİSAYAR)",
                advertisement_title="SÖZLEŞMELİ TEKNİKER (BİLGİSAYAR)",
                city="ANKARA",
                quota=2,
                education_level="onlisans",
                qualification_codes=["3249"],
                kpss_required=True,
                kpss_year=2024,
                kpss_type="P93",
                kpss_min_score=70.0,
            ),
        ],
    )
    job_nokpss = Job(
        source_job_id="s17-job-nokpss",
        title="PİLOT ALIMI",
        institution="EMNİYET GENEL MÜDÜRLÜĞÜ",
        source_hash="h-s17-2",
        raw_data="{}",
        application_start=old_start,
        application_end=later_end,
        link="https://kariyerkapisi.gov.tr/IlanDetay?i=s17-job-nokpss",
        ilan_no="ILN170002",
        positions=[
            JobPosition(
                source_position_id="s17-pos-nokpss",
                title="SÖZLEŞMELİ PİLOT",
                advertisement_title="SÖZLEŞMELİ PİLOT",
                city="ANKARA",
                quota=1,
                education_level="onlisans",
                is_education_unresolved=True,
                kpss_required=False,
            ),
        ],
    )
    job_repo = JobRepository(db_path)
    j1, _ = job_repo.upsert_job(job_recent, job_recent.positions)
    j2, _ = job_repo.upsert_job(job_nokpss, job_nokpss.positions)
    # Set job_nokpss created_at older so FILTER_NEW excludes it deterministically
    old_created = (now - datetime.timedelta(days=10)).isoformat()
    with get_db_connection(db_path) as conn:
        conn.execute("UPDATE jobs SET created_at = ? WHERE source_job_id = ?", (old_created, "s17-job-nokpss"))
    return profile, [j1, j2]


# ---------------------------------------------------------------------------
# 1. Schema v7 & PositionActionRepository
# ---------------------------------------------------------------------------


def test_migration_v7_and_position_action_repository(tmp_path: Path) -> None:
    db_file = str(tmp_path / "v7.sqlite3")
    init_db(db_file)
    init_db(db_file)  # idempotent

    with get_db_connection(db_file, read_only=True) as conn:
        cur = conn.cursor()
        assert cur.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] >= 7
        tables = {r[0] for r in cur.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()}
        assert "user_position_actions" in tables
        assert "deadline_reminder_deliveries" in tables

    _seed_stage17_db(db_file, user_id=7001)
    repo = PositionActionRepository(db_file)
    assert repo.toggle_action(7001, "s17-pos-match-soon", "saved") is True
    assert repo.toggle_action(7001, "s17-pos-match-soon", "applied") is True
    assert repo.get_position_actions(7001, "s17-pos-match-soon") == {"saved", "applied"}
    assert repo.toggle_action(7001, "s17-pos-match-soon", "saved") is False
    assert repo.get_position_actions(7001, "s17-pos-match-soon") == {"applied"}


# ---------------------------------------------------------------------------
# 2. Selective /durum Editing (KPSS Single-Field + Incremental City Edit)
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_durum_kpss_single_field_edits_preserve_other_fields(tmp_path: Path, monkeypatch) -> None:
    db_file = str(tmp_path / "durum_s17.sqlite3")
    init_db(db_file)
    monkeypatch.setattr("kamudan.database.KAMUDAN_DB", Path(db_file))
    monkeypatch.setattr("kamudan.config.KAMUDAN_DB", Path(db_file))
    profile, _ = _seed_stage17_db(db_file, user_id=7002)

    user_repo = UserRepository(db_file)
    ctx = _mk_ctx()

    # A) Edit ONLY year (2024 -> 2026) -> saves immediately without re-asking type or score!
    ctx.user_data["current_profile"] = profile
    ctx.user_data["edit_draft"] = {"kpss_op": "edit"}
    assert await edit_kpss_select_record(_mk_cb_update(7002, "kpss_sel:0"), ctx) == STATE_EDIT_KPSS_FIELD_MENU
    assert await edit_kpss_field_choice(_mk_cb_update(7002, "kpss_field:year"), ctx) == STATE_EDIT_KPSS_YEAR
    assert await edit_kpss_year_input(_mk_msg_update(7002, "2026"), ctx) == STATE_DURUM_MENU

    p1 = user_repo.get_profile(7002)
    assert p1.kpss_records[0].kpss_year == 2026
    assert p1.kpss_records[0].kpss_type == "P93"
    assert p1.kpss_records[0].kpss_score == 85.50

    # B) Edit ONLY score (85.50 -> 82.54)
    ctx.user_data["current_profile"] = p1
    ctx.user_data["edit_draft"] = {"kpss_op": "edit"}
    await edit_kpss_select_record(_mk_cb_update(7002, "kpss_sel:0"), ctx)
    assert await edit_kpss_field_choice(_mk_cb_update(7002, "kpss_field:score"), ctx) == STATE_EDIT_KPSS_SCORE
    assert await edit_kpss_score_input(_mk_msg_update(7002, "82.54"), ctx) == STATE_DURUM_MENU

    p2 = user_repo.get_profile(7002)
    assert p2.kpss_records[0].kpss_year == 2026
    assert p2.kpss_records[0].kpss_type == "P93"
    assert p2.kpss_records[0].kpss_score == 82.54

    # C) Edit ONLY type (P93 -> P94)
    ctx.user_data["current_profile"] = p2
    ctx.user_data["edit_draft"] = {"kpss_op": "edit"}
    await edit_kpss_select_record(_mk_cb_update(7002, "kpss_sel:0"), ctx)
    assert await edit_kpss_field_choice(_mk_cb_update(7002, "kpss_field:type"), ctx) == STATE_EDIT_KPSS_TYPE
    assert await edit_kpss_type_input(_mk_msg_update(7002, "P94"), ctx) == STATE_DURUM_MENU

    p3 = user_repo.get_profile(7002)
    assert p3.kpss_records[0].kpss_year == 2026
    assert p3.kpss_records[0].kpss_type == "P94"
    assert p3.kpss_records[0].kpss_score == 82.54


@pytest.mark.asyncio
async def test_durum_cities_add_remove_and_quick_all(tmp_path: Path, monkeypatch) -> None:
    db_file = str(tmp_path / "durum_cities.sqlite3")
    init_db(db_file)
    monkeypatch.setattr("kamudan.database.KAMUDAN_DB", Path(db_file))
    monkeypatch.setattr("kamudan.config.KAMUDAN_DB", Path(db_file))
    profile, _ = _seed_stage17_db(db_file, user_id=7003)

    user_repo = UserRepository(db_file)
    ctx = _mk_ctx()
    ctx.user_data["current_profile"] = profile

    # 1. Add İzmir to existing {ANKARA, İSTANBUL}
    assert await handle_edit_menu_choice(_mk_cb_update(7003, "edit:cities"), ctx) == STATE_EDIT_CITIES_INPUT
    assert await edit_cities_action(_mk_cb_update(7003, "cities_mode:add"), ctx) == STATE_EDIT_CITIES_INPUT
    assert await edit_cities_input(_mk_msg_update(7003, "İzmir"), ctx) == STATE_EDIT_CITIES_CONFIRM
    assert await edit_cities_confirm(_mk_cb_update(7003, "cf_city_edit:yes"), ctx) == STATE_DURUM_MENU
    p1 = user_repo.get_profile(7003)
    assert p1.city_names == {"ANKARA", "İSTANBUL", "İZMİR"}

    # 2. Remove ANKARA from {ANKARA, İSTANBUL, İZMİR}
    ctx.user_data["current_profile"] = p1
    await handle_edit_menu_choice(_mk_cb_update(7003, "edit:cities"), ctx)
    assert await edit_cities_action(_mk_cb_update(7003, "cities_mode:remove"), ctx) == STATE_EDIT_CITIES_INPUT
    assert await edit_cities_input(_mk_msg_update(7003, "Ankara"), ctx) == STATE_EDIT_CITIES_CONFIRM
    assert await edit_cities_confirm(_mk_cb_update(7003, "cf_city_edit:yes"), ctx) == STATE_DURUM_MENU
    p2 = user_repo.get_profile(7003)
    assert p2.city_names == {"İSTANBUL", "İZMİR"}

    # 3. One-tap Tümü (81 İl)
    ctx.user_data["current_profile"] = p2
    await handle_edit_menu_choice(_mk_cb_update(7003, "edit:cities"), ctx)
    assert await edit_cities_action(_mk_cb_update(7003, "cities_quick:all"), ctx) == STATE_DURUM_MENU
    p3 = user_repo.get_profile(7003)
    assert p3.has_all_cities is True


# ---------------------------------------------------------------------------
# 3. /ilanlar Quick Filters, Search, and Save/Applied/Hide Actions
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ilanlar_filters_search_and_actions(tmp_path: Path, monkeypatch) -> None:
    db_file = str(tmp_path / "ilanlar_s17.sqlite3")
    init_db(db_file)
    monkeypatch.setattr("kamudan.database.KAMUDAN_DB", Path(db_file))
    monkeypatch.setattr("kamudan.config.KAMUDAN_DB", Path(db_file))
    _seed_stage17_db(db_file, user_id=7004)

    svc = IlanlarService(db_file)
    all_jobs = svc.job_repo.list_all_jobs()
    pos_match = next(p for j in all_jobs for p in j.positions if p.source_position_id == "s17-pos-match-soon")

    # 1. Search query '/ilanlar tarim' (Turkish ASCII fold) -> matches TARIM VE ORMAN BAKANLIĞI only
    upd_search = _mk_msg_update(7004, "/ilanlar tarim")
    ctx_search = _mk_ctx(args=["tarim"])
    await ilanlar_command(upd_search, ctx_search, service=svc)
    sent_search = upd_search.message.reply_text.call_args.args[0]
    assert "Tarım ve Orman" in sent_search or "TARIM VE ORMAN" in sent_search
    assert "PİLOT" not in sent_search

    # 2. FILTER_MATCH -> only matched, not uncertain pilot
    upd_f = _mk_msg_update(7004, "/ilanlar")
    ctx_f = _mk_ctx()
    await render_ilanlar_page(upd_f, ctx_f, 7004, 1, False, is_edit=False, service=svc, filter_mode=FILTER_MATCH)
    txt_match = upd_f.message.reply_text.call_args.args[0]
    assert "TEKNİKER (BİLGİSAYAR)" in txt_match
    assert "PİLOT" not in txt_match

    # 3. FILTER_NOKPSS -> only pilot (kpss_required=False)
    upd_nk = _mk_msg_update(7004, "/ilanlar")
    await render_ilanlar_page(upd_nk, _mk_ctx(), 7004, 1, False, is_edit=False, service=svc, filter_mode=FILTER_NOKPSS)
    txt_nk = upd_nk.message.reply_text.call_args.args[0]
    assert "PİLOT" in txt_nk
    assert "TEKNİKER (BİLGİSAYAR)" not in txt_nk

    # 4. FILTER_NEW -> only recent job
    upd_new = _mk_msg_update(7004, "/ilanlar")
    await render_ilanlar_page(upd_new, _mk_ctx(), 7004, 1, False, is_edit=False, service=svc, filter_mode=FILTER_NEW)
    txt_new = upd_new.message.reply_text.call_args.args[0]
    assert "TEKNİKER (BİLGİSAYAR)" in txt_new
    assert "PİLOT" not in txt_new

    # 5. Toggle Save + Applied + Hide via ilan_act callback
    cb_save = _mk_cb_update(7004, f"ilan_act:7004:{pos_match.id}:s:notif")
    await ilanlar_callback_handler(cb_save, _mk_ctx())
    cb_save.callback_query.edit_message_reply_markup.assert_awaited_once()

    upd_saved = _mk_msg_update(7004, "/ilanlar")
    await render_ilanlar_page(upd_saved, _mk_ctx(), 7004, 1, False, is_edit=False, service=svc, filter_mode=FILTER_SAVED)
    assert "TEKNİKER (BİLGİSAYAR)" in upd_saved.message.reply_text.call_args.args[0]

    cb_hide = _mk_cb_update(7004, f"ilan_act:7004:{pos_match.id}:h:dt:1:0:all")
    await ilanlar_callback_handler(cb_hide, _mk_ctx())

    # Default view now hides the hidden position; FILTER_HIDDEN shows it
    upd_def = _mk_msg_update(7004, "/ilanlar")
    await render_ilanlar_page(upd_def, _mk_ctx(), 7004, 1, False, is_edit=False, service=svc)
    assert "TEKNİKER (BİLGİSAYAR)" not in upd_def.message.reply_text.call_args.args[0]

    upd_hid = _mk_msg_update(7004, "/ilanlar")
    await render_ilanlar_page(upd_hid, _mk_ctx(), 7004, 1, False, is_edit=False, service=svc, filter_mode=FILTER_HIDDEN)
    assert "TEKNİKER (BİLGİSAYAR)" in upd_hid.message.reply_text.call_args.args[0]


# ---------------------------------------------------------------------------
# 4. Deadline Reminders (48h) & Telegram Command Menu
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_deadline_reminders_deduplicate_and_respect_hidden_applied(tmp_path: Path, monkeypatch) -> None:
    db_file = str(tmp_path / "deadline_s17.sqlite3")
    init_db(db_file)
    monkeypatch.setattr("kamudan.database.KAMUDAN_DB", Path(db_file))
    monkeypatch.setattr("kamudan.config.KAMUDAN_DB", Path(db_file))
    _seed_stage17_db(db_file, user_id=7005)

    notif_repo = NotificationRepository(db_file)
    action_repo = PositionActionRepository(db_file)
    svc = NotificationService(db_file)
    bot = MagicMock()
    bot.send_message = AsyncMock()

    notif_repo.set_settings(7005, enabled=True, remind_deadline=True)

    # First reminder check -> 1 position ending in ~20h triggers deadline alert
    sent1 = await svc.dispatch_deadline_reminders_for_user(bot, 7005)
    assert sent1 == 1
    assert "SON BAŞVURU HATIRLATICI" in bot.send_message.call_args.kwargs["text"]

    # Second run -> deduplicated (0 sent)
    bot.send_message.reset_mock()
    assert await svc.dispatch_deadline_reminders_for_user(bot, 7005) == 0

    # Clear deliveries, mark position as applied -> skipped!
    notif_repo.clear_deliveries(7005)
    action_repo.toggle_action(7005, "s17-pos-match-soon", "applied")
    assert await svc.dispatch_deadline_reminders_for_user(bot, 7005) == 0

    # Unmark applied, toggle remind_deadline OFF via /bildirim callback -> skipped!
    action_repo.toggle_action(7005, "s17-pos-match-soon", "applied")
    cb_dl = _mk_cb_update(7005, "bildirim:toggle_deadline")
    await bildirim_callback_handler(cb_dl, _mk_ctx())
    assert notif_repo.get_settings(7005).remind_deadline is False
    assert await svc.dispatch_deadline_reminders_for_user(bot, 7005) == 0


@pytest.mark.asyncio
async def test_register_bot_commands_sets_all_telegram_commands() -> None:
    app = MagicMock()
    app.bot = MagicMock()
    app.bot.set_my_commands = AsyncMock()

    await _register_bot_commands(app)
    app.bot.set_my_commands.assert_awaited_once_with(BOT_COMMANDS)
    cmd_names = [c.command for c in BOT_COMMANDS]
    for expected in ("start", "ilanlar", "durum", "bildirim", "profil", "yardim", "iptal"):
        assert expected in cmd_names

