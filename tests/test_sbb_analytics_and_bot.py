"""Tests for enriched SBB historical analytics (`sbb_analytics.py`), CLI flags, and Telegram /analiz & /kurum."""

from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from kamudan.bot import BOT_COMMANDS, build_application
from kamudan.cli import main as cli_main
from kamudan.database import init_db
from kamudan.handlers.analytics_handler import analiz_command, kurum_command
from kamudan.handlers.help_handler import HELP_TEXT
from kamudan.models import Job, JobPosition
from kamudan.repositories.job_repository import JobRepository
from kamudan.services.sbb_analytics import (
    analyze_sbb_database,
    format_institution_history_report,
    format_telegram_analysis_message,
    get_institution_history,
)


def _seed_analytics_db(tmp_path: Path) -> str:
    db_file = str(tmp_path / "analytics_m11.sqlite3")
    init_db(db_file)
    repo = JobRepository(db_file)

    jobs_to_add = [
        (
            Job(
                source_job_id="sbb:ACT01",
                title="35 MÜFETTİŞ YARDIMCISI ALACAK",
                institution="SAĞLIK BAKANLIĞI",
                application_start="2026-12-05T00:00:00",
                application_end="2026-12-31T23:59:00",
                link="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=ACT01",
                source_hash="h1",
                raw_data=json.dumps({"source": "sbb_kamuilan", "is_active": True, "archive_category": "A Grubu Memur"}),
                ilan_turu="SBB Kamu İlanı",
            ),
            [
                JobPosition(
                    source_position_id="sbb:ACT01:p0",
                    title="Müfettiş Yardımcısı (I. Grup)",
                    education_level="lisans",
                    kpss_type="P48",
                    kpss_min_score=80.0,
                    kpss_year=2026,
                    general_conditions=json.dumps({"kpss_types": ["P48"]}),
                ),
                JobPosition(
                    source_position_id="sbb:ACT01:p1",
                    title="Müfettiş Yardımcısı (II. Grup)",
                    education_level="lisans",
                    kpss_type="P4",
                    kpss_min_score=80.0,
                    kpss_year=2026,
                    general_conditions=json.dumps({"kpss_types": ["P4"]}),
                ),
            ],
        ),
        (
            Job(
                source_job_id="sbb:ARC2025_1",
                title="1000 SÖZLEŞMELİ PERSONEL ALACAK",
                institution="SAĞLIK BAKANLIĞI",
                application_start="2025-12-10T00:00:00",
                application_end="2025-12-20T23:59:00",
                link="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=ARC2025_1",
                source_hash="h2",
                raw_data=json.dumps(
                    {
                        "source": "sbb_kamuilan",
                        "is_active": False,
                        "is_archive": True,
                        "archive_year": 2025,
                        "archive_category": "4/B Sözleşmeli",
                        "metadata_only": True,
                    }
                ),
                ilan_turu="SBB Arşiv İlanı",
            ),
            [
                JobPosition(
                    source_position_id="sbb:ARC2025_1:p0",
                    title="1000 SÖZLEŞMELİ PERSONEL ALACAK",
                    education_level="onlisans",
                    kpss_type="P93",
                    kpss_min_score=65.0,
                    general_conditions=json.dumps({"kpss_types": ["P93"]}),
                )
            ],
        ),
        (
            Job(
                source_job_id="sbb:ARC2024_1",
                title="50 MEMUR ALACAK",
                institution="BURSA BÜYÜKŞEHİR BELEDİYE BAŞKANLIĞI",
                application_start="2024-11-15T00:00:00",
                application_end="2024-11-25T23:59:00",
                link="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=ARC2024_1",
                source_hash="h3",
                raw_data=json.dumps(
                    {
                        "source": "sbb_kamuilan",
                        "is_active": False,
                        "is_archive": True,
                        "archive_year": 2024,
                        "archive_category": "B Grubu Memur",
                    }
                ),
                ilan_turu="SBB Arşiv İlanı",
            ),
            [
                JobPosition(
                    source_position_id="sbb:ARC2024_1:p0",
                    title="Zabıta Memuru",
                    education_level="lisans",
                    kpss_type="P3",
                    kpss_min_score=70.0,
                    general_conditions=json.dumps({"kpss_types": ["P3"]}),
                )
            ],
        ),
    ]
    for jb, pos_list in jobs_to_add:
        repo.upsert_job(jb, pos_list)
    return db_file


