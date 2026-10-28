"""Aşama 13.1 tests: Verify that 'süresi dolmuş ilan gizlendi' info notice is removed
from /ilanlar page while expired jobs continue to be filtered out correctly.
"""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock
import pytest
from telegram import Message, Update, User
from telegram.ext import ContextTypes

from kamudan.database import init_db
from kamudan.handlers.ilanlar_handler import IlanlarService, ilanlar_command
from kamudan.models import (
    Profile,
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


def make_mock_update(user_id: int, text: str = "/ilanlar") -> Update:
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


def make_mock_context() -> ContextTypes.DEFAULT_TYPE:
    context = MagicMock()
    context.user_data = {}
    return context


@pytest.fixture
def duzce_and_itu_db(tmp_path: Path):
    """Setup a temporary database with real Düzce and İTÜ job fixtures."""
    db_file = tmp_path / "stage13_1.sqlite3"
    init_db(db_file)

    q_repo = QualificationRepository(str(db_file))
    q_service = QualificationService(data_dir=Path("data"), repo=q_repo)
    q_service.import_all()

    adapter = KariyerKapisiAdapter(q_repo)
    job_repo = JobRepository(str(db_file))

    # 1. Düzce (bitTarih: 2026-10-28T16:00:00)
    alt_d = json.loads(Path("tests/fixtures/gercek/altilanlar_duzce.json").read_text(encoding="utf-8"))
    prev_d = json.loads(Path("tests/fixtures/gercek/onizleme_duzce.json").read_text(encoding="utf-8"))
    job_d, pos_d = adapter.adapt_real_job(
        list_item={
            "guid": "9a12db48-03c8-46f2-8276-adfec8e26efa",
            "kurumAdi": "Düzce Üniversitesi Rektörlüğü",
            "bitTarih": prev_d.get("bitTarih"),
            "basTarih": prev_d.get("basTarih"),
            "basvuruLinki": None,
        },
        positions_data=alt_d,
        preview_data=prev_d,
        fallback_job_id="9a12db48-03c8-46f2-8276-adfec8e26efa",
    )
    job_repo.upsert_job_detailed(job_d, pos_d)

    # 2. İTÜ (bitTarih: 2026-10-27T23:59:00)
    alt_i = json.loads(Path("tests/fixtures/gercek/altilanlar_itu.json").read_text(encoding="utf-8"))
    prev_i = json.loads(Path("tests/fixtures/gercek/onizleme_itu.json").read_text(encoding="utf-8"))
    job_i, pos_i = adapter.adapt_real_job(
        list_item={
            "guid": "cb266bf7-8022-4349-b285-053be1f91922",
            "kurumAdi": "İstanbul Teknik Üniversitesi",
            "bitTarih": prev_i.get("bitTarih"),
            "basTarih": prev_i.get("basTarih"),
            "basvuruLinki": None,
        },
        positions_data=alt_i,
        preview_data=prev_i,
        fallback_job_id="cb266bf7-8022-4349-b285-053be1f91922",
    )
    job_repo.upsert_job_detailed(job_i, pos_i)

    return db_file


@pytest.mark.asyncio
async def test_expired_notice_removed_and_active_duzce_cards_displayed(duzce_and_itu_db: Path):
    """
    Aşama 13.1 verification:
    - Real Düzce + İTÜ fixture in tmp DB.
    - Reference time 'now' set to 2026-10-28 10:00 UTC (İTÜ 2026-10-27 is expired, Düzce 2026-10-28 16:00 is active).
    - Page text must NOT contain 'süresi dolmuş' notice.
    - Düzce cards must be visible.
    - Summary line must keep '(ve N gizli uyumsuz)'.
    """
    user_id = 123456789
    user_repo = UserRepository(str(duzce_and_itu_db))
    user_repo.get_or_create_user(user_id, username="hemsire_user", first_name="Ayse")

    # Profile matching Düzce Hemşire (lisans, 4605, KPSS 2026 P3, Düzce)
    profile = Profile(
        user_id=user_id,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=user_id, program_name="Hemşirelik")],
        qualification_codes=[UserQualificationCode(user_id=user_id, code="4605", source_type="program")],
        kpss_records=[UserKPSS(user_id=user_id, kpss_year=2026, kpss_type="P3", kpss_score=82.0)],
        cities=[UserCity(user_id=user_id, city_name="DÜZCE")],
    )
    user_repo.save_profile(profile)

    service = IlanlarService(str(duzce_and_itu_db))
    now = datetime.datetime(2026, 10, 28, 10, 0, tzinfo=datetime.timezone.utc)

    update = make_mock_update(user_id, "/ilanlar")
    context = make_mock_context()

    await ilanlar_command(update, context, service=service, now=now)

    update.message.reply_text.assert_called_once()
    reply_text = update.message.reply_text.call_args[0][0]

    # 1. Must NOT contain "süresi dolmuş" in any form
    assert "süresi dolmuş" not in reply_text.lower()
    assert "suresi dolmus" not in reply_text.lower()

    # 2. Düzce cards must be visible
    assert "Düzce Üniversitesi" in reply_text
    assert "HEMŞİRE" in reply_text

    # 3. İTÜ positions must NOT appear (since İTÜ deadline 2026-10-27 has passed)
    assert "İstanbul Teknik Üniversitesi" not in reply_text

    # 4. Summary line must preserve '(ve N gizli uyumsuz)'
    assert "(ve " in reply_text and "gizli uyumsuz)" in reply_text


@pytest.mark.asyncio
async def test_all_expired_jobs_empty_result_no_expired_notice(duzce_and_itu_db: Path):
    """
    When all jobs are expired, the empty result message must not mention expired jobs.
    """
    user_id = 123456789
    user_repo = UserRepository(str(duzce_and_itu_db))
    user_repo.get_or_create_user(user_id, username="hemsire_user", first_name="Ayse")

    profile = Profile(
        user_id=user_id,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=user_id, program_name="Hemşirelik")],
        qualification_codes=[UserQualificationCode(user_id=user_id, code="4605", source_type="program")],
        kpss_records=[UserKPSS(user_id=user_id, kpss_year=2026, kpss_type="P3", kpss_score=82.0)],
        cities=[UserCity(user_id=user_id, city_name="DÜZCE")],
    )
    user_repo.save_profile(profile)

    service = IlanlarService(str(duzce_and_itu_db))
    # 2026-10-29: Both İTÜ (2026-10-27) and Düzce (2026-10-28) deadlines have passed
    now = datetime.datetime(2026, 10, 29, 10, 0, tzinfo=datetime.timezone.utc)

    update = make_mock_update(user_id, "/ilanlar")
    context = make_mock_context()

    await ilanlar_command(update, context, service=service, now=now)

    update.message.reply_text.assert_called_once()
    reply_text = update.message.reply_text.call_args[0][0]

    # Must NOT mention expired jobs
    assert "süresi dolmuş" not in reply_text.lower()
    assert "suresi dolmus" not in reply_text.lower()

    # Must display empty result message without expired notice
    assert "Profilinize uygun ilan bulunamadı." in reply_text or "Şu an profilinize uygun açık ilan bulunamadı." in reply_text
