"""Tests for /start, /profil and /iptal conversation handlers."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
import pytest
from telegram import CallbackQuery, Message, Update, User
from telegram.ext import ContextTypes, ConversationHandler

from kamudan.handlers.help_handler import cancel_command, help_command
from kamudan.handlers.profile_handler import (
    STATE_ALLOW_GENERAL,
    STATE_CITIES_CONFIRM,
    STATE_CITIES_INPUT,
    STATE_EDU_LEVEL,
    STATE_HIGH_SCHOOL_TYPE,
    STATE_KPSS_MORE,
    STATE_KPSS_SCORE,
    STATE_KPSS_TYPE,
    STATE_KPSS_YEAR,
    STATE_MESLEK_CONFIRM,
    STATE_MESLEK_INPUT,
    STATE_PROGRAM_CONFIRM,
    STATE_PROGRAM_INPUT,
    allow_general_selected,
    cities_confirm,
    cities_input,
    edu_level_selected,
    high_school_type_selected,
    kpss_more_choice,
    kpss_score_input,
    kpss_type_input,
    kpss_year_input,
    meslek_confirm,
    meslek_input,
    profile_entry,
    program_confirm,
    program_input,
)
from kamudan.handlers.start_handler import start_command
from kamudan.models import Profile, UserCity, UserKPSS, UserProgram, UserQualificationCode
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.repositories.user_repository import UserRepository
from kamudan.services.qualification_service import QualificationService


def make_mock_update_message(user_id: int, text: str) -> Update:
    """Helper to create a mock message update."""
    update = MagicMock(spec=Update)
    user = MagicMock(spec=User)
    user.id = user_id
    user.username = f"user_{user_id}"
    user.first_name = "Test"
    user.last_name = "User"

    message = MagicMock(spec=Message)
    message.text = text
    message.reply_text = AsyncMock()

    update.effective_user = user
    update.message = message
    update.callback_query = None
    return update


def make_mock_update_callback(user_id: int, callback_data: str) -> Update:
    """Helper to create a mock callback update."""
    update = MagicMock(spec=Update)
    user = MagicMock(spec=User)
    user.id = user_id
    user.username = f"user_{user_id}"
    user.first_name = "Test"
    user.last_name = "User"

    query = MagicMock(spec=CallbackQuery)
    query.data = callback_data
    query.answer = AsyncMock()
    query.edit_message_text = AsyncMock()
    query.message = MagicMock(spec=Message)
    query.message.reply_text = AsyncMock()

    update.effective_user = user
    update.callback_query = query
    update.message = None
    return update


def make_mock_context() -> ContextTypes.DEFAULT_TYPE:
    """Helper to create a mock context with user_data."""
    context = MagicMock()
    context.user_data = {}
    return context


@pytest.fixture(autouse=True)
def setup_env_and_db(test_db: Path, monkeypatch):
    """Ensure repositories use the temporary test database during handler tests."""
    monkeypatch.setattr("kamudan.config.KAMUDAN_DB", test_db)
    monkeypatch.setattr("kamudan.database.KAMUDAN_DB", test_db)
    # Seed qualifications into test_db
    q_repo = QualificationRepository(test_db)
    service = QualificationService(repo=q_repo)
    service.import_all()


@pytest.mark.asyncio
async def test_start_command_new_user_and_returning_user(test_db: Path):
    """Test /start creates new user and never deletes existing profile on return."""
    user_id = 111222333
    update = make_mock_update_message(user_id, "/start")
    context = make_mock_context()

    await start_command(update, context)
    update.message.reply_text.assert_called_once()
    call_text = update.message.reply_text.call_args[1]["text"]
    assert "Profil Oluştur" in call_text or "/profil" in call_text

    # Manually save a profile for this user
    user_repo = UserRepository(test_db)
    prof = Profile(
        user_id=user_id,
        education_level="lisans",
        kpss_year=2024,
        allow_general=True,
        programs=[UserProgram(user_id=user_id, program_name="İktisat")],
        cities=[UserCity(user_id=user_id, city_name="ANKARA")],
        qualification_codes=[UserQualificationCode(user_id=user_id, code="4421", source_type="program")],
    )
    user_repo.save_profile(prof)

    # Re-run /start
    update2 = make_mock_update_message(user_id, "/start")
    await start_command(update2, context)
    call_text2 = update2.message.reply_text.call_args[1]["text"]
    assert "Mevcut Profiliniz" in call_text2
    assert "İktisat" in call_text2

    # Verify profile was NOT deleted
    assert user_repo.has_profile(user_id) is True


@pytest.mark.asyncio
async def test_profil_flow_duz_lise(test_db: Path):
    """Test full sequential profile creation for Düz Lise graduate."""
    user_id = 444555666
    context = make_mock_context()

    # 1. Entry /profil
    up_entry = make_mock_update_message(user_id, "/profil")
    s1 = await profile_entry(up_entry, context)
    assert s1 == STATE_EDU_LEVEL

    # 2. Select Ortaöğretim
    up_edu = make_mock_update_callback(user_id, "edu:ortaogretim")
    s2 = await edu_level_selected(up_edu, context)
    assert s2 == STATE_HIGH_SCHOOL_TYPE

    # 3. Select Düz Lise
    up_hs = make_mock_update_callback(user_id, "hs:duz")
    s3 = await high_school_type_selected(up_hs, context)
    assert s3 == STATE_KPSS_YEAR
    # 2001 code assigned
    draft = context.user_data["profile_draft"]
    assert any(c.code == "2001" for c in draft["qualification_codes"])

    # 4. Enter KPSS Year (valid)
    up_year = make_mock_update_message(user_id, "2024")
    s4 = await kpss_year_input(up_year, context)
    assert s4 == STATE_KPSS_TYPE

    # 4b. Enter KPSS Type
    up_type = make_mock_update_message(user_id, "P94")
    s4b = await kpss_type_input(up_type, context)
    assert s4b == STATE_KPSS_SCORE

    # 5. Skip KPSS Score
    up_score = make_mock_update_callback(user_id, "skip:score")
    s5 = await kpss_score_input(up_score, context)
    assert s5 == STATE_KPSS_MORE

    # 5b. Done with KPSS records
    up_more = make_mock_update_callback(user_id, "kpss:continue")
    s5b = await kpss_more_choice(up_more, context)
    assert s5b == STATE_ALLOW_GENERAL

    # 6. Allow general (Yes)
    up_gen = make_mock_update_callback(user_id, "gen:yes")
    s6 = await allow_general_selected(up_gen, context)
    assert s6 == STATE_CITIES_INPUT
    assert draft["allow_general"] is True

    # 7. Enter Cities (Tümü)
    up_city = make_mock_update_message(user_id, "Tümü")
    s7 = await cities_input(up_city, context)
    assert s7 == STATE_CITIES_CONFIRM
    assert draft["pending_is_all"] is True
    assert len(draft["pending_cities"]) == 81

    # 8. Confirm Cities -> Save
    up_city_cf = make_mock_update_callback(user_id, "cf_city:yes")
    s8 = await cities_confirm(up_city_cf, context)
    assert s8 == ConversationHandler.END

    # Verify profile saved in database!
    user_repo = UserRepository(test_db)
    saved = user_repo.get_profile(user_id)
    assert saved is not None
    assert saved.education_level == "ortaogretim"
    assert saved.high_school_type == "duz"
    assert saved.has_all_cities is True
    assert any(c.code == "2001" for c in saved.qualification_codes)


@pytest.mark.asyncio
async def test_profil_flow_lisans_program_and_cancel(test_db: Path):
    """Test Lisans program matching, double confirmation, and cancellation."""
    user_id = 777888999
    context = make_mock_context()

    # 1. Entry /profil
    up_entry = make_mock_update_message(user_id, "/profil")
    await profile_entry(up_entry, context)

    # 2. Select Lisans
    up_edu = make_mock_update_callback(user_id, "edu:lisans")
    s2 = await edu_level_selected(up_edu, context)
    assert s2 == STATE_PROGRAM_INPUT

    # 3. Enter Bilgisayar Mühendisliği
    up_prog = make_mock_update_message(user_id, "Bilgisayar Mühendisliği")
    s3 = await program_input(up_prog, context)
    assert s3 == STATE_PROGRAM_CONFIRM

    # 4. Confirm program
    up_prog_cf = make_mock_update_callback(user_id, "cf_prog:yes")
    s4 = await program_confirm(up_prog_cf, context)
    assert s4 == STATE_KPSS_YEAR

    draft = context.user_data["profile_draft"]
    # Check that 4531 and general 4001 are both present
    codes = {c.code for c in draft["qualification_codes"]}
    assert "4531" in codes
    assert "4001" in codes

    # 5. Cancel halfway through with /iptal
    up_cancel = make_mock_update_message(user_id, "/iptal")
    s_cancel = await cancel_command(up_cancel, context)
    assert s_cancel == ConversationHandler.END

    # Draft should be cleared
    assert not context.user_data

    # Database must have NO profile for this user
    user_repo = UserRepository(test_db)
    assert user_repo.has_profile(user_id) is False


@pytest.mark.asyncio
async def test_profil_flow_meslek_lisesi(test_db: Path):
    """Test profile flow for Meslek Lisesi with vocational field search and confirmation."""
    user_id = 555666777
    context = make_mock_context()

    # 1. Entry
    await profile_entry(make_mock_update_message(user_id, "/profil"), context)
    # 2. Select Ortaöğretim
    await edu_level_selected(make_mock_update_callback(user_id, "edu:ortaogretim"), context)
    # 3. Select Meslek Lisesi
    s3 = await high_school_type_selected(make_mock_update_callback(user_id, "hs:meslek"), context)
    assert s3 == STATE_MESLEK_INPUT

    # 4. Enter Alan: "Bilişim"
    s4 = await meslek_input(make_mock_update_message(user_id, "Bilişim"), context)
    assert s4 == STATE_MESLEK_CONFIRM
    assert "2011" in context.user_data["profile_draft"]["pending_meslek_codes"]

    # 5. Confirm Codes
    s5 = await meslek_confirm(make_mock_update_callback(user_id, "cf_meslek:yes"), context)
    assert s5 == STATE_KPSS_YEAR
    draft = context.user_data["profile_draft"]
    codes = {c.code for c in draft["qualification_codes"]}
    assert "2011" in codes
    assert "2001" in codes  # General code for middle school

    # 6. Enter Invalid KPSS Year, then valid
    s6_invalid = await kpss_year_input(make_mock_update_message(user_id, "1980"), context)
    assert s6_invalid == STATE_KPSS_YEAR
    s6_valid = await kpss_year_input(make_mock_update_message(user_id, "2024"), context)
    assert s6_valid == STATE_KPSS_TYPE

    # 6b. Enter KPSS Type: P94
    s6b = await kpss_type_input(make_mock_update_message(user_id, "P94"), context)
    assert s6b == STATE_KPSS_SCORE

    # 7. Enter KPSS Score (with comma)
    s7 = await kpss_score_input(make_mock_update_message(user_id, "82,75"), context)
    assert s7 == STATE_KPSS_MORE

    # 7b. Done with KPSS records
    s7b = await kpss_more_choice(make_mock_update_callback(user_id, "kpss:continue"), context)
    assert s7b == STATE_ALLOW_GENERAL

    # 8. Allow general: No
    s8 = await allow_general_selected(make_mock_update_callback(user_id, "gen:no"), context)
    assert s8 == STATE_CITIES_INPUT
    assert draft["allow_general"] is False

    # 9. Enter Cities: "Ankara, İzmir"
    s9 = await cities_input(make_mock_update_message(user_id, "Ankara, İzmir"), context)
    assert s9 == STATE_CITIES_CONFIRM
    assert draft["pending_cities"] == ["ANKARA", "İZMİR"]
    assert draft["pending_is_all"] is False

    # 10. Confirm Cities -> Save
    s10 = await cities_confirm(make_mock_update_callback(user_id, "cf_city:yes"), context)
    assert s10 == ConversationHandler.END

    user_repo = UserRepository(test_db)
    saved = user_repo.get_profile(user_id)
    assert saved is not None
    assert saved.education_level == "ortaogretim"
    assert saved.high_school_type == "meslek"
    assert saved.kpss_score == 82.75
    assert saved.allow_general is False
    assert saved.city_names == {"ANKARA", "İZMİR"}


@pytest.mark.asyncio
async def test_help_command():
    """Test /yardim command output."""
    update = make_mock_update_message(123, "/yardim")
    context = make_mock_context()
    await help_command(update, context)
    update.message.reply_text.assert_called_once()
    text = update.message.reply_text.call_args[0][0]
    assert "KAMUDAN Bot Kullanım Kılavuzu" in text
    assert "/profil" in text


@pytest.mark.asyncio
async def test_profil_flow_multiple_kpss_records(test_db: Path):
    """Test adding multiple KPSS records via 'Başka KPSS ekle' and continuing."""
    user_id = 99887766
    context = make_mock_context()

    # 1. Entry /profil -> Lisans -> Bilgisayar Mühendisliği (auto 4531)
    await profile_entry(make_mock_update_message(user_id, "/profil"), context)
    await edu_level_selected(make_mock_update_callback(user_id, "edu:lisans"), context)
    await program_input(make_mock_update_message(user_id, "Bilgisayar Mühendisliği"), context)
    s_conf = await program_confirm(make_mock_update_callback(user_id, "cf_prog:yes"), context)
    assert s_conf == STATE_KPSS_YEAR

    # 2. First KPSS: 2024 P3 88.50
    await kpss_year_input(make_mock_update_message(user_id, "2024"), context)
    await kpss_type_input(make_mock_update_message(user_id, "P3"), context)
    s_more = await kpss_score_input(make_mock_update_message(user_id, "88.50"), context)
    assert s_more == STATE_KPSS_MORE

    # 3. Choose "Başka KPSS Ekle"
    s_add = await kpss_more_choice(make_mock_update_callback(user_id, "kpss:add_more"), context)
    assert s_add == STATE_KPSS_YEAR

    # 4. Second KPSS: 2025 P1 (skip score / puansız)
    await kpss_year_input(make_mock_update_message(user_id, "2025"), context)
    await kpss_type_input(make_mock_update_message(user_id, "P1"), context)
    s_more2 = await kpss_score_input(make_mock_update_callback(user_id, "skip:score"), context)
    assert s_more2 == STATE_KPSS_MORE

    # 5. Choose "Devam Et"
    s_gen = await kpss_more_choice(make_mock_update_callback(user_id, "kpss:continue"), context)
    assert s_gen == STATE_ALLOW_GENERAL

    # 6. Complete profile
    await allow_general_selected(make_mock_update_callback(user_id, "gen:yes"), context)
    await cities_input(make_mock_update_message(user_id, "Tümü"), context)
    s_end = await cities_confirm(make_mock_update_callback(user_id, "cf_city:yes"), context)
    assert s_end == ConversationHandler.END

    user_repo = UserRepository(test_db)
    saved = user_repo.get_profile(user_id)
    assert saved is not None
    assert len(saved.kpss_records) == 2
    assert saved.kpss_records[0].kpss_year == 2024
    assert saved.kpss_records[0].kpss_type == "P3"
    assert saved.kpss_records[0].kpss_score == 88.50
    assert saved.kpss_records[1].kpss_year == 2025
    assert saved.kpss_records[1].kpss_type == "P1"
    assert saved.kpss_records[1].kpss_score is None


@pytest.mark.asyncio
async def test_profil_flow_skip_kpss_completely(test_db: Path):
    """Test skipping KPSS entirely during profile creation."""
    user_id = 99887755
    context = make_mock_context()

    await profile_entry(make_mock_update_message(user_id, "/profil"), context)
    await edu_level_selected(make_mock_update_callback(user_id, "edu:lisans"), context)
    await program_input(make_mock_update_message(user_id, "Hukuk"), context)
    await program_confirm(make_mock_update_callback(user_id, "cf_prog:yes"), context)

    # Click Skip KPSS button at year prompt
    s_gen = await kpss_year_input(make_mock_update_callback(user_id, "skip:kpss"), context)
    assert s_gen == STATE_ALLOW_GENERAL

    await allow_general_selected(make_mock_update_callback(user_id, "gen:yes"), context)
    await cities_input(make_mock_update_message(user_id, "Ankara"), context)
    await cities_confirm(make_mock_update_callback(user_id, "cf_city:yes"), context)

    user_repo = UserRepository(test_db)
    saved = user_repo.get_profile(user_id)
    assert saved is not None
    assert len(saved.kpss_records) == 0
    assert saved.kpss_year is None
    assert saved.kpss_score is None

