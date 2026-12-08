"""Tests for Stage 18: Extra profile fields (Age/YDS/License), near-miss, blacklist/watchlist, notes, .ics, digest, and job change alerts."""

from __future__ import annotations

import datetime
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from telegram import CallbackQuery, Message, Update, User

from kamudan.bot import BOT_COMMANDS, build_application
from kamudan.database import get_db_connection, init_db
from kamudan.handlers.bildirim_handler import bildirim_callback_handler
from kamudan.handlers.durum_handler import (
    STATE_DURUM_MENU,
    STATE_EDIT_BIRTH_YEAR,
    STATE_EDIT_EXTRAS_MENU,
    STATE_EDIT_KEYWORDS_INPUT,
    STATE_EDIT_KEYWORDS_MENU,
    STATE_EDIT_LICENSE_MENU,
    STATE_EDIT_YDS_MENU,
    edit_birth_year_input,
    edit_extras_menu_choice,
    edit_keywords_input,
    edit_keywords_menu_action,
    edit_license_menu_action,
    edit_yds_menu_action,
    handle_edit_menu_choice,
)
from kamudan.handlers.extras_handler import (
    STATE_NOTE_INPUT,
    not_command,
    note_button_entry,
    note_text_received,
    ozet_command,
    single_position_ics_callback,
    takvim_command,
)
from kamudan.handlers.ilanlar_handler import (
    FILTER_NEAR_MISS,
    IlanlarService,
    render_ilanlar_page,
)
from kamudan.matching import MatchingEngine
from kamudan.models import (
    Job,
    JobPosition,
    MatchingStatus,
    Profile,
    UncontrolledCondition,
    UserCity,
    UserKPSS,
    UserProgram,
    UserQualificationCode,
)
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.user_extras_repository import UserExtrasRepository
from kamudan.repositories.user_repository import UserRepository
from kamudan.services.calendar_service import build_ics_calendar
from kamudan.services.notification_service import NotificationRepository, NotificationService


def _mk_msg(user_id: int, text: str) -> Update:
    upd = MagicMock(spec=Update)
    user = MagicMock(spec=User)
    user.id = user_id
    user.username = f"u_{user_id}"
    user.first_name = "Test"
    user.last_name = "User"
    msg = MagicMock(spec=Message)
    msg.text = text
    msg.reply_text = AsyncMock()
    msg.reply_document = AsyncMock()
    upd.effective_user = user
    upd.message = msg
    upd.callback_query = None
    return upd


def _mk_cb(user_id: int, data: str) -> Update:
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
    q.message = MagicMock(spec=Message)
    q.message.reply_text = AsyncMock()
    q.message.reply_document = AsyncMock()
    upd.effective_user = user
    upd.callback_query = q
    upd.message = None
    return upd


def _mk_ctx() -> MagicMock:
    ctx = MagicMock()
    ctx.user_data = {}
    ctx.args = []
    ctx.bot = MagicMock()
    ctx.bot.send_message = AsyncMock()
    return ctx


def _base_profile(
    user_id: int = 8001,
    birth_year: int | None = None,
    has_yds: bool | None = None,
    yds_score: float | None = None,
    driver_licenses: list[str] | None = None,
) -> Profile:
    return Profile(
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
        birth_year=birth_year,
        has_yds=has_yds,
        yds_score=yds_score,
        driver_licenses=driver_licenses,
    )


# ---------------------------------------------------------------------------
# 1. Extra Profile Fields Matching & "... olsaydı başvurabilirdin"
# ---------------------------------------------------------------------------


