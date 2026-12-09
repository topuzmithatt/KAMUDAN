"""Integration and mock tests for /ilanlar command and interactive UI flow."""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
import pytest
from telegram import CallbackQuery, Message, Update, User
from telegram.ext import ContextTypes

from kamudan.handlers.ilanlar_handler import (
    ilanlar_callback_handler,
    ilanlar_command,
    split_telegram_message,
    start_profil_callback_handler,
)
from kamudan.models import (
    Job,
    JobPosition,
    Profile,
    SourceEvidence,
    UncontrolledCondition,
    UserCity,
    UserKPSS,
    UserProgram,
    UserQualificationCode,
)
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.repositories.user_repository import UserRepository
from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter
from kamudan.services.qualification_service import QualificationService

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "ornek_ilan_pozisyonlari.json"


def make_mock_update_message(user_id: int, text: str = "/ilanlar") -> Update:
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
def seed_real_positions(test_db: Path) -> list[JobPosition]:
    """Import the 18 real fixture positions into the test DB."""
    q_repo = QualificationRepository(test_db)
    adapter = KariyerKapisiAdapter(qualification_repo=q_repo)
    with open(FIXTURE_PATH, "r", encoding="utf-8") as f:
        raw_positions = json.load(f)

    job, adapted_positions = adapter.adapt_job(
        raw_positions,
        fallback_job_id="KK-TEST-01",
        fallback_title="Düzce Üniversitesi Personel Alımı",
        fallback_institution="Düzce Üniversitesi Rektörlüğü",
    )
    job.application_end = "2026-12-31"
    job.link = "https://kariyerkapisi.cbiko.gov.tr/ilan/test-1"

    j_repo = JobRepository(test_db)
    saved_job, _ = j_repo.upsert_job(job, adapted_positions)
    # Return fresh loaded positions with DB ids
    loaded_job = j_repo.get_job_by_source_id("KK-TEST-01")
    return loaded_job.positions if loaded_job else []


@pytest.mark.asyncio
async def test_ilanlar_no_profile_redirects():
    """If user has no profile, /ilanlar must prompt to create one with a button."""
    user_id = 111222333
    update = make_mock_update_message(user_id, "/ilanlar")
    context = make_mock_context()

    await ilanlar_command(update, context)

    update.message.reply_text.assert_called_once()
    args, kwargs = update.message.reply_text.call_args
    text = args[0]
    reply_markup = kwargs.get("reply_markup")

    assert "Profil Bulunamadı" in text
    assert "/profil" in text
    assert reply_markup is not None
    assert reply_markup.inline_keyboard[0][0].callback_data == "start_profil"

    # Test clicking start_profil button
    cb_update = make_mock_update_callback(user_id, "start_profil")
    await start_profil_callback_handler(cb_update, context)
    cb_update.callback_query.answer.assert_called_once()
    cb_update.callback_query.message.reply_text.assert_called_once()
    btn_text = cb_update.callback_query.message.reply_text.call_args[0][0]
    assert "/profil" in btn_text


