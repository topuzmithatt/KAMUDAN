"""Unit tests for Stage 10.3: Shortened card view, uncontrolled conditions summary, and 'Şartların tamamı' detail message."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
import pytest

from kamudan.handlers.ilanlar_handler import (
    MAX_CARD_NOTE_CHARS,
    MAX_TELEGRAM_MSG_LEN,
    clean_display_title,
    format_all_conditions_message,
    format_card_uncontrolled_summary,
    format_position_card,
    render_ilanlar_page,
    sartlarin_tamami_callback_handler,
    split_telegram_message,
)
from kamudan.matching import MatchingEngine
from kamudan.models import (
    Job,
    JobPosition,
    MatchResult,
    MatchingStatus,
    Profile,
    UserKPSS,
    UserProgram,
)
from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter


@pytest.fixture
def adapter():
    return KariyerKapisiAdapter()


@pytest.fixture
def real_fixtures(adapter):
    liste_path = Path("tests/fixtures/gercek/liste_yaniti.json")
    liste_data = json.loads(liste_path.read_text(encoding="utf-8"))
    items = adapter.parse_list(liste_data)
    items_by_guid = {it["raw"].get("guid"): it["raw"] for it in items if "raw" in it}

    alt_duzce = json.loads(Path("tests/fixtures/gercek/altilanlar_duzce.json").read_text(encoding="utf-8"))
    alt_itu = json.loads(Path("tests/fixtures/gercek/altilanlar_itu.json").read_text(encoding="utf-8"))
    oniz_duzce = json.loads(Path("tests/fixtures/gercek/onizleme_duzce.json").read_text(encoding="utf-8"))
    oniz_itu = json.loads(Path("tests/fixtures/gercek/onizleme_itu.json").read_text(encoding="utf-8"))

    item_d = items_by_guid.get("9a12db48-03c8-46f2-8276-adfec8e26efa")
    item_i = items_by_guid.get("cb266bf7-8022-4349-b285-053be1f91922")

    job_d, pos_d = adapter.adapt_real_job(item_d, alt_duzce, preview_data=oniz_duzce, fallback_job_id="9a12db48-03c8-46f2-8276-adfec8e26efa")
    job_i, pos_i = adapter.adapt_real_job(item_i, alt_itu, preview_data=oniz_itu, fallback_job_id="cb266bf7-8022-4349-b285-053be1f91922")

    job_d.positions = pos_d
    job_i.positions = pos_i
    return {"job_d": job_d, "job_i": job_i, "pos_d": pos_d, "pos_i": pos_i}


def test_real_cards_generation_and_length(real_fixtures):
    """Verify card generation on real fixtures (İTÜ KGG-1, Düzce Koruma ve Güvenlik, Düzce Anestezi, İTÜ DP-1) and check card length."""
    job_i = real_fixtures["job_i"]
    job_d = real_fixtures["job_d"]

    # 1. İTÜ KGG-1
    pos_kgg1 = next(p for p in job_i.positions if "KGG-1" in (p.advertisement_title or p.title))
    res_kgg1 = MatchResult(status=MatchingStatus.ESLESIYOR, position_title=pos_kgg1.title)
    card_kgg1 = format_position_card(job_i, pos_kgg1, res_kgg1, index_on_page=1)

    assert "KGG-1" in card_kgg1
    assert "📋 <b>Kontrol edilmeyen:</b>" in card_kgg1
    assert "⚠️ <b>Başvurmadan önce kendiniz kontrol edin:</b>" in card_kgg1
    assert "Cinsiyet" in card_kgg1
    assert "Özel Güvenlik 5188" in card_kgg1
    assert "Askerlik" in card_kgg1
    assert "Yaş" in card_kgg1
    # Check length constraint (target: ~900 chars)
    kgg1_len = len(card_kgg1)
    assert kgg1_len <= 900, f"İTÜ KGG-1 card length ({kgg1_len}) exceeds 900 characters"

    # 2. Düzce Koruma ve Güvenlik
    pos_duzce_sec = next(p for p in job_d.positions if "20260308" in (p.advertisement_title or ""))
    res_duzce_sec = MatchResult(status=MatchingStatus.ESLESIYOR, position_title=pos_duzce_sec.title)
    card_duzce_sec = format_position_card(job_d, pos_duzce_sec, res_duzce_sec, index_on_page=1)
    # A7 check: leading 20260308 - stripped
    assert "<b>1. KORUMA VE GÜVENLİK GÖREVLİSİ</b>" in card_duzce_sec
    assert "20260308 - " not in card_duzce_sec
    assert "📋 <b>Kontrol edilmeyen:</b>" in card_duzce_sec

    # 3. Düzce Anestezi
    pos_anestezi = next(p for p in job_d.positions if "ANESTEZİ" in (p.advertisement_title or p.title).upper())
    res_anestezi = MatchResult(status=MatchingStatus.ESLESIYOR, position_title=pos_anestezi.title)
    card_anestezi = format_position_card(job_d, pos_anestezi, res_anestezi, index_on_page=1)
    # Anestezi has non-critical uncontrolled conditions (Sağlık, Örgün Öğrenci)
    assert "📋 <b>Kontrol edilmeyen:</b>" in card_anestezi
    assert "Sağlık" in card_anestezi
    # No critical categories -> warning line is not shown
    assert "⚠️ <b>Başvurmadan önce kendiniz kontrol edin:</b>" not in card_anestezi

    # 4. İTÜ DP-1
    pos_dp1 = next(p for p in job_i.positions if "DP-1" in (p.advertisement_title or p.title))
    res_dp1 = MatchResult(status=MatchingStatus.ESLESIYOR, position_title=pos_dp1.title)
    card_dp1 = format_position_card(job_i, pos_dp1, res_dp1, index_on_page=1)
    assert "Destek Personeli DP-1" in card_dp1
    assert "📋 <b>Kontrol edilmeyen:</b>" in card_dp1
    assert "Yaş" in card_dp1


def test_button_visibility_and_callback_data(real_fixtures):
    """Test button presence: positions with uncontrolled conditions have '📋 Şartların tamamı' button, positions without do not."""
    job_i = real_fixtures["job_i"]
    job_d = real_fixtures["job_d"]

    pos_kgg1 = next(p for p in job_i.positions if "KGG-1" in (p.advertisement_title or p.title))
    pos_no_cond = JobPosition(
        job_id=1,
        title="Şartsız Pozisyon",
        uncontrolled_conditions=[],
        general_conditions="{}",
    )

    pos_kgg1.id = 101
    pos_no_cond.id = 102

    res1 = MatchResult(status=MatchingStatus.ESLESIYOR, position_title=pos_kgg1.title)
    res2 = MatchResult(status=MatchingStatus.ESLESIYOR, position_title=pos_no_cond.title)

    # Context mock
    update = MagicMock()
    update.message = AsyncMock()
    context = MagicMock()
    context.user_data = {}

    service = MagicMock()
    service.get_user_profile.return_value = Profile(user_id=1, education_level="onlisans")
    service.evaluate_all_jobs.return_value = (
        [(job_i, pos_kgg1, res1), (job_d, pos_no_cond, res2)],
        [],
        [],
        0,
        0,
    )

    import asyncio
    asyncio.run(render_ilanlar_page(update, context, user_id=1, page=1, show_incompatible=False, service=service))

    call_args = update.message.reply_text.call_args
    reply_markup = call_args[1].get("reply_markup")
    assert reply_markup is not None

    sart_buttons = []
    for row in reply_markup.inline_keyboard:
        for btn in row:
            if btn.callback_data and btn.callback_data.startswith("sart:"):
                sart_buttons.append(btn)

    # Only pos_kgg1 has uncontrolled conditions; pos_no_cond does not.
    assert len(sart_buttons) == 1
    btn = sart_buttons[0]
    assert btn.text == "📋 1. kartın şartları"
    assert btn.callback_data == "sart:101"
    # Ensure callback data fits within 64 bytes
    assert len(btn.callback_data.encode("utf-8")) <= 64
    btn = sart_buttons[0]
    assert btn.text == "📋 1. kartın şartları"
    assert btn.callback_data == "sart:101"
    # Ensure callback data fits within 64 bytes
    assert len(btn.callback_data.encode("utf-8")) <= 64


def test_max_card_note_chars_220_limit():
    """Verify that uncontrolled categories summary line never exceeds MAX_CARD_NOTE_CHARS (220) and appends '+N şart daha'."""
    pos = JobPosition(
        job_id=1,
        title="Test Pozisyon",
        uncontrolled_conditions=[
            "cinsiyet: Erkek",
            "35 yaşını doldurmamış olmak",
            "boy 170 kilo 70",
            "5188 sayılı Kanun şartları",
            "askerlik ile ilişiği bulunmamak",
            "dövmesi bulunmamak",
            "ehliyet belgesine sahip olmak",
            "örgün öğrenci olmamak",
            "vardiya sistemi uygulanmaktadır",
            "diğer şart 1",
            "diğer şart 2",
        ],
    )
    summary = format_card_uncontrolled_summary(pos)
    assert summary != ""
    lines = [line for line in summary.split("\n") if line.strip()]
    first_line_clean = lines[0].replace("<b>", "").replace("</b>", "")
    assert len(first_line_clean) <= MAX_CARD_NOTE_CHARS
    assert "📋 Kontrol edilmeyen:" in first_line_clean
    assert "⚠️ <b>Başvurmadan önce kendiniz kontrol edin:</b>" in summary


def test_format_all_conditions_message(real_fixtures):
    """Verify format_all_conditions_message: categories, Görev Tanımı exclusion, 300 char truncation, and HTML escaping."""
    job_i = real_fixtures["job_i"]
    pos_kgg1 = next(p for p in job_i.positions if "KGG-1" in (p.advertisement_title or p.title))

    # Add a mock condition with Görev Tanımı and a very long condition > 300 chars
    long_cond = "X" * 350
    pos_kgg1.uncontrolled_conditions = list(pos_kgg1.uncontrolled_conditions) + [
        "GÖREV TANIMI: Güvenlik nöbeti tutmak, turnikeleri kontrol etmek...",
        f"Özel Şart: {long_cond}",
    ]

    msg = format_all_conditions_message(job_i, pos_kgg1)

    assert "📋 <b>ŞARTLARIN TAMAMI</b>" in msg
    assert "🏢 <b>Kurum:</b>" in msg
    assert "📌 <b>Pozisyon:</b>" in msg
    assert "🆔 <b>İlan No:</b>" in msg
    # Görev tanımı excluded
    assert "GÖREV TANIMI" not in msg
    assert "turnikeleri kontrol etmek" not in msg
    # Truncation at 300 chars
    assert "..." in msg
    assert ("X" * 300) not in msg
    # Category headers
    assert "<b>🔹 Cinsiyet</b>" in msg
    assert "<b>🔹 Özel Güvenlik 5188</b>" in msg


def test_split_telegram_message_4096_limit():
    """Verify split_telegram_message splits texts longer than 4096 chars."""
    long_text = ("Satır bilgisi burada yer alıyor.\n" * 200)
    assert len(long_text) > 4096
    chunks = split_telegram_message(long_text, max_length=MAX_TELEGRAM_MSG_LEN)
    assert len(chunks) > 1
    for c in chunks:
        assert len(c) <= 4096


@pytest.mark.asyncio
async def test_sartlarin_tamami_callback_handler_position_not_found():
    """If position is not found in DB, return Turkish warning message."""
    update = MagicMock()
    query = MagicMock()
    query.data = "sart:999999"
    query.answer = AsyncMock()
    query.message = MagicMock()
    query.message.reply_text = AsyncMock()
    update.callback_query = query
    context = MagicMock()

    await sartlarin_tamami_callback_handler(update, context)

    query.answer.assert_awaited_once()
    query.message.reply_text.assert_awaited_once()
    assert "Pozisyon bilgisi bulunamadı" in query.message.reply_text.call_args[0][0]


@pytest.mark.asyncio
async def test_sartlarin_tamami_callback_handler_corrupted_data():
    """If callback data is corrupted (e.g. 'sart:'), ignore silently and answer query."""
    update = MagicMock()
    query = MagicMock()
    query.data = "sart:"
    query.answer = AsyncMock()
    query.message = MagicMock()
    query.message.reply_text = AsyncMock()
    update.callback_query = query
    context = MagicMock()

    await sartlarin_tamami_callback_handler(update, context)

    query.answer.assert_awaited_once()
    query.message.reply_text.assert_not_awaited()
