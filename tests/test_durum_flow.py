"""Tests for /durum command and individual field-level editing flows."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
import pytest
from telegram import CallbackQuery, Message, Update, User
from telegram.ext import ContextTypes, ConversationHandler

from kamudan.handlers.durum_handler import (
    STATE_DURUM_MENU,
    STATE_EDIT_ALLOW_GEN,
    STATE_EDIT_CITIES_CONFIRM,
    STATE_EDIT_CITIES_INPUT,
    STATE_EDIT_EDU_CONFIRM,
    STATE_EDIT_EDU_SELECT,
    STATE_EDIT_KPSS_MENU,
    STATE_EDIT_KPSS_SCORE,
    STATE_EDIT_KPSS_SELECT_RECORD,
    STATE_EDIT_KPSS_FIELD_MENU,
    STATE_EDIT_KPSS_TYPE,
    STATE_EDIT_KPSS_YEAR,
    STATE_EDIT_PROG_CONFIRM,
    STATE_EDIT_PROG_INPUT,
    cancel_edit,
    durum_entry,
    edit_allow_gen_selected,
    edit_cities_confirm,
    edit_cities_input,
    edit_edu_confirm,
    edit_edu_selected,
    edit_kpss_field_choice,
    edit_kpss_menu_action,
    edit_kpss_score_input,
    edit_kpss_select_record,
    edit_kpss_type_input,
    edit_kpss_year_input,
    edit_prog_confirm,
    edit_prog_input,
    handle_edit_menu_choice,
)
from kamudan.models import Profile, UserCity, UserKPSS, UserProgram, UserQualificationCode
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.repositories.user_repository import UserRepository
from kamudan.services.qualification_service import QualificationService


def make_mock_update_message(user_id: int, text: str) -> Update:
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
    context = MagicMock()
    context.user_data = {}
    return context


@pytest.fixture(autouse=True)
def setup_env_and_db(test_db: Path, monkeypatch):
    """Ensure repositories use the temporary test database during handler tests."""
    monkeypatch.setattr("kamudan.config.KAMUDAN_DB", test_db)
    monkeypatch.setattr("kamudan.database.KAMUDAN_DB", test_db)
    q_repo = QualificationRepository(test_db)
    service = QualificationService(repo=q_repo)
    service.import_all()


@pytest.fixture
def seeded_user_profile(test_db: Path) -> Profile:
    """Create and persist a complete baseline profile for testing."""
    user_id = 999111222
    user_repo = UserRepository(test_db)
    user_repo.get_or_create_user(user_id, username="seeded_user", first_name="Mehmet")

    profile = Profile(
        user_id=user_id,
        education_level="lisans",
        kpss_year=2024,
        kpss_score=85.50,
        allow_general=True,
        programs=[UserProgram(user_id=user_id, program_name="İktisat")],
        cities=[UserCity(user_id=user_id, city_name="ANKARA")],
        qualification_codes=[
            UserQualificationCode(user_id=user_id, code="4421", source_type="program"),
            UserQualificationCode(user_id=user_id, code="4001", source_type="general_2001_3001_4001"),
        ],
    )
    user_repo.save_profile(profile)
    return profile


@pytest.mark.asyncio
async def test_durum_without_profile_redirects():
    """Accessing /durum without an existing profile must prompt to create one."""
    user_id = 123000999
    update = make_mock_update_message(user_id, "/durum")
    context = make_mock_context()

    state = await durum_entry(update, context)
    assert state == ConversationHandler.END
    update.message.reply_text.assert_called_once()
    text = update.message.reply_text.call_args[0][0]
    assert "Kayıtlı Profiliniz Bulunmamaktadır" in text
    assert "/profil" in text


@pytest.mark.asyncio
async def test_durum_shows_summary_and_keyboard(seeded_user_profile: Profile):
    """Accessing /durum with an active profile displays full summary and edit buttons."""
    user_id = seeded_user_profile.user_id
    update = make_mock_update_message(user_id, "/durum")
    context = make_mock_context()

    state = await durum_entry(update, context)
    assert state == STATE_DURUM_MENU
    update.message.reply_text.assert_called_once()
    text = update.message.reply_text.call_args[0][0]
    assert "Profil Durumunuz" in text
    assert "İktisat" in text
    assert "4421" in text
    assert "85.50" in text


@pytest.mark.asyncio
async def test_edit_single_field_kpss_year_others_remain(seeded_user_profile: Profile, test_db: Path):
    """Editing a KPSS record must preserve all other profile fields completely unchanged."""
    user_id = seeded_user_profile.user_id
    context = make_mock_context()
    context.user_data["current_profile"] = seeded_user_profile

    # 1. Click edit KPSS
    up_click = make_mock_update_callback(user_id, "edit:kpss")
    s1 = await handle_edit_menu_choice(up_click, context)
    assert s1 == STATE_EDIT_KPSS_MENU

    # 2. Choose edit record
    up_edit_list = make_mock_update_callback(user_id, "kpss_action:edit_list")
    s2 = await edit_kpss_menu_action(up_edit_list, context)
    assert s2 == STATE_EDIT_KPSS_SELECT_RECORD

    # 3. Select first record (index 0) -> opens field selector
    up_sel = make_mock_update_callback(user_id, "kpss_sel:0")
    s3 = await edit_kpss_select_record(up_sel, context)
    assert s3 == STATE_EDIT_KPSS_FIELD_MENU

    # 3b. Choose full record sequential edit
    up_field = make_mock_update_callback(user_id, "kpss_field:all")
    s3b = await edit_kpss_field_choice(up_field, context)
    assert s3b == STATE_EDIT_KPSS_YEAR

    # 4. Enter new valid year: 2025
    up_year = make_mock_update_message(user_id, "2025")
    s4 = await edit_kpss_year_input(up_year, context)
    assert s4 == STATE_EDIT_KPSS_TYPE

    # 5. Enter type: P3
    up_type = make_mock_update_message(user_id, "P3")
    s5 = await edit_kpss_type_input(up_type, context)
    assert s5 == STATE_EDIT_KPSS_SCORE

    # 6. Enter score: 85.50
    up_score = make_mock_update_message(user_id, "85.50")
    s6 = await edit_kpss_score_input(up_score, context)
    assert s6 == STATE_DURUM_MENU

    # Verify database
    user_repo = UserRepository(test_db)
    updated = user_repo.get_profile(user_id)
    assert updated is not None
    assert updated.kpss_year == 2025  # Changed!
    assert updated.kpss_records[0].kpss_year == 2025
    assert updated.kpss_records[0].kpss_type == "P3"
    assert updated.kpss_records[0].kpss_score == 85.50
    # Unchanged fields
    assert updated.education_level == "lisans"
    assert updated.allow_general is True
    assert [p.program_name for p in updated.programs] == ["İktisat"]
    assert updated.city_names == {"ANKARA"}
    assert "4421" in updated.all_codes


@pytest.mark.asyncio
async def test_durum_kpss_add_and_delete_record(seeded_user_profile: Profile, test_db: Path):
    """Adding and deleting individual KPSS records in /durum."""
    user_id = seeded_user_profile.user_id
    context = make_mock_context()
    context.user_data["current_profile"] = seeded_user_profile

    # 1. Add new record
    up_click = make_mock_update_callback(user_id, "edit:kpss")
    await handle_edit_menu_choice(up_click, context)

    up_add = make_mock_update_callback(user_id, "kpss_action:add")
    s_add = await edit_kpss_menu_action(up_add, context)
    assert s_add == STATE_EDIT_KPSS_YEAR

    await edit_kpss_year_input(make_mock_update_message(user_id, "2026"), context)
    await edit_kpss_type_input(make_mock_update_message(user_id, "P1"), context)
    s_fin = await edit_kpss_score_input(make_mock_update_callback(user_id, "skip:score"), context)
    assert s_fin == STATE_DURUM_MENU

    user_repo = UserRepository(test_db)
    prof = user_repo.get_profile(user_id)
    assert len(prof.kpss_records) == 2
    assert prof.kpss_records[1].kpss_year == 2026
    assert prof.kpss_records[1].kpss_type == "P1"
    assert prof.kpss_records[1].kpss_score is None

    # 2. Delete the newly added record (index 1)
    context.user_data["current_profile"] = prof
    await handle_edit_menu_choice(make_mock_update_callback(user_id, "edit:kpss"), context)
    s_del_menu = await edit_kpss_menu_action(make_mock_update_callback(user_id, "kpss_action:delete_list"), context)
    assert s_del_menu == STATE_EDIT_KPSS_SELECT_RECORD

    s_del_fin = await edit_kpss_select_record(make_mock_update_callback(user_id, "kpss_sel:1"), context)
    assert s_del_fin == STATE_DURUM_MENU

    prof_after_del = user_repo.get_profile(user_id)
    assert len(prof_after_del.kpss_records) == 1
    assert prof_after_del.kpss_records[0].kpss_year == 2024


@pytest.mark.asyncio
async def test_clear_all_kpss_records(seeded_user_profile: Profile, test_db: Path):
    """'Tüm KPSS Kayıtlarını Kaldır' must clear all records while preserving other fields."""
    user_id = seeded_user_profile.user_id
    context = make_mock_context()
    context.user_data["current_profile"] = seeded_user_profile

    # Click edit KPSS -> Clear All
    await handle_edit_menu_choice(make_mock_update_callback(user_id, "edit:kpss"), context)
    s_clr = await edit_kpss_menu_action(make_mock_update_callback(user_id, "kpss_action:clear_all"), context)
    assert s_clr == STATE_DURUM_MENU

    user_repo = UserRepository(test_db)
    prof = user_repo.get_profile(user_id)
    assert len(prof.kpss_records) == 0
    assert prof.kpss_year is None
    assert prof.kpss_score is None
    assert [p.program_name for p in prof.programs] == ["İktisat"]
    assert prof.city_names == {"ANKARA"}



@pytest.mark.asyncio
async def test_edit_edu_level_confirm_and_cancel(seeded_user_profile: Profile, test_db: Path):
    """Changing education level requires explicit confirmation; cancellation preserves current data."""
    user_id = seeded_user_profile.user_id
    context = make_mock_context()

    # 1. Click edit edu level
    up_click = make_mock_update_callback(user_id, "edit:edu")
    s1 = await handle_edit_menu_choice(up_click, context)
    assert s1 == STATE_EDIT_EDU_CONFIRM

    # 2. Cancel warning
    up_cancel = make_mock_update_callback(user_id, "cancel:edit")
    s_cancel = await cancel_edit(up_cancel, context)
    assert s_cancel == STATE_DURUM_MENU

    # Ensure profile was NOT modified
    user_repo = UserRepository(test_db)
    intact = user_repo.get_profile(user_id)
    assert intact.education_level == "lisans"
    assert [p.program_name for p in intact.programs] == ["İktisat"]

    # 3. Now confirm warning
    context.user_data["current_profile"] = intact
    up_confirm = make_mock_update_callback(user_id, "cf_educhg:yes")
    s2 = await edit_edu_confirm(up_confirm, context)
    assert s2 == STATE_EDIT_EDU_SELECT

    # 4. Choose Ön lisans
    up_onlisans = make_mock_update_callback(user_id, "edu:onlisans")
    s3 = await edit_edu_selected(up_onlisans, context)
    assert s3 == STATE_EDIT_PROG_INPUT

    # 5. Type "Adalet"
    up_prog = make_mock_update_message(user_id, "Adalet")
    s4 = await edit_prog_input(up_prog, context)
    assert s4 == STATE_EDIT_PROG_CONFIRM

    # 6. Confirm new program
    up_prog_cf = make_mock_update_callback(user_id, "cf_p_edit:yes")
    s5 = await edit_prog_confirm(up_prog_cf, context)
    assert s5 == STATE_DURUM_MENU

    # Verify updated profile: edu level is onlisans, program is Adalet (3003 + 3001), but kpss_year/cities preserved!
    updated = user_repo.get_profile(user_id)
    assert updated.education_level == "onlisans"
    assert [p.program_name for p in updated.programs] == ["Adalet"]
    assert "3003" in updated.all_codes
    assert "3001" in updated.all_codes
    # Preserved fields
    assert updated.kpss_year == 2024
    assert updated.kpss_score == 85.50
    assert updated.city_names == {"ANKARA"}


@pytest.mark.asyncio
async def test_edit_program_double_confirmation(seeded_user_profile: Profile, test_db: Path):
    """Editing program for current education level requires double confirmation."""
    user_id = seeded_user_profile.user_id
    context = make_mock_context()

    # 1. Click edit program
    up_click = make_mock_update_callback(user_id, "edit:program")
    s1 = await handle_edit_menu_choice(up_click, context)
    assert s1 == STATE_EDIT_PROG_INPUT

    # 2. Type "Bilgisayar Mühendisliği"
    up_prog = make_mock_update_message(user_id, "Bilgisayar Mühendisliği")
    s2 = await edit_prog_input(up_prog, context)
    assert s2 == STATE_EDIT_PROG_CONFIRM

    # 3. Reject ("Hayır, Yeniden Gir")
    up_reject = make_mock_update_callback(user_id, "cf_p_edit:no")
    s3 = await edit_prog_confirm(up_reject, context)
    assert s3 == STATE_EDIT_PROG_INPUT

    # Database must still have original program "İktisat"
    user_repo = UserRepository(test_db)
    mid_check = user_repo.get_profile(user_id)
    assert [p.program_name for p in mid_check.programs] == ["İktisat"]

    # 4. Re-enter and confirm
    await edit_prog_input(up_prog, context)
    up_accept = make_mock_update_callback(user_id, "cf_p_edit:yes")
    s4 = await edit_prog_confirm(up_accept, context)
    assert s4 == STATE_DURUM_MENU

    # Now program is updated to Bilgisayar Mühendisliği (4531)
    final = user_repo.get_profile(user_id)
    assert [p.program_name for p in final.programs] == ["Bilgisayar Mühendisliği"]
    assert "4531" in final.all_codes
    assert final.education_level == "lisans"
    assert final.city_names == {"ANKARA"}