@pytest.mark.asyncio
async def test_ilanlar_sections_matching_and_unverified(test_db: Path, seed_real_positions: list[JobPosition]):
    """
    Profile with Lisans / Hemşirelik / 4605 / 2026 P3 / DÜZCE:
    - Eşleşenler: #11 Hemşire
    - Doğrulanamayanlar: #1 Büro Personeli (UNRESOLVED)
    - Uyumsuzlar: hidden by default
    - Card has all required fields and never uses 'Kesinlikle uygun'.
    """
    user_id = 999888111
    user_repo = UserRepository(test_db)
    user_repo.get_or_create_user(user_id, username="hemsire_user", first_name="Ayşe")

    profile = Profile(
        user_id=user_id,
        education_level="lisans",
        allow_general=True,
        programs=[
            UserProgram(user_id=user_id, program_name="Hemşirelik"),
            UserProgram(user_id=user_id, program_name="İşletme Yönetimi"),
        ],
        qualification_codes=[UserQualificationCode(user_id=user_id, code="4605", source_type="program")],
        kpss_records=[UserKPSS(user_id=user_id, kpss_year=2026, kpss_type="P3", kpss_score=85.0)],
        cities=[UserCity(user_id=user_id, city_name="DÜZCE")],
    )
    user_repo.save_profile(profile)

    update = make_mock_update_message(user_id, "/ilanlar")
    context = make_mock_context()

    await ilanlar_command(update, context)

    update.message.reply_text.assert_called_once()
    args, kwargs = update.message.reply_text.call_args
    text = args[0]
    assert kwargs.get("parse_mode") == "HTML"

    # Default /ilanlar opens on 🟢 Eşleşenler cleanly (🟡 Doğrulanamayanlar moved to its own tab!)
    assert "🟢 Eşleşenler" in text
    assert "HEMŞİRE" in text
    assert "BÜRO PERSONELİ" not in text
    assert "Uyumsuz" not in text  # Incompatible hidden by default!

    # Verify compact card structure (no redundant boilerplate, clickable link, no "Kesinlikle uygun")
    assert "🏢 " in text
    assert "📅 " in text
    assert "🔗 " in text
    assert "kesinlikle uygun" not in text.lower()

    # Verify 🟡 Belirsiz tab button exists and reveals BÜRO PERSONELİ cleanly
    reply_markup = update.message.reply_text.call_args[1].get("reply_markup")
    assert reply_markup is not None
    unver_btn = None
    for row in reply_markup.inline_keyboard:
        for btn in row:
            if "Belirsiz" in btn.text:
                unver_btn = btn
    assert unver_btn is not None
    assert unver_btn.callback_data == f"ilan_pg:{user_id}:1:0:unverified"

    cb_unv = make_mock_update_callback(user_id, unver_btn.callback_data)
    await ilanlar_callback_handler(cb_unv, context)
    unv_text = cb_unv.callback_query.edit_message_text.call_args[0][0]
    assert "🟡 Doğrulanamayanlar" in unv_text
    assert "BÜRO PERSONELİ" in unv_text
    assert "HEMŞİRE" not in unv_text


@pytest.mark.asyncio
async def test_ilanlar_incompatible_toggle(test_db: Path, seed_real_positions: list[JobPosition]):
    """Clicking 'Uyumsuzları da göster' reveals incompatible postings; clicking 'Uyumsuzları gizle' hides them."""
    user_id = 999888111
    user_repo = UserRepository(test_db)
    user_repo.get_or_create_user(user_id, username="hemsire_user", first_name="Ayşe")
    profile = Profile(
        user_id=user_id,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=user_id, program_name="Hemşirelik")],
        qualification_codes=[UserQualificationCode(user_id=user_id, code="4605", source_type="program")],
        kpss_records=[UserKPSS(user_id=user_id, kpss_year=2026, kpss_type="P3", kpss_score=85.0)],
        cities=[UserCity(user_id=user_id, city_name="DÜZCE")],
    )
    user_repo.save_profile(profile)

    context = make_mock_context()

    # 1. Click toggle ON: show incompatible
    cb_on = make_mock_update_callback(user_id, f"ilan_pg:{user_id}:1:1")
    await ilanlar_callback_handler(cb_on, context)

    cb_on.callback_query.edit_message_text.assert_called_once()
    edited_text = cb_on.callback_query.edit_message_text.call_args[0][0]
    reply_markup = cb_on.callback_query.edit_message_text.call_args[1].get("reply_markup")

    # Incompatible items now shown (or summary indicates they are included in total)
    assert "Uyumsuz" in edited_text
    # Toggle button now says "Uyumsuzları gizle"
    hide_btn = None
    for row in reply_markup.inline_keyboard:
        for btn in row:
            if "Uyumsuzları gizle" in btn.text:
                hide_btn = btn
    assert hide_btn is not None
    assert hide_btn.callback_data == f"ilan_pg:{user_id}:1:0"

    # 2. Click toggle OFF: hide incompatible
    cb_off = make_mock_update_callback(user_id, f"ilan_pg:{user_id}:1:0")
    await ilanlar_callback_handler(cb_off, context)

    cb_off.callback_query.edit_message_text.assert_called_once()
    off_text = cb_off.callback_query.edit_message_text.call_args[0][0]
    off_markup = cb_off.callback_query.edit_message_text.call_args[1].get("reply_markup")

    # Incompatible items hidden again and button reverted
    assert "🔴" not in off_text
    show_btn = None
    for row in off_markup.inline_keyboard:
        for btn in row:
            if "Uyumsuz" in btn.text and "gizle" not in btn.text:
                show_btn = btn
    assert show_btn is not None
    assert show_btn.callback_data == f"ilan_pg:{user_id}:1:1"


