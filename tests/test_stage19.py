"""Tests for Stage 19: Extended DB-backed extra profile fields and KPSS P-code guide & quick buttons."""

from __future__ import annotations

from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest
from telegram import CallbackQuery, Message, Update, User

from kamudan.database import get_db_connection, init_db
from kamudan.handlers.durum_handler import (
    STATE_DURUM_MENU,
    STATE_EDIT_CERTS_MENU,
    STATE_EDIT_EXTRA_CHOICE,
    STATE_EDIT_HEIGHT_WEIGHT,
    STATE_EDIT_KPSS_SCORE,
    STATE_EDIT_KPSS_TYPE,
    edit_certs_menu_action,
    edit_extra_choice_action,
    edit_extras_menu_choice,
    edit_height_weight_input,
    edit_kpss_field_choice,
    edit_kpss_type_input,
)
from kamudan.handlers.profile_handler import (
    STATE_KPSS_SCORE,
    STATE_KPSS_TYPE,
    kpss_type_input,
    kpss_year_input,
)
from kamudan.keyboards.profile_keyboards import KPSS_TYPE_GUIDE_TEXT, get_kpss_type_keyboard
from kamudan.matching import MatchingEngine
from kamudan.models import (
    JobPosition,
    MatchingStatus,
    Profile,
    UncontrolledCondition,
    UserCity,
    UserKPSS,
    UserProgram,
    UserQualificationCode,
)
from kamudan.repositories.user_repository import UserRepository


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
    upd.effective_user = user
    upd.callback_query = q
    upd.message = None
    return upd


def _mk_ctx() -> MagicMock:
    ctx = MagicMock()
    ctx.user_data = {}
    return ctx


def _base_profile(user_id: int = 9001, **extras) -> Profile:
    return Profile(
        user_id=user_id,
        education_level="onlisans",
        allow_general=True,
        programs=[UserProgram(user_id=user_id, program_name="Büro Yönetimi")],
        qualification_codes=[UserQualificationCode(user_id=user_id, code="3001", source_type="general_2001_3001_4001")],
        kpss_records=[UserKPSS(user_id=user_id, kpss_year=2026, kpss_type="P93", kpss_score=80.0)],
        cities=[UserCity(user_id=user_id, city_name="TÜMÜ", is_all=True)],
        **extras,
    )


def _pos(title: str, cond_text: str) -> JobPosition:
    return JobPosition(
        source_position_id=f"p-{abs(hash(title + cond_text)) % 100000}",
        title=title,
        city="ANKARA",
        education_level="onlisans",
        qualification_codes=["3001"],
        kpss_required=True,
        kpss_year=2026,
        kpss_type="P93",
        kpss_min_score=60.0,
        uncontrolled_conditions=[UncontrolledCondition(type="diger", raw_text=cond_text)],
    )