def test_sbb_analytics_seasonality_year_filter_and_kpss_trends(tmp_path: Path) -> None:
    db_file = _seed_analytics_db(tmp_path)

    full = analyze_sbb_database(db_file)
    assert full["total_sbb_jobs"] == 3
    assert full["active_jobs"] == 1
    assert full["passive_jobs"] == 2
    assert full["by_year"] == {"2024": 1, "2025": 1, "2026": 1}
    assert full["seasonality_by_month"]["Aralık"] == 2
    assert full["seasonality_by_month"]["Kasım"] == 1
    assert full["kpss_score_stats"]["count"] == 4
    assert full["kpss_score_stats"]["min"] == 65.0
    assert full["kpss_score_stats"]["median"] == 75.0
    assert full["kpss_score_stats"]["max"] == 80.0
    assert "P48" in full["kpss_by_type_stats"]

    only_2025 = analyze_sbb_database(db_file, year=2025)
    assert only_2025["total_sbb_jobs"] == 1
    assert only_2025["passive_jobs"] == 1

    tg_msg = format_telegram_analysis_message(full)
    assert "KAMU İLAN ANALİZİ" in tg_msg
    assert "Aralık" in tg_msg
    assert "SAĞLIK BAKANLIĞI" in tg_msg


def test_institution_history_profile_and_cli_flags(tmp_path: Path, capsys) -> None:
    db_file = _seed_analytics_db(tmp_path)

    hist = get_institution_history("sağlık bakanlığı", db_path=db_file)
    assert hist["found"] is True
    assert hist["total_jobs"] == 2
    assert hist["active_count"] == 1
    assert hist["archive_count"] == 1
    assert hist["peak_months"][0] == ("Aralık", 2)
    assert hist["kpss_score_stats"]["min"] == 65.0
    assert hist["kpss_score_stats"]["max"] == 80.0

    rep = format_institution_history_report(hist, telegram=True)
    assert "SAĞLIK BAKANLIĞI" in rep
    assert "Aralık" in rep
    assert "Şu An Aktif İlanlar" in rep

    # CLI --kurum + --json
    rc_k = cli_main(["sbb-analiz", "--db", db_file, "--kurum", "sağlık", "--json"])
    assert rc_k == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["found"] is True
    assert payload["active_count"] == 1

    # CLI --yil + --json
    rc_y = cli_main(["sbb-analiz", "--db", db_file, "--yil", "2024", "--json"])
    assert rc_y == 0
    y_payload = json.loads(capsys.readouterr().out)
    assert y_payload["total_sbb_jobs"] == 1