@pytest.mark.asyncio
async def test_ilanlar_pagination(test_db: Path, seed_real_positions: list[JobPosition]):
    """With show_incompatible=True, all 18 positions are paginated (5 per page -> 4 pages)."""
    user_id = 999888111
    user_repo = UserRepository(test_db)
    user_repo.get_or_create_user(user_id, username="hemsire_user", first_name="Ayşe")
    profile = Profile(
        user_id=user_id,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=user_id, program_name="Hemşirelik")],
        qualification_codes=[UserQualificationCode(user_id=user_id, code="4605", source_type="program")],
        kpss_records=[UserKPSS(user_id=user_id, kpss_year=2026, kpss_type="P3", kpss_score=85.0)],
        cities=[UserCity(user_id=user_id, city_name="DÜZCE")],
    )
    user_repo.save_profile(profile)

    context = make_mock_context()

    # Request Page 2 with show_incompatible=True
    cb_page2 = make_mock_update_callback(user_id, f"ilan_pg:{user_id}:2:1")
    await ilanlar_callback_handler(cb_page2, context)

    cb_page2.callback_query.edit_message_text.assert_called_once()
    page2_text = cb_page2.callback_query.edit_message_text.call_args[0][0]
    page2_markup = cb_page2.callback_query.edit_message_text.call_args[1].get("reply_markup")
    if page2_markup is None and cb_page2.callback_query.message.reply_text.called:
        page2_markup = cb_page2.callback_query.message.reply_text.call_args[1].get("reply_markup")

    assert "Sayfa 2/4" in page2_text

    # Verify navigation buttons: Prev, Current, Next
    assert page2_markup is not None
    nav_buttons = [btn.text for row in page2_markup.inline_keyboard for btn in row]
    assert any("◀️ Önceki" in b for b in nav_buttons)
    assert any("Sonraki ▶️" in b for b in nav_buttons)


def test_telegram_4096_character_message_splitting():
    """Verify split_telegram_message splits oversized content safely within 4000 characters."""
    long_line = "A" * 1500
    oversized_text = f"{long_line}\n{long_line}\n{long_line}\n{long_line}"  # > 6000 chars

    chunks = split_telegram_message(oversized_text, max_length=4000)
    assert len(chunks) >= 2
    for chunk in chunks:
        assert len(chunk) <= 4000
    # Reassembled content contains the full text
    assert "\n".join(chunks) == oversized_text


@pytest.mark.asyncio
async def test_ilanlar_allow_general_filtering(test_db: Path, seed_real_positions: list[JobPosition]):
    """When allow_general=False, 2001, 3001, 4001 positions are excluded and a notice is displayed."""
    user_id = 777666555
    user_repo = UserRepository(test_db)
    user_repo.get_or_create_user(user_id, username="strict_user", first_name="Fatma")
    profile = Profile(
        user_id=user_id,
        education_level="onlisans",
        allow_general=False,  # Disallows 2001/3001/4001 general postings
        programs=[UserProgram(user_id=user_id, program_name="Bilgisayar Programcılığı")],
        qualification_codes=[UserQualificationCode(user_id=user_id, code="3249", source_type="program")],
        kpss_records=[UserKPSS(user_id=user_id, kpss_year=2024, kpss_type="P93", kpss_score=80.0)],
        cities=[UserCity(user_id=user_id, city_name="DÜZCE")],
    )
    user_repo.save_profile(profile)

    update = make_mock_update_message(user_id, "/ilanlar")
    context = make_mock_context()

    await ilanlar_command(update, context)

    update.message.reply_text.assert_called_once()
    text = update.message.reply_text.call_args[0][0]

    # Verify notice that general postings were hidden
    assert "genel kodlu (2001/3001/4001) ilan" in text
    assert "gizlendi" in text