def test_matching_all_extended_db_extra_fields() -> None:
    """Gender, Experience, Shift, Travel, Military, Formal Student, Height/Weight, and Certificates."""
    engine = MatchingEngine()

    p_kgg_male = _pos(
        "Koruma ve Güvenlik Görevlisi (KGG-1) - Erkek",
        "5188 sayılı Özel Güvenlik kimlik kartı. Boyunun 170 cm den kısa olmaması, boy uzunluğu cm cinsinden son 2 rakamı ile kilosu arasında farkın 15 den fazla 13 den az olmaması. Askerlik ile ilişiği bulunmamak. Örgün öğretime devam eden öğrenci olmamak.",
    )
    p_exp = _pos("BİLİŞİM PERSONELİ", "Alanında en az 5 (beş) yıl tecrübe sahibi olmak.")
    p_shift = _pos("DESTEK PERSONELİ", "Vardiyalı çalışma sistemine göre çalıştırılabilir.")
    p_travel = _pos("TEKNİKER", "Seyahate ve arazide çalışmaya engeli bulunmamak.")
    p_meb = _pos("VHKİ", "MEB onaylı bilgisayar sertifikasına sahip olmak.")

    # Restricted / non-matching profile
    prof_fail = _base_profile(
        gender="kadin",
        experience_years=2,
        accepts_shift=False,
        accepts_travel=False,
        military_status="yapilmadi",
        is_formal_student=True,
        height_cm=162,
        weight_kg=85,
        certificates=[],
    )
    r_kgg = engine.match(prof_fail, p_kgg_male)
    assert r_kgg.status == MatchingStatus.UYUMSUZ
    assert {"gender", "formal_student", "height_weight", "certificates"}.issubset(set(r_kgg.conflicted_fields))
    assert "military" not in r_kgg.conflicted_fields  # Female users are never blocked on military!

    r_exp = engine.match(prof_fail, p_exp)
    assert r_exp.status == MatchingStatus.UYUMSUZ
    assert any("5 yıl" in x for x in r_exp.near_miss_reasons)

    r_shift = engine.match(prof_fail, p_shift)
    assert r_shift.status == MatchingStatus.UYUMSUZ
    assert any("vardiyalı" in x.lower() for x in r_shift.near_miss_reasons)

    r_travel = engine.match(prof_fail, p_travel)
    assert r_travel.status == MatchingStatus.UYUMSUZ
    assert any("seyahat" in x.lower() for x in r_travel.near_miss_reasons)

    r_meb = engine.match(prof_fail, p_meb)
    assert r_meb.status == MatchingStatus.UYUMSUZ
    assert "certificates" in r_meb.conflicted_fields

    # Computer graduate satisfies MEB computer certificate automatically
    prof_comp = _base_profile(certificates=[])
    prof_comp.programs = [UserProgram(user_id=9001, program_name="Bilgisayar Programcılığı")]
    assert engine.match(prof_comp, p_meb).status == MatchingStatus.ESLESIYOR

    # Fully qualified male security candidate (silahlı satisfies silahsız too!)
    prof_ok = _base_profile(
        gender="erkek",
        experience_years=6,
        accepts_shift=True,
        accepts_travel=True,
        military_status="tecilli",
        is_formal_student=False,
        height_cm=178,
        weight_kg=76,
        certificates=["ozel_guvenlik_silahli"],
    )
    assert engine.match(prof_ok, p_kgg_male).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_ok, p_exp).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_ok, p_shift).status == MatchingStatus.ESLESIYOR
    assert engine.match(prof_ok, p_travel).status == MatchingStatus.ESLESIYOR


@pytest.mark.asyncio
async def test_migration_v9_persistence_and_durum_extended_menus(tmp_path: Path, monkeypatch) -> None:
    db_file = str(tmp_path / "v9.sqlite3")
    init_db(db_file)
    init_db(db_file)
    monkeypatch.setattr("kamudan.database.KAMUDAN_DB", Path(db_file))
    monkeypatch.setattr("kamudan.config.KAMUDAN_DB", Path(db_file))

    with get_db_connection(db_file, read_only=True) as conn:
        assert conn.execute("SELECT MAX(version) FROM schema_migrations").fetchone()[0] == 9

    user_repo = UserRepository(db_file)
    user_repo.get_or_create_user(9002, "u9002", "Veli", "Test")
    prof = _base_profile(user_id=9002)
    user_repo.save_profile(prof)

    ctx = _mk_ctx()
    ctx.user_data["current_profile"] = prof

    # Gender -> erkek
    assert await edit_extras_menu_choice(_mk_cb(9002, "extra:gender"), ctx) == STATE_EDIT_EXTRA_CHOICE
    assert await edit_extra_choice_action(_mk_cb(9002, "exval:gender:erkek"), ctx) == STATE_DURUM_MENU

    # Experience -> 3 yıl
    ctx.user_data["current_profile"] = user_repo.get_profile(9002)
    assert await edit_extras_menu_choice(_mk_cb(9002, "extra:experience"), ctx) == STATE_EDIT_EXTRA_CHOICE
    assert await edit_extra_choice_action(_mk_cb(9002, "exval:exp:3"), ctx) == STATE_DURUM_MENU

    # Height & weight -> 175 72
    ctx.user_data["current_profile"] = user_repo.get_profile(9002)
    assert await edit_extras_menu_choice(_mk_cb(9002, "extra:hw"), ctx) == STATE_EDIT_HEIGHT_WEIGHT
    assert await edit_height_weight_input(_mk_msg(9002, "175 72"), ctx) == STATE_DURUM_MENU

    # Certificates multi-toggle -> select src + save
    ctx.user_data["current_profile"] = user_repo.get_profile(9002)
    assert await edit_extras_menu_choice(_mk_cb(9002, "extra:certs"), ctx) == STATE_EDIT_CERTS_MENU
    assert await edit_certs_menu_action(_mk_cb(9002, "cert_tog:src"), ctx) == STATE_EDIT_CERTS_MENU
    assert await edit_certs_menu_action(_mk_cb(9002, "cert_act:save"), ctx) == STATE_DURUM_MENU

    loaded = user_repo.get_profile(9002)
    assert loaded.gender == "erkek"
    assert loaded.experience_years == 3
    assert loaded.height_cm == 175
    assert loaded.weight_kg == 72
    assert loaded.certificates == ["src"]