def test_matching_driver_license_yds_age_and_near_miss() -> None:
    engine = MatchingEngine()

    sofor_pos = JobPosition(
        source_position_id="p-sofor",
        title="SÖZLEŞMELİ DESTEK PERSONELİ (ŞOFÖR)",
        city="ANKARA",
        education_level="onlisans",
        qualification_codes=["3001"],
        kpss_required=True,
        kpss_year=2026,
        kpss_type="P93",
        kpss_min_score=70.0,
        uncontrolled_conditions=[UncontrolledCondition(type="belge", raw_text="En az B sınıfı sürücü belgesi")],
    )
    yds_pos = JobPosition(
        source_position_id="p-yds",
        title="TEKNİKER (BİLGİSAYAR)",
        city="ANKARA",
        education_level="onlisans",
        qualification_codes=["3249"],
        kpss_required=True,
        kpss_year=2026,
        kpss_type="P93",
        kpss_min_score=70.0,
        uncontrolled_conditions=[UncontrolledCondition(type="dil", raw_text="YDS veya YÖKDİL en az 70 puan")],
    )
    age_pos = JobPosition(
        source_position_id="p-age",
        title="TEKNİKER (BİLGİSAYAR)",
        city="ANKARA",
        education_level="onlisans",
        qualification_codes=["3249"],
        kpss_required=True,
        kpss_year=2026,
        kpss_type="P93",
        kpss_min_score=70.0,
        uncontrolled_conditions=[UncontrolledCondition(type="yas", raw_text="35 yaşını doldurmamış olmak")],
    )

    # A) Unspecified optional fields -> backward compatible (ESLESIYOR)
    prof_unspecified = _base_profile()
    assert engine.match(prof_unspecified, sofor_pos).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_unspecified, yds_pos).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_unspecified, age_pos).status == MatchingStatus.ESLESIYOR

    # B) No driver's license + no YDS + older than 35 -> automatically UYUMSUZ with near_miss_reasons!
    prof_restricted = _base_profile(birth_year=1985, has_yds=False, driver_licenses=[])

    r_sofor = engine.match(prof_restricted, sofor_pos)
    assert r_sofor.status == MatchingStatus.UYUMSUZ
    assert "driver_license" in r_sofor.conflicted_fields
    assert any("ehliyet" in reason.lower() and "başvurabilirdiniz" in reason.lower() for reason in r_sofor.near_miss_reasons)

    r_yds = engine.match(prof_restricted, yds_pos)
    assert r_yds.status == MatchingStatus.UYUMSUZ
    assert "yds" in r_yds.conflicted_fields
    assert any("yds" in reason.lower() and "70" in reason for reason in r_yds.near_miss_reasons)

    r_age = engine.match(prof_restricted, age_pos)
    assert r_age.status == MatchingStatus.UYUMSUZ
    assert "age" in r_age.conflicted_fields
    assert any("35 yaş" in reason.lower() for reason in r_age.near_miss_reasons)

    # C) Qualified user (D license implies B, YDS 75 >= 70, birth_year=1998) -> ESLESIYOR with matched fields!
    prof_ok = _base_profile(birth_year=1998, has_yds=True, yds_score=75.0, driver_licenses=["D"])
    r_sofor_ok = engine.match(prof_ok, sofor_pos)
    assert r_sofor_ok.status == MatchingStatus.ESLESIYOR
    assert "driver_license" in r_sofor_ok.matched_fields

    r_yds_ok = engine.match(prof_ok, yds_pos)
    assert r_yds_ok.status == MatchingStatus.ESLESIYOR
    assert "yds" in r_yds_ok.matched_fields

    r_age_ok = engine.match(prof_ok, age_pos)
    assert r_age_ok.status == MatchingStatus.ESLESIYOR
    assert "age" in r_age_ok.matched_fields