@pytest.mark.asyncio
async def test_ilanlar_foreign_user_callback_rejected(test_db: Path):
    """An attacker or different user clicking a callback button belonging to another user must be blocked with an alert."""
    owner_id = 111
    attacker_id = 999

    cb = make_mock_update_callback(attacker_id, f"ilan_pg:{owner_id}:1:0")
    context = make_mock_context()

    await ilanlar_callback_handler(cb, context)

    # Must answer with alert to the attacker and NOT edit the message
    cb.callback_query.answer.assert_called_once()
    call_kwargs = cb.callback_query.answer.call_args[1]
    assert call_kwargs.get("show_alert") is True
    alert_text = cb.callback_query.answer.call_args[0][0]
    assert "başka bir kullanıcıya aittir" in alert_text
    cb.callback_query.edit_message_text.assert_not_called()


@pytest.mark.asyncio
async def test_ilanlar_corrupted_callback_handled_gracefully():
    """Corrupted, malformed, or stale callback data must not crash the bot."""
    user_id = 555
    context = make_mock_context()

    # Stale/empty prefix
    cb1 = make_mock_update_callback(user_id, "ilan_invalid")
    await ilanlar_callback_handler(cb1, context)
    cb1.callback_query.answer.assert_called_once()
    assert "zaman aşımına uğramış" in cb1.callback_query.answer.call_args[0][0]

    # Non-integer target user
    cb2 = make_mock_update_callback(user_id, "ilan_pg:not_an_int:1:0")
    await ilanlar_callback_handler(cb2, context)
    cb2.callback_query.answer.assert_called_once()
    assert "Geçersiz işlem verisi" in cb2.callback_query.answer.call_args[0][0]


@pytest.mark.asyncio
async def test_ilanlar_detail_view(test_db: Path, seed_real_positions: list[JobPosition]):
    """Clicking 'Detay' button opens position detail with raw condition lines and uncontrolled conditions."""
    user_id = 999888111
    pos = seed_real_positions[0]
    pos_id = pos.id
    assert pos_id is not None

    context = make_mock_context()
    cb_detay = make_mock_update_callback(user_id, f"ilan_dt:{user_id}:{pos_id}:1:0")

    await ilanlar_callback_handler(cb_detay, context)

    cb_detay.callback_query.edit_message_text.assert_called_once()
    detay_text = cb_detay.callback_query.edit_message_text.call_args[0][0]
    detay_markup = cb_detay.callback_query.edit_message_text.call_args[1].get("reply_markup")

    assert "POZİSYON DETAYI" in detay_text
    assert "İlanın Ham Koşul Satırları:" in detay_text
    assert "Kontrol Edilmeyen Şartların Tam Listesi:" in detay_text
    assert "Önemli Hatırlatma" in detay_text

    # Back button to return to list
    back_btn = detay_markup.inline_keyboard[0][0]
    assert "İlan Listesine Dön" in back_btn.text
    assert back_btn.callback_data == f"ilan_pg:{user_id}:1:0"


