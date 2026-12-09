"""Integration and unit tests for SBB Kamu İlan (kamuilan.sbb.gov.tr) pipeline."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest

from kamudan.cli import main as cli_main
from kamudan.database import init_db
from kamudan.handlers.ilanlar_handler import extract_job_links_and_meta
from kamudan.matching import MatchingEngine
from kamudan.models import (
    Job,
    JobPosition,
    MatchingStatus,
    Profile,
    UserCity,
    UserKPSS,
    UserProgram,
    UserQualificationCode,
)
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.repositories.user_repository import UserRepository
from kamudan.scrapers.pdf_extractor import PdfExtractionResult, extract_pdf_text
from kamudan.scrapers.sbb_adapter import (
    SbbAdapter,
    find_duplicate_kariyer_kapisi_job,
    parse_sbb_archive_html,
    parse_sbb_date_range,
    parse_sbb_index_html,
)
from kamudan.services.sbb_analytics import analyze_sbb_database
from kamudan.scrapers.sbb_fetcher import (
    FatalSbbFetchError,
    SbbFetcher,
    check_sbb_cooldown,
    ingest_sbb_items,
    run_sbb_fetch,
    run_sbb_from_cache,
    update_sbb_cooldown,
)
from kamudan.services.notification_service import NotificationRepository, NotificationService
from kamudan.services.qualification_service import QualificationService

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures" / "gercek_sbb"


def _init_db_with_quals(db_path: Path) -> QualificationRepository:
    init_db(str(db_path))
    q_repo = QualificationRepository(str(db_path))
    if q_repo.count() == 0:
        QualificationService(repo=q_repo).import_all()
    return q_repo


# ---------------------------------------------------------------------------
# 1. PDF Extractor Tests (Real PDF + Scanned/Corrupt Honest Fallback)
# ---------------------------------------------------------------------------


def test_pdf_extractor_real_sbb_pdfs_extract_turkish_text() -> None:
    res_sivas = extract_pdf_text(FIXTURES_DIR / "ilan_04.pdf")
    assert res_sivas.is_scanned_or_empty is False
    assert res_sivas.page_count >= 1
    assert res_sivas.char_count > 1000
    assert "SİVAS" in res_sivas.text.upper()

    res_kgm = extract_pdf_text(FIXTURES_DIR / "ilan_06.pdf")
    assert res_kgm.is_scanned_or_empty is False
    assert res_kgm.char_count > 1000
    assert "KARAYOLLARI" in res_kgm.text.upper()


def test_pdf_extractor_handles_empty_or_non_pdf_honestly() -> None:
    empty_res = extract_pdf_text(b"")
    assert empty_res.is_scanned_or_empty is True
    assert empty_res.text == ""

    corrupt_res = extract_pdf_text(b"<html>404 Not Found</html>")
    assert corrupt_res.is_scanned_or_empty is True
    assert corrupt_res.error is not None

    # Minimal valid PDF with no text layer (simulates scanned image PDF)
    minimal_blank_pdf = (
        b"%PDF-1.4\n1 0 obj<< /Type /Catalog /Pages 2 0 R >>endobj\n"
        b"2 0 obj<< /Type /Pages /Kids [3 0 R] /Count 1 >>endobj\n"
        b"3 0 obj<< /Type /Page /Parent 2 0 R /MediaBox [0 0 100 100] >>endobj\n"
        b"xref\n0 4\n0000000000 65535 f \n0000000009 00000 n \n0000000058 00000 n \n0000000115 00000 n \n"
        b"trailer<< /Size 4 /Root 1 0 R >>\nstartxref\n182\n%%EOF"
    )
    blank_res = extract_pdf_text(minimal_blank_pdf)
    assert blank_res.is_scanned_or_empty is True


# ---------------------------------------------------------------------------
# 2. Index HTML Parsing & Academic Filtering + Cross-Year Date Parsing
# ---------------------------------------------------------------------------


def test_parse_sbb_index_html_filters_academic_listings() -> None:
    html_text = (FIXTURES_DIR / "index_sample.html").read_text(encoding="utf-8")
    in_scope, stats = parse_sbb_index_html(html_text, include_academic=False)
    assert stats["total_unique"] >= 6
    assert stats["academic_skipped"] >= 1
    assert all(not it["is_academic"] for it in in_scope)

    all_inc, stats_all = parse_sbb_index_html(html_text, include_academic=True)
    assert len(all_inc) == len(in_scope) + stats["academic_skipped"]
    assert stats_all["academic_skipped"] == 0


def test_parse_sbb_date_range_handles_cross_year_rollover() -> None:
    ref = datetime.date(2026, 12, 9)
    s1, e1, u1 = parse_sbb_date_range("8 Aralık - 8 Ocak", ref_date=ref)
    assert u1 is False
    assert s1 == "2026-12-08T00:00:00"
    assert e1 == "2027-01-08T23:59:00"

    s2, e2, u2 = parse_sbb_date_range("7 Aralık - 18 Aralık", pdf_text="01.01.2027 itibarıyla 35 yaş", ref_date=ref)
    assert u2 is False
    assert s2 == "2026-12-07T00:00:00"
    assert e2 == "2026-12-18T23:59:00"


# ---------------------------------------------------------------------------
# 3. Adapter + Scanned Fallback + Idempotency + Link Extraction
# ---------------------------------------------------------------------------


def test_sbb_adapter_scanned_pdf_honest_fallback(tmp_path: Path) -> None:
    q_repo = _init_db_with_quals(tmp_path / "scanned.sqlite3")
    adapter = SbbAdapter(qualification_repo=q_repo)
    listing = {
        "kod": "TESTSCANNED01",
        "institution": "ÖRNEK BELEDİYESİ",
        "title": "5 MEMUR ALACAK",
        "date_range": "10 Aralık - 25 Aralık",
    }
    scanned = PdfExtractionResult(text="", page_count=2, char_count=0, is_scanned_or_empty=True)
    job, positions = adapter.adapt_listing(listing, scanned, ref_date=datetime.date(2026, 12, 9))

    assert job.source == "sbb_kamuilan"
    assert job.external_id == "sbb:TESTSCANNED01"
    assert job.source_url == "https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=TESTSCANNED01"
    assert job.is_active is True
    assert len(positions) == 1
    assert positions[0].is_external_reference is True
    assert positions[0].is_education_unresolved is True
    assert positions[0].qualification_codes == []

    # Link extraction returns direct SBB URL instead of Kariyer Kapısı template
    ilan_url, _, _, _ = extract_job_links_and_meta(job)
    assert ilan_url == "https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=TESTSCANNED01"


def test_sbb_from_cache_ingestion_and_idempotency(tmp_path: Path) -> None:
    db_file = tmp_path / "sbb_idem.sqlite3"
    rc1, stats1 = run_sbb_from_cache(
        FIXTURES_DIR,
        write=True,
        db_path=str(db_file),
        ref_date=datetime.date(2026, 12, 9),
    )
    assert rc1 == 0
    assert stats1["processed"] == 5
    assert stats1["created"] == 5

    # Second run must be 100% idempotent (0 created, 0 updated, 5 unchanged)
    rc2, stats2 = run_sbb_from_cache(
        FIXTURES_DIR,
        write=True,
        db_path=str(db_file),
        ref_date=datetime.date(2026, 12, 9),
    )
    assert rc2 == 0
    assert stats2["created"] == 0
    assert stats2["updated"] == 0
    assert stats2["unchanged"] == 5

    jobs = JobRepository(str(db_file)).list_all_jobs()
    assert len(jobs) == 5
    assert all(j.source == "sbb_kamuilan" for j in jobs)
    assert all(j.source_job_id.startswith("sbb:") for j in jobs)


# ---------------------------------------------------------------------------
# 4. Kariyer Kapısı Cross-Source Duplicate Protection
# ---------------------------------------------------------------------------


def test_sbb_cross_source_duplicate_never_overwrites_kariyer_kapisi(tmp_path: Path) -> None:
    db_file = tmp_path / "kk_dedup.sqlite3"
    _init_db_with_quals(db_file)
    j_repo = JobRepository(str(db_file))

    # Pre-seed an existing Kariyer Kapısı job
    kk_job = Job(
        source_job_id="kk-guid-12345",
        title="TARIM VE ORMAN UZMAN YARDIMCISI ALIM İLANI",
        institution="TARIM VE ORMAN BAKANLIĞI",
        source_hash="kk-original-hash",
        raw_data=json.dumps({"source": "kariyer_kapisi"}),
        application_end="2026-12-31T23:59:00",
        link="https://kariyerkapisi.gov.tr/IlanDetay?i=kk-guid-12345",
        ilan_no="ILN00099999",
    )
    kk_pos = JobPosition(
        source_position_id="kk-guid-12345:p1",
        title="TARIM VE ORMAN UZMAN YARDIMCISI",
        city="ANKARA",
        education_level="lisans",
        qualification_codes=["4421"],
        kpss_year=2026,
        kpss_type="P14",
        kpss_min_score=70.0,
    )
    j_repo.upsert_job(kk_job, [kk_pos])

    # Now ingest an SBB listing for the exact same institution, title, and deadline
    sbb_listing = {
        "kod": "DUPTARIM01",
        "institution": "T.C. TARIM VE ORMAN BAKANLIĞI",
        "title": "24 TARIM VE ORMAN UZMAN YARDIMCISI ALACAK",
        "date_range": "14 Aralık - 31 Aralık",
    }
    pdf_res = PdfExtractionResult(
        text="TARIM VE ORMAN BAKANLIĞI 24 Tarım ve Orman Uzman Yardımcısı alımı. 2026 KPSS P14 en az 70 puan. " * 3,
        page_count=2,
        char_count=300,
        is_scanned_or_empty=False,
    )
    stats = ingest_sbb_items(
        [(sbb_listing, pdf_res)],
        write=True,
        db_path=str(db_file),
        ref_date=datetime.date(2026, 12, 9),
    )
    assert stats["skipped_duplicate_kk"] == 1
    assert stats["created"] == 0

    # Verify original Kariyer Kapısı record is completely intact and no SBB duplicate was inserted
    all_jobs = j_repo.list_all_jobs()
    assert len(all_jobs) == 1
    assert all_jobs[0].source_job_id == "kk-guid-12345"
    assert all_jobs[0].source == "kariyer_kapisi"
    assert all_jobs[0].ilan_no == "ILN00099999"


# ---------------------------------------------------------------------------
# 5. MatchingEngine Positive & Negative Verification on Real SBB Fixtures
# ---------------------------------------------------------------------------


def test_matching_engine_positive_and_negative_on_real_sbb_fixtures(tmp_path: Path) -> None:
    db_file = tmp_path / "sbb_match.sqlite3"
    run_sbb_from_cache(FIXTURES_DIR, write=True, db_path=str(db_file), ref_date=datetime.date(2026, 12, 9))
    jobs = JobRepository(str(db_file)).list_all_jobs()
    engine = MatchingEngine()

    # Positive: Lisans İktisat (4421) with 2026 P48=82 matches Karayolları & TCDD Müfettiş Yrd.
    iktisat_prof = Profile(
        user_id=501,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=501, program_name="İktisat")],
        qualification_codes=[
            UserQualificationCode(user_id=501, code="4421", source_type="program"),
            UserQualificationCode(user_id=501, code="4001", source_type="general_2001_3001_4001"),
        ],
        kpss_records=[
            UserKPSS(user_id=501, kpss_year=2026, kpss_type="P48", kpss_score=82.0),
            UserKPSS(user_id=501, kpss_year=2026, kpss_type="P3", kpss_score=82.0),
        ],
        cities=[UserCity(user_id=501, city_name="TÜMÜ", is_all=True)],
    )
    matched_insts = {
        j.institution for j in jobs for p in j.positions if engine.match(iktisat_prof, p).status == MatchingStatus.ESLESIYOR
    }
    assert any("KARAYOLLARI" in i.upper() for i in matched_insts)
    assert any("DEMİRYOLLARI" in i.upper() for i in matched_insts)

    # Negative: Lise (P94=78) must NEVER match Lisans Müfettiş Yardımcısı ads
    lise_prof = Profile(
        user_id=502,
        education_level="ortaogretim",
        high_school_type="duz",
        allow_general=True,
        qualification_codes=[UserQualificationCode(user_id=502, code="2001", source_type="general_2001_3001_4001")],
        kpss_records=[UserKPSS(user_id=502, kpss_year=2026, kpss_type="P94", kpss_score=78.0)],
        cities=[UserCity(user_id=502, city_name="TÜMÜ", is_all=True)],
    )
    for j in jobs:
        if "MÜFETTİŞ" in j.title.upper():
            for p in j.positions:
                assert engine.match(lise_prof, p).status == MatchingStatus.UYUMSUZ


# ---------------------------------------------------------------------------
# 6. CLI Safety Guards, Cooldown, and HTTP 403/429 Immediate Abort
# ---------------------------------------------------------------------------


def test_cli_fetch_sbb_guards_cooldown_and_http_abort(tmp_path: Path, capsys) -> None:
    # 1. Dry-run without --confirm-live succeeds without network
    rc_dry = cli_main(["fetch-sbb"])
    assert rc_dry == 0
    assert "DRY-RUN" in capsys.readouterr().out

    # 2. Production DB protection firewall blocks kamudan.sqlite3 without --allow-production
    fake_prod = tmp_path / "kamudan.sqlite3"
    fake_prod.write_bytes(b"")
    rc_prod = cli_main(["fetch-sbb", "--from-cache", str(FIXTURES_DIR), "--write", "--db", str(fake_prod)])
    assert rc_prod == 1

    # 3. 30-min cooldown enforcement
    update_sbb_cooldown(tmp_path)
    can_run, msg = check_sbb_cooldown(tmp_path, force=False)
    assert can_run is False and msg is not None
    can_force, _ = check_sbb_cooldown(tmp_path, force=True)
    assert can_force is True

    # 4. Immediate abort on HTTP 403 / 429 without looping
    for code in (403, 429):
        transport = httpx.MockTransport(lambda req, c=code: httpx.Response(c, text="Blocked"))
        with httpx.Client(transport=transport) as mock_client:
            fetcher = SbbFetcher(client=mock_client, delay_seconds=0.0)
            with pytest.raises(FatalSbbFetchError):
                fetcher.fetch_index_html()


# ---------------------------------------------------------------------------
# 7. Notification Service: Active SBB Sent, Inactive/Expired SBB NEVER Sent
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_notification_service_sends_active_sbb_never_sends_inactive_sbb(tmp_path: Path) -> None:
    db_file = str(tmp_path / "sbb_notif.sqlite3")
    q_repo = _init_db_with_quals(Path(db_file))
    u_repo = UserRepository(db_file)
    u_repo.get_or_create_user(601, "sbb_user", "Sbb", "Tester")
    prof = Profile(
        user_id=601,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=601, program_name="İktisat")],
        qualification_codes=[UserQualificationCode(user_id=601, code="4421", source_type="program")],
        kpss_records=[UserKPSS(user_id=601, kpss_year=2026, kpss_type="P48", kpss_score=85.0)],
        cities=[UserCity(user_id=601, city_name="TÜMÜ", is_all=True)],
    )
    u_repo.save_profile(prof)

    j_repo = JobRepository(db_file)
    future_end = (datetime.datetime.now() + datetime.timedelta(days=12)).strftime("%Y-%m-%dT23:59:00")
    past_end = (datetime.datetime.now() - datetime.timedelta(days=30)).strftime("%Y-%m-%dT23:59:00")

    active_sbb = Job(
        source_job_id="sbb:ACTIVE01",
        title="2 MÜFETTİŞ YARDIMCISI ALACAK",
        institution="KARAYOLLARI GENEL MÜDÜRLÜĞÜ",
        source_hash="ha1",
        raw_data=json.dumps({"source": "sbb_kamuilan", "is_active": True}),
        application_end=future_end,
        link="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=ACTIVE01",
    )
    expired_sbb = Job(
        source_job_id="sbb:ARCHIVE01",
        title="5 MÜFETTİŞ YARDIMCISI ALACAK (ARŞİV)",
        institution="ESKİ KURUM",
        source_hash="ha2",
        raw_data=json.dumps({"source": "sbb_kamuilan", "is_active": False, "is_archive": True}),
        application_end=past_end,
        link="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=ARCHIVE01",
    )
    for jb, pid in ((active_sbb, "sbb:ACTIVE01:p0"), (expired_sbb, "sbb:ARCHIVE01:p0")):
        j_repo.upsert_job(
            jb,
            [
                JobPosition(
                    source_position_id=pid,
                    title=jb.title,
                    city="ANKARA",
                    education_level="lisans",
                    qualification_codes=["4421"],
                    kpss_required=True,
                    kpss_year=2026,
                    kpss_type="P48",
                    kpss_min_score=70.0,
                )
            ],
        )

    NotificationRepository(db_file).set_settings(601, enabled=True)
    svc = NotificationService(db_file)
    bot = MagicMock()
    bot.send_message = AsyncMock()

    summary = await svc.dispatch_all_pending(bot)
    assert summary["messages_sent"] == 1
    sent_text = bot.send_message.call_args.kwargs["text"]
    assert "Karayolları" in sent_text or "KARAYOLLARI" in sent_text
    assert "belirtilmemiş" not in sent_text
    assert "kamuilan.sbb.gov.tr" not in sent_text
    assert "ilanDetay.aspx" not in sent_text
    sent_markup = bot.send_message.call_args.kwargs.get("reply_markup")
    assert sent_markup is not None
    pdf_btns = [b for row in sent_markup.inline_keyboard for b in row if (b.callback_data or "").startswith("ilan_pdf:601:")]
    assert len(pdf_btns) == 1
    assert "ARCHIVE01" not in sent_text
    assert "ESKİ KURUM" not in sent_text


# ---------------------------------------------------------------------------
# 8. Milestone 4: Archive HTML Parsing, Passive Lock & Historical Analytics
# ---------------------------------------------------------------------------


def test_parse_sbb_archive_html_from_real_fixture() -> None:
    arch_html = (FIXTURES_DIR / "archive_sample.html").read_text(encoding="utf-8")
    items, stats = parse_sbb_archive_html(arch_html, year_hint=2025, include_academic=False)

    assert stats["total_unique"] == 16
    assert stats["in_scope"] == 15
    assert stats["cancellation_skipped"] == 1
    assert len(items) == 15
    assert all(it["is_archive"] is True for it in items)
    assert all(it["archive_year"] == 2025 for it in items)
    assert any("2025" in it["date_range"] for it in items)
    assert any("ÜNİVERSİTE" in it["institution"].upper() for it in items)


@pytest.mark.asyncio
async def test_sbb_archive_ingestion_forces_passive_and_blocks_notifications(tmp_path: Path) -> None:
    arch_html = (FIXTURES_DIR / "archive_sample.html").read_text(encoding="utf-8")
    items, _ = parse_sbb_archive_html(arch_html, year_hint=2025, include_academic=False)

    cache_dir = tmp_path / "arch_cache"
    cache_dir.mkdir()
    (cache_dir / "manifest.json").write_text(
        json.dumps({"is_archive": True, "archive_year": 2025, "all_listings": items}, ensure_ascii=False),
        encoding="utf-8",
    )

    db_file = str(tmp_path / "sbb_archive_only.sqlite3")
    _init_db_with_quals(Path(db_file))
    rc, stats = run_sbb_from_cache(
        cache_folder=cache_dir,
        write=True,
        db_path=db_file,
        is_archive=True,
        metadata_only=True,
    )
    assert rc == 0
    assert stats["created"] == 15

    j_repo = JobRepository(db_file)
    saved_jobs = j_repo.list_all_jobs(include_quarantined=False)
    assert len(saved_jobs) == 15
    assert all(j.is_active is False for j in saved_jobs)
    assert all(j.ilan_turu == "SBB Arşiv İlanı" for j in saved_jobs)

    # Even with notifications ON + include_uncertain ON, archived jobs MUST emit 0 alerts
    u_repo = UserRepository(db_file)
    u_repo.get_or_create_user(701, "arch_user", "Arch", "Tester")
    u_repo.save_profile(
        Profile(
            user_id=701,
            education_level="lisans",
            allow_general=True,
            qualification_codes=[UserQualificationCode(user_id=701, code="4001", source_type="general_2001_3001_4001")],
            kpss_records=[UserKPSS(user_id=701, kpss_year=2026, kpss_type="P3", kpss_score=90.0)],
            cities=[UserCity(user_id=701, city_name="TÜMÜ", is_all=True)],
        )
    )
    NotificationRepository(db_file).set_settings(701, enabled=True, include_uncertain=True)

    bot = MagicMock()
    bot.send_message = AsyncMock()
    summary = await NotificationService(db_file).dispatch_all_pending(bot)
    assert summary["messages_sent"] == 0
    bot.send_message.assert_not_called()


def test_cli_sbb_analiz_and_archive_dry_run(tmp_path: Path, capsys) -> None:
    rc_dry = cli_main(["fetch-sbb", "--arsiv", "--yil", "2025", "--sayfa-limiti", "2"])
    assert rc_dry == 0
    out_dry = capsys.readouterr().out
    assert "DRY-RUN" in out_dry
    assert "ARŞİV" in out_dry

    db_file = str(tmp_path / "sbb_analiz.sqlite3")
    _init_db_with_quals(Path(db_file))

    # Active fixtures (2 jobs)
    rc_act, _ = run_sbb_from_cache(
        cache_folder=FIXTURES_DIR,
        write=True,
        db_path=db_file,
        ref_date=datetime.date(2026, 12, 9),
    )
    assert rc_act == 0

    # Archive fixtures (15 jobs)
    arch_html = (FIXTURES_DIR / "archive_sample.html").read_text(encoding="utf-8")
    arch_items, _ = parse_sbb_archive_html(arch_html, year_hint=2025, include_academic=False)
    arch_cache = tmp_path / "arch_cache_2"
    arch_cache.mkdir()
    (arch_cache / "manifest.json").write_text(
        json.dumps({"is_archive": True, "archive_year": 2025, "all_listings": arch_items}, ensure_ascii=False),
        encoding="utf-8",
    )
    rc_arch, _ = run_sbb_from_cache(
        cache_folder=arch_cache,
        write=True,
        db_path=db_file,
        is_archive=True,
        metadata_only=True,
    )
    assert rc_arch == 0

    summary = analyze_sbb_database(db_file)
    assert summary["total_sbb_jobs"] == 20
    assert summary["active_jobs"] == 5
    assert summary["passive_jobs"] == 15
    assert summary["metadata_only_jobs"] == 15
    assert summary["scanned_jobs"] == 0
    assert summary["by_month"]["2025-12"] == 15
    assert summary["kpss_score_stats"]["count"] >= 2

    rc_an = cli_main(["sbb-analiz", "--db", db_file])
    assert rc_an == 0
    out_an = capsys.readouterr().out
    assert "SBB KAMU İLAN ANALİZ RAPORU" in out_an
    assert "Toplam SBB İlan: 20 (Aktif: 5, Pasif/Arşiv: 15)" in out_an
    assert "2025-12: 15" in out_an


# ---------------------------------------------------------------------------
# 9. Milestone 6–8: Multi-Page Table Splitting (Clusters A, B, C) & Edge Cases
# ---------------------------------------------------------------------------


def test_cluster_a_b_c_multi_position_pdf_splitting(tmp_path: Path) -> None:
    q_repo = _init_db_with_quals(tmp_path / "clusters.sqlite3")
    adapter = SbbAdapter(qualification_repo=q_repo)
    ref = datetime.date(2026, 12, 9)

    # Cluster A: Alanya Alaaddin Keykubat Ünv. (multi-page p1-2 table -> 9 exact 4/B positions)
    res_a = extract_pdf_text(FIXTURES_DIR / "cluster_a_alanya.pdf")
    assert any(t.page_end > t.page_start for t in res_a.tables)
    job_a, pos_a = adapter.adapt_listing(
        {
            "kod": "CLUSTERA01",
            "href": "ilanDetay.aspx?kod=abc%2bdef%2f123",
            "institution": "ALANYA ALAADDİN KEYKUBAT ÜNİVERSİTESİ",
            "title": "23 SÖZLEŞMELİ PERSONEL ALACAK",
            "date_range": "8 Aralık - 22 Aralık",
        },
        res_a,
        ref_date=ref,
    )
    assert job_a.source_url == "https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=abc%2bdef%2f123"
    assert len(pos_a) == 9
    assert all(not p.is_education_unresolved for p in pos_a)
    assert any(p.education_level == "ortaogretim" and "2001" in p.qualification_codes for p in pos_a)
    assert any(p.education_level == "lisans" and p.kpss_type == "P3" for p in pos_a)

    # Cluster B: Tarım ve Orman Bakanlığı (7 Uzman Yrd. branches, incl. Bilgisayar Mühendisliği 4531)
    res_b = extract_pdf_text(FIXTURES_DIR / "cluster_b_tarim.pdf")
    _, pos_b = adapter.adapt_listing(
        {
            "kod": "CLUSTERB01",
            "institution": "TARIM VE ORMAN BAKANLIĞI",
            "title": "24 TARIM VE ORMAN UZMAN YARDIMCISI ALACAK",
            "date_range": "15 Aralık - 31 Aralık",
        },
        res_b,
        ref_date=ref,
    )
    assert len(pos_b) == 7
    assert all(not p.is_education_unresolved for p in pos_b)
    assert any("4531" in p.qualification_codes and p.kpss_min_score == 70.0 for p in pos_b)

    # Cluster C: Bursa Büyükşehir Belediyesi (9-col standard municipality -> 5 exact Zabıta positions)
    res_c = extract_pdf_text(FIXTURES_DIR / "cluster_c_bursa.pdf")
    _, pos_c = adapter.adapt_listing(
        {
            "kod": "CLUSTERC01",
            "institution": "BURSA BÜYÜKŞEHİR BELEDİYE BAŞKANLIĞI",
            "title": "90 MEMUR ALACAK",
            "date_range": "14 Aralık - 18 Aralık",
        },
        res_c,
        ref_date=ref,
    )
    assert len(pos_c) == 5
    assert all(not p.is_education_unresolved for p in pos_c)
    assert any(p.education_level == "onlisans" and "3001" in p.qualification_codes and p.kpss_type == "P93" for p in pos_c)
    assert any(p.education_level == "lisans" and "4421" in p.qualification_codes and p.kpss_min_score == 70.0 for p in pos_c)
    # Multi-position card titles must show specific position + gender instead of generic parent title
    assert all("90 MEMUR ALACAK" not in (p.advertisement_title or "") for p in pos_c)
    assert any("Zabıta Memuru (Erkek)" in (p.advertisement_title or "") for p in pos_c)
    assert any("Zabıta Memuru (Kadın)" in (p.advertisement_title or "") for p in pos_c)


def test_january_rollover_manset_dedup_and_generic_kk_dedup() -> None:
    # 1. Both months in January while ref_date is December -> next year (2027)
    s1, e1, u1 = parse_sbb_date_range("11 Ocak - 20 Ocak", ref_date=datetime.date(2026, 12, 9))
    assert u1 is False
    assert s1 == "2027-01-11T00:00:00"
    assert e1 == "2027-01-20T23:59:00"

    # 2. #manset duplicate of #nav2 with different encrypted kod is deduplicated cleanly
    html_dup = """
    <div id="manset"><a href="ilanDetay.aspx?kod=AAA%2b111"><span class="black">ÖRNEK KURUM</span><span class="patrol">5 MEMUR ALACAK</span><span class="h5date">10 Aralık - 20 Aralık</span></a></div>
    <div id="nav2"><a href="ilanDetay.aspx?kod=BBB%2b222"><span class="black">ÖRNEK KURUM</span><span class="patrol">5 MEMUR ALACAK</span><span class="h5date">10 Aralık - 20 Aralık</span></a></div>
    """
    items, stats = parse_sbb_index_html(html_dup)
    assert len(items) == 1
    assert stats["manset_duplicates_skipped"] == 1
    assert "%2b" in items[0]["url"]

    # 3. Generic SBB card ("8 MEMUR ALACAK") matches single same-date KK job ("HSK - VHKİ")
    kk_hsk = Job(
        source_job_id="kk:hsk01",
        title="HAKİMLER VE SAVCILAR KURULU BAŞKANLIĞI - Veri Hazırlama ve Kontrol İşletmeni",
        institution="HAKİMLER VE SAVCILAR KURULU BAŞKANLIĞI",
        application_end="2026-12-18T17:00:00",
        source_hash="h1",
        raw_data="{}",
    )
    sbb_hsk = Job(
        source_job_id="sbb:hsk99",
        title="8 MEMUR ALACAK",
        institution="HAKİMLER VE SAVCILAR KURULU",
        application_end="2026-12-18T23:59:00",
        source_hash="h2",
        raw_data="{}",
    )
    assert find_duplicate_kariyer_kapisi_job(sbb_hsk, [kk_hsk]) is kk_hsk


def test_prose_section_multi_role_pdf_splitting_and_nationwide_city(tmp_path: Path) -> None:
    q_repo = _init_db_with_quals(tmp_path / "prose_split.sqlite3")
    adapter = SbbAdapter(qualification_repo=q_repo)
    prose_text = (
        "T.C. İÇİŞLERİ BAKANLIĞI 2026 YILI MERKEZ VE TAŞRA TEŞKİLATINDA ÇALIŞTIRILMAK ÜZERE\n"
        "A) GENEL ŞARTLAR\n"
        "2) ÖSYM tarafından 2026 yılında yapılan Kamu Personel Seçme Sınavı (B) grubundan; "
        "lisans mezunları için KPSSP3, ön lisans mezunları için KPSSP93 ve lise mezunları için KPSSP94 "
        "puan türünden en az 60 ve üzerinde KPSS puanı almış olmak.\n"
        "C) ÖZEL ŞARTLAR\n"
        "1-AVUKAT:\n"
        "Hukuk fakültesi mezunu olmak ve avukatlık ruhsatnamesine sahip olmak.\n"
        "2-MÜHENDİS:\n"
        "Mühendis (Bilgisayar):\n"
        "Bilgisayar Mühendisliği lisans programından mezun olmak.\n"
        "Mühendis (İnşaat):\n"
        "İnşaat Mühendisliği lisans programından mezun olmak.\n"
        "3-BÜRO PERSONELİ:\n"
        "Aşağıda yer alan Büro Personeli pozisyonları için ortak 4/B şartları geçerlidir.\n"
        "Lisans Mezunları İçin:\n"
        "Hukuk, İktisat, İşletme lisans programlarından mezun olmak.\n"
        "Ön Lisans (Diğer) Mezunları İçin:\n"
        "Büro Yönetimi ve Yönetici Asistanlığı, Bilgisayar Programcılığı, Muhasebe ve Vergi Uygulamaları "
        "bölümlerinden birisini bitirmiş olmak.\n"
        "Ön Lisans (Nüfus ve Vatandaşlık Bölümü) Mezunları İçin:\n"
        "İki yıllık yüksekokulların Nüfus ve Vatandaşlık Bölümünden mezun olmak.\n"
        "Ç) BAŞVURU VE BAŞVURU ŞEKLİ\n"
        "Başvurular e-Devlet üzerinden alınacaktır.\n" + (" " * 1200)
    )
    pdf_res = PdfExtractionResult(text=prose_text, page_count=10, char_count=len(prose_text), is_scanned_or_empty=False)
    job, positions = adapter.adapt_listing(
        {
            "kod": "PROSE1170",
            "institution": "İÇİŞLERİ BAKANLIĞI",
            "title": "1170 SÖZLEŞMELİ PERSONEL ALACAK",
            "date_range": "2 Aralık - 11 Aralık",
        },
        pdf_res,
        ref_date=datetime.date(2026, 12, 9),
    )

    assert len(positions) == 6
    by_title = {p.advertisement_title: p for p in positions}
    assert "Büro Personeli - Ön Lisans (Diğer)" in by_title
    buro_onlisans = by_title["Büro Personeli - Ön Lisans (Diğer)"]
    assert buro_onlisans.education_level == "onlisans"
    assert buro_onlisans.kpss_type == "P93"
    assert buro_onlisans.kpss_min_score == 60.0
    assert "3249" in buro_onlisans.qualification_codes
    assert "3001" not in buro_onlisans.qualification_codes
    assert buro_onlisans.city == "Türkiye Geneli (Merkez ve Taşra)"

    buro_nufus = by_title["Büro Personeli - Ön Lisans (Nüfus ve Vatandaşlık Bölümü)"]
    assert "3001" not in buro_nufus.qualification_codes

    # User with Bilgisayar Programcılığı (3249) in İzmir MUST match Büro Personeli (Diğer), NOT Nüfus
    eng = MatchingEngine()
    prof = Profile(
        user_id=801,
        education_level="onlisans",
        allow_general=True,
        programs=[UserProgram(user_id=801, program_name="Bilgisayar Programcılığı")],
        qualification_codes=[
            UserQualificationCode(user_id=801, code="3001", source_type="general_2001_3001_4001"),
            UserQualificationCode(user_id=801, code="3249", source_type="program"),
        ],
        kpss_records=[UserKPSS(user_id=801, kpss_year=2026, kpss_type="P93", kpss_score=82.54)],
        cities=[UserCity(user_id=801, city_name="İZMİR", is_all=False)],
    )
    assert eng.match(prof, buro_onlisans).status == MatchingStatus.ESLESIYOR
    assert eng.match(prof, buro_nufus).status == MatchingStatus.UYUMSUZ


def test_reversed_general_degree_wording_in_parser_and_sbb_table(tmp_path: Path) -> None:
    """'Lisans düzeyinde eğitim veren kurumların herhangi birinden mezun olmak' -> 4001 (and 3001/2001)."""
    from kamudan.scrapers.pdf_extractor import ExtractedPdfTable
    from kamudan.scrapers.text_parser import PositionTextParser

    q_repo = _init_db_with_quals(tmp_path / "gen_deg.sqlite3")
    tp = PositionTextParser(qualification_repo=q_repo)
    p_lisans = tp.parse(
        {
            "unvan": "İtfaiye Eri",
            "ilanBaslik": "İtfaiye Eri",
            "ilanMetni": "Lisans düzeyinde eğitim veren kurumların herhangi birinden mezun olmak. 2026 KPSS P3 en az 70 puan.",
            "ilAdi": "AĞRI",
            "kontenjan": 2,
        },
        0,
        "test_gen_l",
    )
    assert p_lisans.education_level == "lisans"
    assert p_lisans.qualification_codes == ["4001"]

    p_onlisans = tp.parse(
        {
            "unvan": "Zabıta Memuru",
            "ilanBaslik": "Zabıta Memuru",
            "ilanMetni": "Ön lisans düzeyinde eğitim veren kurumların herhangi birinden mezun olmak. 2026 KPSS P93 en az 65 puan.",
            "ilAdi": "ANKARA",
            "kontenjan": 1,
        },
        0,
        "test_gen_o",
    )
    assert p_onlisans.education_level == "onlisans"
    assert p_onlisans.qualification_codes == ["3001"]

    adapter = SbbAdapter(qualification_repo=q_repo)
    tbl = ExtractedPdfTable(
        page_start=1,
        page_end=1,
        raw_column_count=6,
        headers=["UNVANI", "NİTELİĞİ", "KPSS TÜRÜ", "TABAN PUAN", "ADET", "CİNSİYET"],
        rows=[
            [
                "İtfaiye Eri",
                "Lisans düzeyinde eğitim veren kurumların herhangi birinden mezun olmak. En az C sınıfı sürücü belgesi.",
                "KPSS P3",
                "70",
                "2",
                "Erkek",
            ]
        ],
    )
    pdf_res = PdfExtractionResult(
        text="ELEŞKİRT BELEDİYE BAŞKANLIĞI 2026 KPSS P3 en az 70 puan ile itfaiye eri alımı",
        page_count=2,
        char_count=120,
        is_scanned_or_empty=False,
        tables=[tbl],
    )
    _, positions = adapter.adapt_listing(
        {"kod": "ELESKIRT", "institution": "ELEŞKİRT BELEDİYE BAŞKANLIĞI", "title": "2 İTFAİYE ERİ ALACAK", "date_range": "1 Aralık - 20 Aralık"},
        pdf_res,
        ref_date=datetime.date(2026, 12, 9),
    )
    assert len(positions) == 1
    assert positions[0].qualification_codes == ["4001"]
    assert positions[0].is_education_unresolved is False


def test_unnumbered_pozisyonu_icin_prose_splitter_and_zero_3461_leak(tmp_path: Path) -> None:
    """Style B Ministry prose ads ('<Ünvan> Pozisyonu İçin:' + Merkez/Taşra scope) split cleanly without 3461 'Personel' false match."""
    q_repo = _init_db_with_quals(tmp_path / "dkmp_style.sqlite3")
    adapter = SbbAdapter(qualification_repo=q_repo)
    prose_text = (
        "T.C. ÖRNEK BAKANLIĞI SÖZLEŞMELİ PERSONEL ALIM İLANI\n"
        "A. GENEL ŞARTLAR:\n"
        "657 sayılı Kanunun 48 inci maddesindeki şartları taşımak.\n"
        "B. ÖZEL ŞARTLAR:\n"
        "GENEL MÜDÜRLÜK MERKEZ (ANKARA) TEŞKİLATINDA İSTİHDAM EDİLECEK POZİSYONLAR:\n"
        "Destek Personeli (Temizlik) Pozisyonu İçin:\n"
        "a) Ortaöğretim (Lise ve dengi) mezunu olmak.\n"
        "b) 2026 yılı Kamu Personel Seçme Sınavında (KPSS (B) Ortaöğretim), KPSSP94 puan türünden asgari 50 ve üzerinde puan almış olmak.\n"
        "Tekniker (Bilgisayar) Pozisyonu İçin:\n"
        "a) Bilgisayar Programcılığı ön lisans programından mezun olmak.\n"
        "b) 2026 yılı Kamu Personel Seçme Sınavında (KPSS (B) Önlisans), KPSSP93 puan türünden asgari 70 ve üzerinde puan almış olmak.\n"
        "GENEL MÜDÜRLÜK TAŞRA TEŞKİLATINDA İSTİHDAM EDİLECEK POZİSYONLAR:\n"
        "Destek Personeli (Temizlik) Pozisyonu İçin:\n"
        "a) Ortaöğretim (Lise ve dengi) mezunu olmak.\n"
        "b) 2026 yılı Kamu Personel Seçme Sınavında (KPSS (B) Ortaöğretim), KPSSP94 puan türünden asgari 50 ve üzerinde puan almış olmak.\n"
        "Avukat Pozisyonu İçin:\n"
        "a) Hukuk lisans programından mezun olmak.\n"
        "b) 2026 yılı Kamu Personel Seçme Sınavında (KPSS (B) Lisans), KPSSP3 puan türünden asgari 70 ve üzerinde puan almış olmak.\n"
        "3. BAŞVURU YERİ, TARİHİ VE ŞEKLİ\n"
        "Başvurular e-Devlet üzerinden alınacaktır.\n" + (" " * 1000)
    )
    pdf_res = PdfExtractionResult(text=prose_text, page_count=4, char_count=len(prose_text), is_scanned_or_empty=False)
    _, positions = adapter.adapt_listing(
        {"kod": "MINSTYLEB", "institution": "ÖRNEK GENEL MÜDÜRLÜĞÜ", "title": "406 SÖZLEŞMELİ PERSONEL ALACAK", "date_range": "2 Aralık - 20 Aralık"},
        pdf_res,
        ref_date=datetime.date(2026, 12, 9),
    )
    assert len(positions) == 4
    by_t = {p.title: p for p in positions}
    assert "Destek Personeli (Temizlik) (Merkez)" in by_t
    assert "Destek Personeli (Temizlik) (Taşra)" in by_t
    assert by_t["Destek Personeli (Temizlik) (Merkez)"].city == "ANKARA"
    assert by_t["Destek Personeli (Temizlik) (Taşra)"].city == "Türkiye Geneli (Merkez ve Taşra)"
    tek = by_t["Tekniker (Bilgisayar)"]
    assert tek.city == "ANKARA"
    assert "3249" in tek.qualification_codes
    assert "3461" not in tek.qualification_codes  # Must NEVER leak from "Kamu Personel Seçme Sınavında"
    assert by_t["Avukat"].qualification_codes == ["4419"]


def test_single_level_a_group_multi_kpss_preserves_codes(tmp_path: Path) -> None:
    """Single-level A-group ads (e.g. GİB 40 DGUY with P17/P18/P22/P23/P47/P48) keep exact codes + honest İİBF UNRESOLVED."""
    q_repo = _init_db_with_quals(tmp_path / "agroup.sqlite3")
    adapter = SbbAdapter(qualification_repo=q_repo)
    pdf_text = (
        "GELİR İDARESİ BAŞKANLIĞI 40 DEVLET GELİR UZMAN YARDIMCISI GİRİŞ SINAVI\n"
        "1) En az dört yıllık lisans eğitimi veren hukuk, siyasal bilgiler, iktisat, işletme, "
        "iktisadi ve idari bilimler fakültelerinden mezun olmak.\n"
        "2) ÖSYM tarafından 2025 ve 2026 yıllarında yapılan Kamu Personel Seçme Sınavlarının (KPSS) "
        "KPSSP17, KPSSP18, KPSSP22, KPSSP23, KPSSP47 ve KPSSP48 puan türlerinin herhangi birinden 70 ve üzeri puan almış olmak.\n"
    )
    pdf_res = PdfExtractionResult(text=pdf_text, page_count=3, char_count=len(pdf_text), is_scanned_or_empty=False)
    _, positions = adapter.adapt_listing(
        {"kod": "GIB40", "institution": "GELİR İDARESİ BAŞKANLIĞI", "title": "40 DEVLET GELİR UZMAN YARDIMCISI ALACAK", "date_range": "2 Aralık - 20 Aralık"},
        pdf_res,
        ref_date=datetime.date(2026, 12, 9),
    )
    assert len(positions) == 1
    p = positions[0]
    assert p.education_level == "lisans"
    assert "4419" in p.qualification_codes  # Hukuk
    assert "4421" in p.qualification_codes  # İktisat
    assert "4431" in p.qualification_codes  # İşletme
    assert p.is_education_unresolved is True  # Broad İİBF/SBF stays honestly unresolved

    eng = MatchingEngine()
    hukuk_prof = Profile(
        user_id=802,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=802, program_name="Hukuk")],
        qualification_codes=[UserQualificationCode(user_id=802, code="4419", source_type="program")],
        kpss_records=[UserKPSS(user_id=802, kpss_year=2026, kpss_type="P48", kpss_score=80.0)],
        cities=[UserCity(user_id=802, city_name="", is_all=True)],
    )
    assert eng.match(hukuk_prof, p).status == MatchingStatus.ESLESIYOR


def test_hidden_ales_academic_pdf_auto_deactivated(tmp_path: Path) -> None:
    """Generic title ('3 ALACAK') hiding an ALES Araştırma Görevlisi PDF is automatically marked inactive & academic."""
    q_repo = _init_db_with_quals(tmp_path / "ales.sqlite3")
    adapter = SbbAdapter(qualification_repo=q_repo)
    pdf_text = (
        "BURSA TEKNİK ÜNİVERSİTESİ REKTÖRLÜĞÜNDEN\n"
        "ARAŞTIRMA GÖREVLİSİ ALIM İLANI\n"
        "2547 sayılı Yükseköğretim Kanunu uyarınca ALES puanından en az 70 almış adaylar başvurabilir.\n"
    )
    pdf_res = PdfExtractionResult(text=pdf_text, page_count=2, char_count=len(pdf_text), is_scanned_or_empty=False)
    job, _ = adapter.adapt_listing(
        {"kod": "BTU3", "institution": "BURSA TEKNİK ÜNİVERSİTESİ", "title": "3 ALACAK", "date_range": "2 Aralık - 20 Aralık"},
        pdf_res,
        ref_date=datetime.date(2026, 12, 9),
    )
    meta = json.loads(job.raw_data or "{}")
    assert meta["is_academic"] is True
    assert meta["is_active"] is False
    assert job.is_active is False


def test_affiliated_general_directorate_kk_dedup_and_stale_deactivation(tmp_path: Path) -> None:
    """SBB General Directorate ad matches Kariyer Kapısı parent Ministry ad via birim_adi/title and deactivates stale SBB duplicate."""
    db_file = tmp_path / "dedup_affiliated.sqlite3"
    _init_db_with_quals(db_file)
    repo = JobRepository(str(db_file))

    kk_job = Job(
        source_job_id="kk-dkmp-1",
        title="TARIM VE ORMAN BAKANLIĞI - DOĞA KORUMA VE MİLLİ PARKLAR GENEL MÜDÜRLÜĞÜ- SÖZLEŞMELİ PERSONEL ALIMI İLANI",
        institution="TARIM VE ORMAN BAKANLIĞI",
        birim_adi="DOĞA KORUMA VE MİLLİ PARKLAR GENEL MÜDÜRLÜĞÜ",
        application_start="2026-12-01",
        application_end="2026-12-13T23:59:00",
        link="https://kariyerkapisi.gov.tr/IlanDetay?i=kk-dkmp-1",
        source_hash="h_kk",
        raw_data=json.dumps({"source": "kariyer_kapisi"}),
    )
    kk_pos = JobPosition(
        source_position_id="kk-dkmp-1:p0",
        title="TEKNİKER (BİLGİSAYAR)",
        advertisement_title="TEKNİKER (BİLGİSAYAR)",
        city="ANKARA",
        quota=1,
        education_level="onlisans",
        kpss_type="P93",
        kpss_min_score=70.0,
        kpss_year=2026,
        qualification_codes=["3249"],
        general_conditions="{}",
    )
    repo.upsert_job_detailed(kk_job, [kk_pos])

    # Pre-insert a stale active SBB duplicate as if imported before KK existed
    stale_sbb = Job(
        source_job_id="sbb:STALEDKMP",
        title="406 SÖZLEŞMELİ PERSONEL ALACAK",
        institution="DOĞA KORUMA VE MİLLİ PARKLAR GENEL MÜDÜRLÜĞÜ",
        application_start="2026-12-01",
        application_end="2026-12-13T23:59:00",
        link="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=STALEDKMP",
        source_hash="h_sbb",
        raw_data=json.dumps({"source": "sbb_kamuilan", "is_active": True}),
    )
    repo.upsert_job_detailed(
        stale_sbb,
        [
            JobPosition(
                source_position_id="sbb:STALEDKMP:p0",
                title="406 SÖZLEŞMELİ PERSONEL ALACAK",
                general_conditions="{}",
            )
        ],
    )

    assert find_duplicate_kariyer_kapisi_job(stale_sbb, [kk_job]) is kk_job

    pdf_res = PdfExtractionResult(
        text="DOĞA KORUMA VE MİLLİ PARKLAR 406 SÖZLEŞMELİ PERSONEL 2026 KPSS P93 P3 P94",
        page_count=1,
        char_count=90,
        is_scanned_or_empty=False,
    )
    stats = ingest_sbb_items(
        items_with_pdfs=[
            (
                {
                    "kod": "NEWKODDKMP",
                    "institution": "DOĞA KORUMA VE MİLLİ PARKLAR GENEL MÜDÜRLÜĞÜ",
                    "title": "406 SÖZLEŞMELİ PERSONEL ALACAK",
                    "date_range": "1 Aralık - 13 Aralık",
                },
                pdf_res,
            )
        ],
        write=True,
        db_path=str(db_file),
        ref_date=datetime.date(2026, 12, 9),
    )
    assert stats["skipped_duplicate_kk"] == 1
    # Verify stale SBB duplicate is now deactivated while KK job remains untouched and active
    active_jobs = repo.list_active_jobs()
    active_ids = {j.source_job_id for j in active_jobs}
    assert "kk-dkmp-1" in active_ids
    assert "sbb:STALEDKMP" not in active_ids


def test_pdf_table_continuation_fragment_row_is_skipped(tmp_path: Path) -> None:
    """Mid-sentence page-break continuation rows without title/code/quota (e.g. 'denetim, (vi)...') must NOT become fake positions."""
    from kamudan.scrapers.pdf_extractor import ExtractedPdfTable

    q_repo = _init_db_with_quals(tmp_path / "frag.sqlite3")
    adapter = SbbAdapter(qualification_repo=q_repo)
    tbl = ExtractedPdfTable(
        page_start=1,
        page_end=2,
        raw_column_count=4,
        headers=["Başvuru Kodu", "Unvan", "Kadro Sayısı", "Aranılan Nitelik"],
        rows=[
            ["TU1A", "TÜBA Uzmanı 1", "2", "Hukuk lisans programından mezun olmak. 2026 KPSS P3 en az 70 puan."],
            ["", "", "", "denetim, (vi) Kamu ihale mevzuatı, satın alma ve sözleşme yönetimi."],
            ["TU2A", "TÜBA Uzmanı 2", "1", "İktisat lisans programından mezun olmak. 2026 KPSS P3 en az 70 puan."],
        ],
    )
    pdf_res = PdfExtractionResult(
        text="TÜBA 2026 KPSS P3 en az 70 puan ile uzman alımı",
        page_count=2,
        char_count=95,
        is_scanned_or_empty=False,
        tables=[tbl],
    )
    _, positions = adapter.adapt_listing(
        {"kod": "TUBAFRAG", "institution": "TÜRKİYE BİLİMLER AKADEMİSİ (TÜBA)", "title": "3 UZMAN ALACAK", "date_range": "2 Aralık - 20 Aralık"},
        pdf_res,
        ref_date=datetime.date(2026, 12, 9),
    )
    assert len(positions) == 2
    assert all("denetim" not in p.title.lower() for p in positions)


@pytest.mark.asyncio
async def test_sbb_browser_safe_link_and_inchat_pdf_delivery(tmp_path: Path, monkeypatch) -> None:
    """SBB Telegram links use t.me/<bot>?start=pdf_<id> ('İlan · Başvuru', never SBB portal homepage) and /start pdf_<id> delivers PDF."""
    from unittest.mock import AsyncMock, MagicMock
    from kamudan.handlers.ilanlar_handler import (
        browser_safe_ilan_link,
        fetch_sbb_pdf_bytes,
        format_position_card,
        ilanlar_callback_handler,
        set_bot_username,
    )
    from kamudan.handlers.start_handler import start_command
    from kamudan.models import MatchResult
    from kamudan.scrapers.sbb_adapter import _extract_application_urls_from_pdf

    # 0. PDF application URL extraction (new Kariyer Kapısı, ÖSYM AİS, İŞKUR, excludes non-apply docs)
    ed1, ap1 = _extract_application_urls_from_pdf("Başvurular https://kariyerkapisi.gov.tr/isealim üzerinden yapılır.")
    assert ed1 is None and ap1 == "https://kariyerkapisi.gov.tr/isealim"
    ed2, ap2 = _extract_application_urls_from_pdf("Sınav başvurusu ais.osym.gov.tr adresinden yapılacaktır.")
    assert ap2 == "https://ais.osym.gov.tr"
    ed3, ap3 = _extract_application_urls_from_pdf("Başvurular www.iskur.gov.tr internet adresinden alınır.")
    assert ap3 == "https://www.iskur.gov.tr"
    ed4, ap4 = _extract_application_urls_from_pdf("Eşdeğerlik https://dokuman.osym.gov.tr/pdfdokuman/esdegerlik.pdf belgesi.")
    assert ap4 is None

    db_file = tmp_path / "sbb_pdf_cb.sqlite3"
    _init_db_with_quals(db_file)
    monkeypatch.setattr("kamudan.config.KAMUDAN_DB", db_file)
    monkeypatch.setattr("kamudan.database.KAMUDAN_DB", db_file)
    monkeypatch.setattr("kamudan.config.SBB_PDF_BASE_URL", "")

    cache_root = tmp_path / "raw_cache"
    sess_dir = cache_root / "sbb_tam_20261209-120000"
    sess_dir.mkdir(parents=True)
    fake_pdf = b"%PDF-1.4\n% SBB Official Test PDF\n" + (b"0" * 600)
    (sess_dir / "ilan_001.pdf").write_bytes(fake_pdf)
    (sess_dir / "manifest.json").write_text(
        json.dumps(
            {
                "unique_downloaded": [
                    {
                        "kod": "TESTKOD123",
                        "institution": "İÇİŞLERİ BAKANLIĞI",
                        "title": "1170 SÖZLEŞMELİ PERSONEL ALACAK",
                        "pdf_file": "ilan_001.pdf",
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    monkeypatch.setattr("kamudan.config.DATA_DIR", tmp_path)

    repo = JobRepository(str(db_file))
    sbb_job = Job(
        source_job_id="sbb:TESTKOD123",
        title="1170 SÖZLEŞMELİ PERSONEL ALACAK",
        institution="İÇİŞLERİ BAKANLIĞI",
        application_start="2026-12-01",
        application_end="2026-12-20T23:59:00",
        link="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=TESTKOD123",
        apply_url="https://kariyerkapisi.gov.tr/isealim",
        source_hash="h_pdf",
        raw_data=json.dumps({"source": "sbb_kamuilan", "is_active": True, "sbb_kod": "TESTKOD123"}),
    )
    sbb_pos = JobPosition(
        source_position_id="sbb:TESTKOD123:p0",
        title="Büro Personeli",
        general_conditions="{}",
    )
    saved_job, _ = repo.upsert_job(sbb_job, [sbb_pos])

    set_bot_username("Kamudan_Bot")
    try:
        safe_url, safe_lbl = browser_safe_ilan_link(saved_job, saved_job.link or "", short_label=True)
        assert safe_url == f"https://t.me/Kamudan_Bot?start=pdf_{saved_job.id}"
        assert safe_lbl == "İlan"

        compact_card = format_position_card(
            saved_job,
            sbb_pos,
            MatchResult(status=MatchingStatus.ESLESIYOR, position_title="Büro Personeli"),
            index_on_page=1,
            compact=True,
        )
        assert "kamuilan.sbb.gov.tr" not in compact_card
        assert "SBB Portal" not in compact_card
        assert "e-Devlet" not in compact_card
        assert f'href="https://t.me/Kamudan_Bot?start=pdf_{saved_job.id}">İlan</a>' in compact_card
        assert 'href="https://kariyerkapisi.gov.tr/isealim">Başvuru</a>' in compact_card

        pdf_data, fname = fetch_sbb_pdf_bytes(saved_job, cache_root=cache_root)
        assert pdf_data == fake_pdf
        assert fname.endswith(".pdf")

        # Clicking 'İlan' triggers /start pdf_<id> -> auto-deletes /start message & sends PDF with ✖️ Kapat button
        upd_start = MagicMock()
        upd_start.effective_user = MagicMock(id=9901, username="tester", first_name="Test", last_name="")
        upd_start.effective_chat = MagicMock(id=9901)
        upd_start.message = MagicMock()
        upd_start.message.delete = AsyncMock()
        upd_start.message.reply_document = AsyncMock()
        upd_start.message.reply_text = AsyncMock()
        ctx_start = MagicMock()
        ctx_start.args = [f"pdf_{saved_job.id}"]
        ctx_start.bot = MagicMock()
        ctx_start.bot.send_document = AsyncMock()
        ctx_start.bot.send_message = AsyncMock()
        await start_command(upd_start, ctx_start)
        upd_start.message.delete.assert_awaited_once()
        ctx_start.bot.send_document.assert_awaited_once()
        assert ctx_start.bot.send_document.call_args.kwargs["document"].read() == fake_pdf
        close_kb = ctx_start.bot.send_document.call_args.kwargs["reply_markup"]
        assert close_kb.inline_keyboard[0][0].callback_data == "ilan_del:9901"

        # Clicking ✖️ Kapat deletes the PDF message cleanly
        upd_del = MagicMock()
        upd_del.effective_user = MagicMock(id=9901)
        upd_del.callback_query = MagicMock()
        upd_del.callback_query.data = "ilan_del:9901"
        upd_del.callback_query.answer = AsyncMock()
        upd_del.callback_query.message = MagicMock()
        upd_del.callback_query.message.delete = AsyncMock()
        await ilanlar_callback_handler(upd_del, MagicMock())
        upd_del.callback_query.message.delete.assert_awaited_once()

        # Detail view callback button also delivers PDF cleanly
        upd = MagicMock()
        upd.effective_user = MagicMock(id=9901)
        upd.callback_query = MagicMock()
        upd.callback_query.data = f"ilan_pdf:9901:{saved_job.id}"
        upd.callback_query.answer = AsyncMock()
        upd.callback_query.message = MagicMock()
        upd.callback_query.message.reply_document = AsyncMock()
        upd.callback_query.message.reply_text = AsyncMock()
        ctx = MagicMock()
        ctx.user_data = {}
        await ilanlar_callback_handler(upd, ctx)
        upd.callback_query.message.reply_document.assert_awaited_once()
        assert upd.callback_query.message.reply_document.call_args.kwargs["document"].read() == fake_pdf
    finally:
        set_bot_username(None)


def test_embedded_sbb_pdf_server_serves_webview_and_inline_pdf(tmp_path: Path) -> None:
    """Built-in SbbPdfServer serves /view/<id> (PDF.js viewer) and /pdf/<id>.pdf inline, rejecting non-SBB/unknown IDs."""
    from kamudan.handlers.ilanlar_handler import browser_safe_ilan_link, format_position_card, set_pdf_base_url
    from kamudan.models import MatchResult
    from kamudan.services.pdf_server import SbbPdfServer

    db_file = tmp_path / "pdf_srv.sqlite3"
    _init_db_with_quals(db_file)
    cache_root = tmp_path / "raw_cache"
    sess_dir = cache_root / "sbb_tam_20261209-130000"
    sess_dir.mkdir(parents=True)
    fake_pdf = b"%PDF-1.4\n% Live WebView Test PDF\n" + (b"X" * 800)
    (sess_dir / "ilan_007.pdf").write_bytes(fake_pdf)
    (sess_dir / "manifest.json").write_text(
        json.dumps(
            {
                "unique_downloaded": [
                    {
                        "kod": "VIEWKOD7",
                        "institution": "EYYÜBİYE BELEDİYE BAŞKANLIĞI",
                        "title": "9 MEMUR ALACAK",
                        "pdf_file": "ilan_007.pdf",
                    }
                ]
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    repo = JobRepository(str(db_file))
    sbb_job, _ = repo.upsert_job(
        Job(
            source_job_id="sbb:VIEWKOD7",
            title="9 MEMUR ALACAK",
            institution="EYYÜBİYE BELEDİYE BAŞKANLIĞI",
            application_end="2026-12-20T23:59:00",
            link="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=VIEWKOD7",
            apply_url="https://www.eyyubiye.bel.tr",
            source_hash="h_v7",
            raw_data=json.dumps({"source": "sbb_kamuilan", "is_active": True, "sbb_kod": "VIEWKOD7"}),
        ),
        [JobPosition(source_position_id="sbb:VIEWKOD7:p0", title="Zabıta Memuru", general_conditions="{}")],
    )
    kk_job, _ = repo.upsert_job(
        Job(
            source_job_id="kk-non-sbb-1",
            title="TEKNİKER",
            institution="ÖRNEK KURUM",
            application_end="2026-12-20T23:59:00",
            link="https://kariyerkapisi.gov.tr/Ilanlar/UyeIlanDetay?i=kk-non-sbb-1",
            source_hash="h_kk7",
            raw_data=json.dumps({"source": "kariyer_kapisi"}),
        ),
        [JobPosition(source_position_id="kk-non-sbb-1:p0", title="Tekniker", general_conditions="{}")],
    )

    srv = SbbPdfServer(db_path=db_file, cache_root=cache_root, host="127.0.0.1", port=0)
    base_url = srv.start()
    set_pdf_base_url(base_url)
    try:
        # 1. Card link uses /view/<id> (NOT t.me/?start, NOT kamudan 404 URL)
        safe_u, safe_l = browser_safe_ilan_link(sbb_job, sbb_job.link or "", short_label=True)
        assert safe_u == f"{base_url}/view/{sbb_job.id}"
        assert safe_l == "İlan"
        card = format_position_card(
            sbb_job,
            sbb_job.positions[0],
            MatchResult(status=MatchingStatus.ESLESIYOR, position_title="Zabıta Memuru"),
            index_on_page=1,
            compact=True,
        )
        assert f'href="{base_url}/view/{sbb_job.id}">İlan</a>' in card
        assert 'href="https://www.eyyubiye.bel.tr">Başvuru</a>' in card
        assert "t.me/" not in card

        # 2. /health, /view/<id>, and /pdf/<id>.pdf work cleanly
        r_health = httpx.get(f"{base_url}/health", timeout=5)
        assert r_health.status_code == 200

        r_view = httpx.get(f"{base_url}/view/{sbb_job.id}", timeout=5)
        assert r_view.status_code == 200
        assert "Eyyübiye Belediye Başkanlığı" in r_view.text
        assert f"/pdf/{sbb_job.id}.pdf" in r_view.text
        assert "https://www.eyyubiye.bel.tr" in r_view.text

        r_pdf = httpx.get(f"{base_url}/pdf/{sbb_job.id}.pdf", timeout=5)
        assert r_pdf.status_code == 200
        assert r_pdf.headers.get("content-type") == "application/pdf"
        assert "inline" in (r_pdf.headers.get("content-disposition") or "")
        assert r_pdf.content == fake_pdf

        # 3. Security: non-SBB job IDs and unknown IDs strictly return 404
        assert httpx.get(f"{base_url}/pdf/{kk_job.id}.pdf", timeout=5).status_code == 404
        assert httpx.get(f"{base_url}/view/999999", timeout=5).status_code == 404
    finally:
        set_pdf_base_url(None)
        srv.stop()


def test_backup_rotation_keeps_only_latest_n_backups(tmp_path: Path) -> None:
    """create_timestamped_backup automatically prunes older backups beyond keep_last."""
    import os
    from kamudan.scrapers.live_fetcher import create_timestamped_backup

    db_file = tmp_path / "rot_test.sqlite3"
    db_file.write_bytes(b"SQLite-dummy-content-123456")

    # Seed 4 older backups with distinct ascending timestamps
    seeded: list[Path] = []
    base_ts = 1_700_000_000
    for idx in range(1, 5):
        p = tmp_path / f"rot_test.sqlite3.yedek-2026120{idx}-010000"
        p.write_bytes(b"old")
        os.utime(p, (base_ts + idx * 100, base_ts + idx * 100))
        seeded.append(p)

    newest = create_timestamped_backup(db_file, keep_last=3)
    remaining = sorted(tmp_path.glob("rot_test.sqlite3.yedek-*"))
    assert len(remaining) == 3
    assert newest in remaining
    assert seeded[-1] in remaining
    assert seeded[-2] in remaining
    assert seeded[0] not in remaining
    assert seeded[1] not in remaining


def test_incremental_sbb_fetch_skips_known_rotated_kod_without_pdf_download(tmp_path: Path) -> None:
    """Autonomous live SBB fetch skips already-stored SBB ads (even with new AES kod) BEFORE downloading PDFs."""
    html_text = (FIXTURES_DIR / "index_sample.html").read_text(encoding="utf-8")
    in_scope, _ = parse_sbb_index_html(html_text, include_academic=False)
    assert len(in_scope) >= 1

    db_file = tmp_path / "inc_sbb.sqlite3"
    _init_db_with_quals(db_file)
    repo = JobRepository(str(db_file))
    # Pre-insert ALL in-scope listings with OLD rotated AES kod tokens
    for idx, it in enumerate(in_scope):
        old_id = f"sbb:OLD_ROTATED_KOD_{idx}"
        repo.upsert_job(
            Job(
                source_job_id=old_id,
                title=it["title"],
                institution=it["institution"],
                application_end="2026-12-20T23:59:00",
                link=f"https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=OLD_ROTATED_KOD_{idx}",
                source_hash=f"h_old_{idx}",
                raw_data=json.dumps({"source": "sbb_kamuilan", "is_active": True}),
            ),
            [JobPosition(source_position_id=f"{old_id}:p0", title=it["title"], general_conditions="{}")],
        )

    pdf_requests: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        if "ilanDetay.aspx" in str(request.url):
            pdf_requests.append(str(request.url))
            return httpx.Response(500, text="Should not download already-stored SBB PDF")
        return httpx.Response(200, text=html_text)

    mock_client = httpx.Client(transport=httpx.MockTransport(handler))
    rc = run_sbb_fetch(
        confirm_live=True,
        write=True,
        db_path=str(db_file),
        max_ilan=10,
        force=True,
        cache_base_dir=tmp_path / "cache",
        client=mock_client,
        delay_seconds=0.0,
        ref_date=datetime.date(2026, 12, 9),
    )
    assert rc == 0
    assert pdf_requests == []