# ---------------------------------------------------------------------------
# 2. Schema v8, /durum Extra Fields & Blacklist/Watchlist + FILTER_NEAR_MISS
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_durum_extras_keywords_and_ilanlar_near_miss_blacklist(tmp_path: Path, monkeypatch) -> None:
    db_file = str(tmp_path / "s18_flow.sqlite3")
    init_db(db_file)
    init_db(db_file)
    monkeypatch.setattr("kamudan.database.KAMUDAN_DB", Path(db_file))
    monkeypatch.setattr("kamudan.config.KAMUDAN_DB", Path(db_file))

    with get_db_connection(db_file, read_only=True) as conn:
        assert conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 8

    user_repo = UserRepository(db_file)
    user_repo.get_or_create_user(8002, "u8002", "Ali", "Test")
    prof = _base_profile(user_id=8002)
    user_repo.save_profile(prof)

    # Set extra profile fields via /durum handlers
    ctx = _mk_ctx()
    ctx.user_data["current_profile"] = prof
    assert await handle_edit_menu_choice(_mk_cb(8002, "edit:extras"), ctx) == STATE_EDIT_EXTRAS_MENU
    assert await edit_extras_menu_choice(_mk_cb(8002, "extra:age"), ctx) == STATE_EDIT_BIRTH_YEAR
    assert await edit_birth_year_input(_mk_msg(8002, "1996"), ctx) == STATE_DURUM_MENU

    ctx.user_data["current_profile"] = user_repo.get_profile(8002)
    assert await edit_extras_menu_choice(_mk_cb(8002, "extra:yds"), ctx) == STATE_EDIT_YDS_MENU
    assert await edit_yds_menu_action(_mk_cb(8002, "extra_yds:none"), ctx) == STATE_DURUM_MENU

    ctx.user_data["current_profile"] = user_repo.get_profile(8002)
    assert await edit_extras_menu_choice(_mk_cb(8002, "extra:license"), ctx) == STATE_EDIT_LICENSE_MENU
    assert await edit_license_menu_action(_mk_cb(8002, "extra_dl:none"), ctx) == STATE_DURUM_MENU

    saved_prof = user_repo.get_profile(8002)
    assert saved_prof.birth_year == 1996
    assert saved_prof.has_yds is False
    assert saved_prof.driver_licenses == []

    # Add blacklist ("Temizlik") & watchlist ("TÜBİTAK")
    assert await handle_edit_menu_choice(_mk_cb(8002, "edit:keywords"), ctx) == STATE_EDIT_KEYWORDS_MENU
    assert await edit_keywords_menu_action(_mk_cb(8002, "kw:add:exclude"), ctx) == STATE_EDIT_KEYWORDS_INPUT
    assert await edit_keywords_input(_mk_msg(8002, "Temizlik"), ctx) == STATE_DURUM_MENU

    ctx.user_data["current_profile"] = saved_prof
    await handle_edit_menu_choice(_mk_cb(8002, "edit:keywords"), ctx)
    await edit_keywords_menu_action(_mk_cb(8002, "kw:add:prefer"), ctx)
    await edit_keywords_input(_mk_msg(8002, "TÜBİTAK"), ctx)

    # Seed 3 jobs: (1) Temizlik (blacklisted), (2) Şoför (near-miss: no license), (3) TÜBİTAK Tekniker (preferred match)
    future_end = (datetime.datetime.now() + datetime.timedelta(days=10)).strftime("%Y-%m-%dT23:59:00")
    job_repo = JobRepository(db_file)
    job_repo.upsert_job(
        Job(
            source_job_id="s18-j1",
            title="DESTEK ALIMI",
            institution="A KURUMU",
            source_hash="h1",
            raw_data="{}",
            application_end=future_end,
            ilan_no="ILN1801",
        ),
        [
            JobPosition(
                source_position_id="s18-p-temizlik",
                title="TEMİZLİK PERSONELİ",
                city="ANKARA",
                education_level="onlisans",
                qualification_codes=["3001"],
                kpss_required=True,
                kpss_year=2026,
                kpss_type="P93",
                kpss_min_score=70.0,
            ),
            JobPosition(
                source_position_id="s18-p-sofor",
                title="ŞOFÖR",
                city="ANKARA",
                education_level="onlisans",
                qualification_codes=["3001"],
                kpss_required=True,
                kpss_year=2026,
                kpss_type="P93",
                kpss_min_score=70.0,
            ),
        ],
    )
    job_repo.upsert_job(
        Job(
            source_job_id="s18-j2",
            title="TEKNİKER ALIMI",
            institution="TÜBİTAK BAŞKANLIĞI",
            source_hash="h2",
            raw_data="{}",
            application_end=future_end,
            ilan_no="ILN1802",
        ),
        [
            JobPosition(
                source_position_id="s18-p-tubitak",
                title="TEKNİKER (BİLGİSAYAR)",
                city="ANKARA",
                education_level="onlisans",
                qualification_codes=["3249"],
                kpss_required=True,
                kpss_year=2026,
                kpss_type="P93",
                kpss_min_score=70.0,
            ),
        ],
    )

    svc = IlanlarService(db_file)

    # Default /ilanlar: shows TÜBİTAK with 📌 Takip; hides Temizlik (blacklist) and Şoför (no license)
    upd_def = _mk_msg(8002, "/ilanlar")
    await render_ilanlar_page(upd_def, _mk_ctx(), 8002, 1, False, is_edit=False, service=svc)
    txt_def = upd_def.message.reply_text.call_args.args[0]
    assert "TÜBİTAK" in txt_def
    assert "📌 Takip" in txt_def
    assert "TEMİZLİK" not in txt_def
    assert "ŞOFÖR" not in txt_def
    assert "kara listeniz" in txt_def

    # FILTER_NEAR_MISS: shows ŞOFÖR with "... ehliyetiniz olsaydı başvurabilirdiniz"
    upd_near = _mk_msg(8002, "/ilanlar")
    await render_ilanlar_page(upd_near, _mk_ctx(), 8002, 1, False, is_edit=False, service=svc, filter_mode=FILTER_NEAR_MISS)
    txt_near = upd_near.message.reply_text.call_args.args[0]
    assert "ŞOFÖR" in txt_near
    assert "başvurabilirdiniz" in txt_near