def test_ilanlar_html_escaping_special_chars():
    """Special characters _, *, <, >, & in title and institution must be escaped safely without parsing errors."""
    import xml.etree.ElementTree as ET
    from kamudan.handlers.ilanlar_handler import format_position_card
    from kamudan.models import MatchResult, MatchingStatus

    job = Job(
        source_job_id="TEST-HTML-1",
        source_hash="dummy_hash_1",
        raw_data="{}",
        title="<Mühendis & Uzman * Bilgi_İşlem>",
        institution="<Sağlık & Sosyal> Hizmetler * Müsteşarlığı_",
        application_end="2026-12-31",
        link="https://kariyerkapisi.cbiko.gov.tr/ilan?id=1&ref=test",
    )
    pos = JobPosition(
        job_id=1,
        title="<Kıdemli_Yazılımcı * Uzman & Analist>",
        education_level="lisans",
        quota=2,
        city="ANKARA & İSTANBUL",
        kpss_required=True,
        kpss_year=2024,
        kpss_type="P3",
        uncontrolled_conditions=["cinsiyet: &lt;Erkek&gt;"],
    )
    res = MatchResult(
        position_title="<Kıdemli_Yazılımcı * Uzman & Analist>",
        status=MatchingStatus.ESLESIYOR,
        matched_fields=["education", "city", "kpss"],
        unverified_fields=[],
        conflicted_fields=[],
        explanation="Test açıklama: <uygun & geçerli>",
        evidence_notes=[],
    )

    card = format_position_card(job, pos, res, index_on_page=1)

    # 1. Verify escaping of <, >, & in user/source strings
    assert "&lt;Kıdemli_Yazılımcı * Uzman &amp; Analist&gt;" in card
    assert "&lt;Sağlık &amp; Sosyal&gt; Hizmetler * Müsteşarlığı_" in card
    assert "&lt;uygun &amp; geçerli&gt;" in card
    assert "<Mühendis" not in card
    assert "<Sağlık" not in card

    # 2. Verify bold tags for headers and field names
    assert "<b>1. &lt;Kıdemli_Yazılımcı * Uzman &amp; Analist&gt;</b>" in card
    assert "🏢 <b>Kurum:</b>" in card
    assert "📅 <b>Son Başvuru:</b>" in card
    assert "📍 <b>İl:</b>" in card
    assert "👥 <b>Kontenjan:</b>" in card
    assert "🔗 <b>İlan Sayfası:</b>" in card
    assert "✅ <b>Eşleşen Alanlar:</b>" in card
    assert "⚠️ <b>Belirsiz/Çelişen Alanlar:</b>" in card
    assert "📋 <b>Kontrol edilmeyen:</b> Cinsiyet" in card
    assert "💬 <b>Açıklama:</b>" in card

    # 3. Verify XML/HTML validity of formatted card
    # In XML, <br> or & should not be unclosed; Telegram HTML tags allowed: <b>, <i>, <a>
    wrapped = f"<div>{card}</div>".replace("\n", "<br/>")
    # ET parse must succeed without syntax error
    try:
        ET.fromstring(wrapped)
    except ET.ParseError as e:
        pytest.fail(f"HTML card parsing failed on special characters: {e}\nCard:\n{card}")


def test_kpss_not_required_card_formatting_eczaci():
    """When KPSS is not required (e.g. Eczacı), card shows 'KPSS: aranmıyor' and KPSS is NOT listed in Eşleşen Alanlar."""
    from kamudan.handlers.ilanlar_handler import format_position_card
    from kamudan.matching import MatchingEngine
    from kamudan.models import MatchResult, MatchingStatus

    engine = MatchingEngine()
    pos = JobPosition(
        job_id=1,
        title="Eczacı",
        education_level="lisans",
        qualification_codes=["4131"],
        kpss_required=False,
        kpss_type=None,
        kpss_year=None,
        city="DÜZCE",
    )
    job = Job(
        source_job_id="KK-TEST-02",
        source_hash="dummy_hash_2",
        raw_data="{}",
        title="Düzce Üniversitesi Eczacı Alımı",
        institution="Düzce Üniversitesi Rektörlüğü",
    )
    prof = Profile(
        user_id=123,
        education_level="lisans",
        programs=[UserProgram(user_id=123, program_name="Eczacılık")],
        qualification_codes=[UserQualificationCode(user_id=123, code="4131", source_type="program")],
        kpss_records=[UserKPSS(user_id=123, kpss_year=2024, kpss_type="P3", kpss_score=80.0)],
        cities=[UserCity(user_id=123, city_name="DÜZCE")],
    )

    res = engine.match(prof, pos)
    card = format_position_card(job, pos, res, index_on_page=1)

    # 1. KPSS must NOT be in matched_fields
    assert "kpss" not in res.matched_fields

    # 2. Card must display 'KPSS: aranmıyor'
    assert "📊 <b>KPSS:</b> aranmıyor" in card

    # 3. 'KPSS' must NOT appear in 'Eşleşen Alanlar' line
    for line in card.split("\n"):
        if "Eşleşen Alanlar:" in line:
            assert "KPSS" not in line