@pytest.mark.asyncio
async def test_kpss_pcode_guide_and_one_tap_buttons_in_profile_and_durum(tmp_path: Path, monkeypatch) -> None:
    """Both /profil and /durum show P94/P93/P3 guide and accept one-tap kpss_type_pick callbacks."""
    db_file = str(tmp_path / "kpss_guide.sqlite3")
    init_db(db_file)
    monkeypatch.setattr("kamudan.database.KAMUDAN_DB", Path(db_file))
    monkeypatch.setattr("kamudan.config.KAMUDAN_DB", Path(db_file))

    assert "P94" in KPSS_TYPE_GUIDE_TEXT and "P93" in KPSS_TYPE_GUIDE_TEXT and "P3" in KPSS_TYPE_GUIDE_TEXT
    kb_onlisans = get_kpss_type_keyboard("onlisans")
    assert kb_onlisans.inline_keyboard[0][0].callback_data == "kpss_type_pick:P93"
    kb_lise = get_kpss_type_keyboard("ortaogretim")
    assert kb_lise.inline_keyboard[0][0].callback_data == "kpss_type_pick:P94"
    kb_lisans = get_kpss_type_keyboard("lisans")
    assert kb_lisans.inline_keyboard[0][0].callback_data == "kpss_type_pick:P3"

    # /profil flow: year -> shows guide + buttons -> tap P93
    ctx_p = _mk_ctx()
    ctx_p.user_data["profile_draft"] = {"education_level": "onlisans"}
    upd_yr = _mk_msg(9003, "2026")
    assert await kpss_year_input(upd_yr, ctx_p) == STATE_KPSS_TYPE
    prompt_txt = upd_yr.message.reply_text.call_args.args[0]
    assert "P93" in prompt_txt and "P94" in prompt_txt and "P3" in prompt_txt

    upd_pick = _mk_cb(9003, "kpss_type_pick:P93")
    assert await kpss_type_input(upd_pick, ctx_p) == STATE_KPSS_SCORE
    assert ctx_p.user_data["profile_draft"]["pending_kpss_type"] == "P93"

    # /durum flow: single-field type edit -> tap P94 -> saves immediately
    user_repo = UserRepository(db_file)
    user_repo.get_or_create_user(9004, "u9004", "Can", "Test")
    prof = _base_profile(user_id=9004)
    user_repo.save_profile(prof)

    ctx_d = _mk_ctx()
    ctx_d.user_data["current_profile"] = prof
    ctx_d.user_data["edit_draft"] = {"kpss_op": "edit", "editing_kpss_idx": 0}
    upd_fld = _mk_cb(9004, "kpss_field:type")
    assert await edit_kpss_field_choice(upd_fld, ctx_d) == STATE_EDIT_KPSS_TYPE
    assert "P93" in upd_fld.callback_query.edit_message_text.call_args.args[0]

    assert await edit_kpss_type_input(_mk_cb(9004, "kpss_type_pick:P94"), ctx_d) == STATE_DURUM_MENU
    assert user_repo.get_profile(9004).kpss_records[0].kpss_type == "P94"