# ---------------------------------------------------------------------------
# 3. Notes, RFC 5545 .ics Export (Samsung/Google/Apple), /ozet & Job Changes
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_notes_ics_digest_and_job_change_notifications(tmp_path: Path, monkeypatch) -> None:
    db_file = str(tmp_path / "s18_extras.sqlite3")
    init_db(db_file)
    monkeypatch.setattr("kamudan.database.KAMUDAN_DB", Path(db_file))
    monkeypatch.setattr("kamudan.config.KAMUDAN_DB", Path(db_file))

    user_repo = UserRepository(db_file)
    user_repo.get_or_create_user(8003, "u8003", "Ayşe", "Test")
    user_repo.save_profile(_base_profile(user_id=8003))

    job_repo = JobRepository(db_file)
    end1 = (datetime.datetime.now() + datetime.timedelta(days=5)).strftime("%Y-%m-%dT17:00:00")
    end2 = (datetime.datetime.now() + datetime.timedelta(days=10)).strftime("%Y-%m-%dT23:59:00")

    job_v1 = Job(
        source_job_id="s18-change-job",
        title="TEKNİKER ALIMI",
        institution="GELİR İDARESİ BAŞKANLIĞI",
        source_hash="hc1",
        raw_data="{}",
        application_end=end1,
        link="https://kariyerkapisi.gov.tr/IlanDetay?i=s18-change-job",
        ilan_no="ILN1899",
    )
    pos_v1 = JobPosition(
        source_position_id="s18-change-pos",
        title="TEKNİKER (BİLGİSAYAR)",
        city="ANKARA",
        quota=5,
        education_level="onlisans",
        qualification_codes=["3249"],
        kpss_required=True,
        kpss_year=2026,
        kpss_type="P93",
        kpss_min_score=70.0,
    )
    j_saved, _ = job_repo.upsert_job(job_v1, [pos_v1])
    pos_db_id = j_saved.positions[0].id

    # A) Personal tracking note flow
    ctx = _mk_ctx()
    assert await note_button_entry(_mk_cb(8003, f"ilan_note:8003:{pos_db_id}"), ctx) == STATE_NOTE_INPUT
    await note_text_received(_mk_msg(8003, "e-Devlet başvurusu tamamlandı"), ctx)
    assert UserExtrasRepository(db_file).get_note(8003, "s18-change-pos") == "e-Devlet başvurusu tamamlandı"

    upd_not = _mk_msg(8003, "/not")
    await not_command(upd_not, _mk_ctx())
    assert "e-Devlet başvurusu tamamlandı" in upd_not.message.reply_text.call_args.args[0]

    # B) RFC 5545 .ics export (Samsung / Google / Apple Calendar compatible)
    ics_bytes = build_ics_calendar([(j_saved, j_saved.positions[0], "e-Devlet başvurusu tamamlandı")])
    ics_text = ics_bytes.decode("utf-8")
    assert "BEGIN:VCALENDAR\r\n" in ics_text
    assert "METHOD:PUBLISH\r\n" in ics_text
    assert "BEGIN:VALARM\r\n" in ics_text
    assert "TRIGGER:-P2D\r\n" in ics_text
    unfolded_ics = ics_text.replace("\r\n ", "")
    assert "e-Devlet başvurusu tamamlandı" in unfolded_ics

    upd_takvim = _mk_msg(8003, "/takvim")
    await takvim_command(upd_takvim, _mk_ctx())
    upd_takvim.message.reply_document.assert_awaited_once()
    assert "Samsung Takvim" in upd_takvim.message.reply_document.call_args.kwargs["caption"]

    upd_single_ics = _mk_cb(8003, f"ilan_ics:8003:{pos_db_id}")
    await single_position_ics_callback(upd_single_ics, _mk_ctx())
    upd_single_ics.callback_query.message.reply_document.assert_awaited_once()

    # C) /ozet digest + scheduled Sunday 20:00 weekly digest
    upd_ozet = _mk_msg(8003, "/ozet")
    await ozet_command(upd_ozet, _mk_ctx())
    assert "ÖZET BÜLTENİ" in upd_ozet.message.reply_text.call_args.args[0]

    cb_digest = _mk_cb(8003, "bildirim:cycle_digest")
    await bildirim_callback_handler(cb_digest, _mk_ctx())
    assert NotificationRepository(db_file).get_settings(8003).digest_mode == "weekly"

    notif_svc = NotificationService(db_file)
    bot = MagicMock()
    bot.send_message = AsyncMock()
    # Sunday at 20:30 -> due!
    sunday_evening = datetime.datetime(2026, 12, 13, 20, 30)  # weekday() == 6 (Sunday)
    assert await notif_svc.dispatch_due_digest_for_user(bot, 8003, now=sunday_evening) is True
    # Running again same Sunday -> deduplicated!
    assert await notif_svc.dispatch_due_digest_for_user(bot, 8003, now=sunday_evening) is False

    # D) Job deadline extension & quota update -> automatic job change notification
    job_v2 = Job(
        source_job_id="s18-change-job",
        title="TEKNİKER ALIMI",
        institution="GELİR İDARESİ BAŞKANLIĞI",
        source_hash="hc2",
        raw_data="{}",
        application_end=end2,
        link="https://kariyerkapisi.gov.tr/IlanDetay?i=s18-change-job",
        ilan_no="ILN1899",
    )
    pos_v2 = JobPosition(
        source_position_id="s18-change-pos",
        title="TEKNİKER (BİLGİSAYAR)",
        city="ANKARA",
        quota=10,
        education_level="onlisans",
        qualification_codes=["3249"],
        kpss_required=True,
        kpss_year=2026,
        kpss_type="P93",
        kpss_min_score=70.0,
    )
    job_repo.upsert_job(job_v2, [pos_v2])

    bot.send_message.reset_mock()
    sent_changes = await notif_svc.dispatch_job_change_notifications_for_user(bot, 8003)
    assert sent_changes == 2  # deadline_changed + quota_changed
    all_sent_texts = " ".join(c.kwargs["text"] for c in bot.send_message.call_args_list)
    assert "SON BAŞVURU TARİHİ DEĞİŞTİ" in all_sent_texts
    assert "KONTENJAN DEĞİŞTİ" in all_sent_texts
    # Second run -> deduplicated!
    assert await notif_svc.dispatch_job_change_notifications_for_user(bot, 8003) == 0


def test_bot_registers_stage18_commands() -> None:
    cmd_names = {c.command for c in BOT_COMMANDS}
    assert {"start", "ilanlar", "ozet", "takvim", "not", "durum", "bildirim"}.issubset(cmd_names)
    app = build_application(token="123456:TESTTOKEN", enable_auto_notify=False)
    assert len(app.handlers[0]) >= 15