@pytest.mark.asyncio
async def test_ilanlar_empty_kpss_type_header_warning(test_db: Path, seed_real_positions: list[JobPosition]):
    """If profile contains a KPSS record without type, /ilanlar header must show a warning notice."""
    user_id = 999111222
    user_repo = UserRepository(test_db)
    user_repo.get_or_create_user(user_id, username="null_type_user", first_name="Ali")
    profile = Profile(
        user_id=user_id,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=user_id, program_name="Hemşirelik")],
        qualification_codes=[UserQualificationCode(user_id=user_id, code="4605", source_type="program")],
        kpss_records=[UserKPSS(user_id=user_id, kpss_year=2026, kpss_type=None, kpss_score=85.0)],
        cities=[UserCity(user_id=user_id, city_name="DÜZCE")],
    )
    user_repo.save_profile(profile)

    update = make_mock_update_message(user_id, "/ilanlar")
    context = make_mock_context()

    await ilanlar_command(update, context)

    assert update.message.reply_text.call_count >= 1
    all_texts = "\n".join(call[0][0] for call in update.message.reply_text.call_args_list)

    # Must contain warning at top of message
    assert "Profilinizde puan türü belirtilmemiş KPSS kaydı bulunmaktadır" in all_texts
    assert "/durum" in all_texts


def test_ilanlar_card_shows_advertisement_title():
    """Card header must display advertisement_title (e.g. 20260309 - KORUMA VE GÜVENLİK GÖREVLİSİ (HASTANE))."""
    from kamudan.handlers.ilanlar_handler import format_position_card
    from kamudan.models import MatchResult, MatchingStatus

    job = Job(
        source_job_id="TEST-JOB-01",
        source_hash="h1",
        raw_data="{}",
        title="Düzce Üniversitesi Personel Alımı",
        institution="Düzce Üniversitesi",
    )
    pos = JobPosition(
        job_id=1,
        title="KORUMA VE GÜVENLİK GÖREVLİSİ",
        advertisement_title="20260309 - KORUMA VE GÜVENLİK GÖREVLİSİ (HASTANE)",
        quota=2,
        city="DÜZCE",
    )
    res = MatchResult(
        position_title=pos.advertisement_title,
        status=MatchingStatus.ESLESIYOR,
        matched_fields=["city"],
    )

    card = format_position_card(job, pos, res, index_on_page=1)
    # Per A7, leading advertisement number is stripped from display title
    assert "<b>1. KORUMA VE GÜVENLİK GÖREVLİSİ (HASTANE)</b>" in card
    assert "20260309 - " not in card


def test_ilanlar_card_uncontrolled_conditions_summary_line():
    """Stage 10.3: Uncontrolled conditions in cards are summarized on a single line with critical warning."""
    from kamudan.handlers.ilanlar_handler import format_position_card
    from kamudan.models import MatchResult, MatchingStatus

    job = Job(
        source_job_id="TEST-JOB-02",
        source_hash="h2",
        raw_data="{}",
        title="Güvenlik Alımı",
        institution="Düzce Üniversitesi",
    )
    pos = JobPosition(
        job_id=1,
        title="KORUMA VE GÜVENLİK GÖREVLİSİ",
        advertisement_title="20260309 - KORUMA VE GÜVENLİK GÖREVLİSİ",
        uncontrolled_conditions=[
            "cinsiyet: Erkek",
            "Diğer şartlar (ayrıştırılamadı): 5188 sayılı Kanun şartları",
        ],
    )
    res = MatchResult(
        position_title=pos.title,
        status=MatchingStatus.ESLESIYOR,
    )

    card = format_position_card(job, pos, res, index_on_page=1)
    assert "📋 <b>Kontrol edilmeyen:</b> Cinsiyet · Özel Güvenlik 5188" in card
    assert "⚠️ <b>Başvurmadan önce kendiniz kontrol edin:</b> Cinsiyet · Özel Güvenlik 5188" in card