@pytest.mark.asyncio
async def test_telegram_analiz_and_kurum_handlers_and_registration(tmp_path: Path) -> None:
    db_file = _seed_analytics_db(tmp_path)

    # /analiz
    msg = MagicMock()
    msg.reply_text = AsyncMock()
    upd = SimpleNamespace(effective_message=msg, callback_query=None)
    ctx = SimpleNamespace(args=[])
    await analiz_command(upd, ctx, db_path=db_file)
    sent_analiz = msg.reply_text.call_args.args[0]
    assert "KAMU İLAN ANALİZİ" in sent_analiz
    assert "SAĞLIK BAKANLIĞI" in sent_analiz

    # /kurum without args -> usage guide
    msg2 = MagicMock()
    msg2.reply_text = AsyncMock()
    await kurum_command(SimpleNamespace(effective_message=msg2, callback_query=None), SimpleNamespace(args=[]), db_path=db_file)
    assert "Kullanım:" in msg2.reply_text.call_args.args[0]

    # /kurum sağlık
    msg3 = MagicMock()
    msg3.reply_text = AsyncMock()
    await kurum_command(
        SimpleNamespace(effective_message=msg3, callback_query=None),
        SimpleNamespace(args=["sağlık"]),
        db_path=db_file,
    )
    sent_kurum = msg3.reply_text.call_args.args[0]
    assert "SAĞLIK BAKANLIĞI" in sent_kurum
    assert "Aralık" in sent_kurum

    # /kurum nonexistent
    msg4 = MagicMock()
    msg4.reply_text = AsyncMock()
    await kurum_command(
        SimpleNamespace(effective_message=msg4, callback_query=None),
        SimpleNamespace(args=["olmayan_kurum_xyz"]),
        db_path=db_file,
    )
    assert "bulunamadı" in msg4.reply_text.call_args.args[0]

    # Bot registration + /yardim documentation
    cmd_names = {c.command for c in BOT_COMMANDS}
    assert {"analiz", "kurum"}.issubset(cmd_names)
    assert "/analiz" in HELP_TEXT and "/kurum" in HELP_TEXT
    app = build_application(token="123456:TESTTOKEN", enable_auto_notify=False)
    registered_cmds = {
        cmd for h in app.handlers[0] for cmd in getattr(h, "commands", set())
    }
    assert "analiz" in registered_cmds
    assert "kurum" in registered_cmds


@pytest.mark.asyncio
async def test_kurum_abbreviation_aliases_turkish_case_insensitive(tmp_path: Path, capsys) -> None:
    db_file = _seed_analytics_db(tmp_path)
    repo = JobRepository(db_file)
    repo.upsert_job(
        Job(
            source_job_id="sbb:TCDD01",
            title="3 MÜFETTİŞ YARDIMCISI ALACAK",
            institution="T.C.DEVLET DEMİRYOLLARI İŞLETMESİ GENEL MÜDÜRLÜĞÜ",
            application_start="2026-12-08T00:00:00",
            application_end="2027-01-08T23:59:00",
            link="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=TCDD01",
            source_hash="htcdd",
            raw_data=json.dumps({"source": "sbb_kamuilan", "is_active": True}),
            ilan_turu="SBB Kamu İlanı",
        ),
        [
            JobPosition(
                source_position_id="sbb:TCDD01:p0",
                title="3 MÜFETTİŞ YARDIMCISI ALACAK",
                education_level="lisans",
                kpss_type="P48",
                kpss_min_score=70.0,
            )
        ],
    )
    repo.upsert_job(
        Job(
            source_job_id="sbb:GIB01",
            title="40 DEVLET GELİR UZMAN YARDIMCISI ALACAK",
            institution="GELİR İDARESİ BAŞKANLIĞI",
            application_start="2027-01-11T00:00:00",
            application_end="2027-01-20T23:59:00",
            link="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=GIB01",
            source_hash="hgib",
            raw_data=json.dumps({"source": "sbb_kamuilan", "is_active": True}),
            ilan_turu="SBB Kamu İlanı",
        ),
        [JobPosition(source_position_id="sbb:GIB01:p0", title="Devlet Gelir Uzman Yrd.")],
    )

    # TCDD uppercase & lowercase
    for q in ("TCDD", "tcdd", "GİB", "gib"):
        h = get_institution_history(q, db_path=db_file)
        assert h["found"] is True, f"Alias {q} should match"
        assert h["active_count"] == 1

    # CLI sbb-analiz --kurum TCDD
    rc = cli_main(["sbb-analiz", "--db", db_file, "--kurum", "TCDD"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "DEVLET DEMİRYOLLARI" in out

    # Telegram /kurum TCDD
    msg = MagicMock()
    msg.reply_text = AsyncMock()
    await kurum_command(
        SimpleNamespace(effective_message=msg, callback_query=None),
        SimpleNamespace(args=["TCDD"]),
        db_path=db_file,
    )
    assert "DEVLET DEMİRYOLLARI" in msg.reply_text.call_args.args[0]


