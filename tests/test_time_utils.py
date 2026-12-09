"""Unit and cross-system consistency tests for exact Turkey time (UTC+3) deadline expiration."""

from __future__ import annotations

import datetime
import json
from pathlib import Path

from fastapi.testclient import TestClient

from kamudan.database import init_db
from kamudan.handlers.ilanlar_handler import IlanlarService, is_job_expired
from kamudan.models import Job, JobPosition, Profile, Qualification, UserCity, UserKPSS, UserProgram, UserQualificationCode
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.position_action_repository import PositionActionRepository
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.repositories.user_repository import UserRepository
from kamudan.repositories.web_link_repository import WebLinkRepository
from kamudan.scrapers.live_fetcher import is_deadline_active
from kamudan.services.notification_service import NotificationRepository, NotificationService
from kamudan.services.sbb_analytics import get_institution_history
from kamudan.time_utils import (
    TR_TZ,
    hours_until_deadline,
    is_deadline_expired,
    now_tr,
    parse_tr_deadline,
)
from kamudan.web.app import create_app


def test_parse_tr_deadline_formats():
    dt_iso = parse_tr_deadline("2026-12-09T17:00:00")
    assert dt_iso == datetime.datetime(2026, 12, 9, 17, 0, 0, tzinfo=TR_TZ)

    dt_date = parse_tr_deadline("2026-12-09")
    assert dt_date == datetime.datetime(2026, 12, 9, 23, 59, 59, tzinfo=TR_TZ)

    dt_tr = parse_tr_deadline("09.12.2026")
    assert dt_tr == datetime.datetime(2026, 12, 9, 23, 59, 59, tzinfo=TR_TZ)

    dt_utc = parse_tr_deadline("2026-12-09T14:00:00Z")
    assert dt_utc == datetime.datetime(2026, 12, 9, 17, 0, 0, tzinfo=TR_TZ)

    assert parse_tr_deadline(None) is None
    assert parse_tr_deadline("") is None
    assert parse_tr_deadline("belirtilmemiş") is None


def test_exact_hour_minute_expiration_in_tr_tz():
    deadline = "2026-12-09T17:00:00"

    # 16:59 TRT (13:59 UTC) -> active
    before_tr = datetime.datetime(2026, 12, 9, 16, 59, 0, tzinfo=TR_TZ)
    before_utc = datetime.datetime(2026, 12, 9, 13, 59, 0, tzinfo=datetime.timezone.utc)
    assert is_deadline_expired(deadline, now=before_tr) is False
    assert is_deadline_expired(deadline, now=before_utc) is False
    assert is_job_expired(deadline, now=before_tr) is False
    assert is_deadline_active(deadline, now=before_tr) is True
    assert hours_until_deadline(deadline, now=before_tr) > 0

    # Exact boundary 17:00:00 TRT -> still active
    at_boundary = datetime.datetime(2026, 12, 9, 17, 0, 0, tzinfo=TR_TZ)
    assert is_deadline_expired(deadline, now=at_boundary) is False

    # 17:01 TRT (14:01 UTC) & 19:47 TRT -> expired!
    after_tr = datetime.datetime(2026, 12, 9, 17, 1, 0, tzinfo=TR_TZ)
    after_utc = datetime.datetime(2026, 12, 9, 14, 1, 0, tzinfo=datetime.timezone.utc)
    evening_tr = datetime.datetime(2026, 12, 9, 19, 47, 0, tzinfo=TR_TZ)
    assert is_deadline_expired(deadline, now=after_tr) is True
    assert is_deadline_expired(deadline, now=after_utc) is True
    assert is_deadline_expired(deadline, now=evening_tr) is True
    assert is_job_expired(deadline, now=evening_tr) is True
    assert is_deadline_active(deadline, now=evening_tr) is False
    assert hours_until_deadline(deadline, now=evening_tr) < 0


def test_date_only_deadline_and_date_only_reference_backward_compat():
    # Date-only deadline stays valid until 23:59:59 TRT on that date
    evening_tr = datetime.datetime(2026, 12, 9, 19, 47, 0, tzinfo=TR_TZ)
    assert is_deadline_expired("2026-12-09", now=evening_tr) is False

    next_day = datetime.datetime(2026, 12, 10, 0, 1, 0, tzinfo=TR_TZ)
    assert is_deadline_expired("2026-12-09", now=next_day) is True

    # Date-only reference (used in legacy unit tests) preserves whole-day active semantics
    assert is_deadline_expired("2026-12-09T17:00:00", now="2026-12-09") is False
    assert is_deadline_expired("2026-12-09T17:00:00", now=datetime.date(2026, 12, 9)) is False
    assert is_deadline_expired("2026-12-09T17:00:00", now=datetime.date(2026, 12, 10)) is True


def test_expired_clock_time_hidden_across_web_and_telegram(tmp_path: Path):
    """A job whose closing hour/minute has already passed today must be hidden across all active views."""
    db = tmp_path / "clock_expire.sqlite3"
    init_db(db)
    QualificationRepository(db).add_qualifications(
        [
            Qualification(
                level="onlisans",
                code="3249",
                education_condition_raw="Bilgisayar Programcılığı önlisans programından mezun olmak.",
                program_names_derived=["Bilgisayar Programcılığı"],
            )
        ],
        "t-clock",
    )

    current_tr = now_tr().replace(microsecond=0)
    passed_deadline = (current_tr - datetime.timedelta(minutes=5)).replace(tzinfo=None).isoformat()
    future_deadline = (current_tr + datetime.timedelta(hours=5)).replace(tzinfo=None).isoformat()

    job_repo = JobRepository(db)
    expired_job, _ = job_repo.upsert_job(
        Job(
            source_job_id="clock-expired-1",
            title="SÜRESİ GEÇEN TEKNİKER İLANI",
            institution="GELİR İDARESİ BAŞKANLIĞI",
            source_hash="ce1",
            raw_data=json.dumps({"source": "kariyer_kapisi"}),
            application_start=(current_tr - datetime.timedelta(days=5)).date().isoformat(),
            application_end=passed_deadline,
            link="https://kariyerkapisi.gov.tr/Ilanlar/UyeIlanDetay?i=clock-expired-1",
            ilan_no="ILN999001",
            edevlet_url="https://www.turkiye.gov.tr/gelir-idaresi",
        ),
        [
            JobPosition(
                title="SÖZLEŞMELİ TEKNİKER (BİLGİSAYAR)",
                source_position_id="clock-expired-1:p1",
                education_level="onlisans",
                qualification_codes=["3249"],
                kpss_type="P93",
                kpss_year=2026,
                kpss_min_score=70.0,
                quota=3,
                city="ANKARA",
                kpss_required=True,
            )
        ],
    )
    active_job, _ = job_repo.upsert_job(
        Job(
            source_job_id="clock-active-1",
            title="AKTİF TEKNİKER İLANI",
            institution="TARIM VE ORMAN BAKANLIĞI",
            source_hash="ca1",
            raw_data=json.dumps({"source": "kariyer_kapisi"}),
            application_start=(current_tr - datetime.timedelta(days=2)).date().isoformat(),
            application_end=future_deadline,
            link="https://kariyerkapisi.gov.tr/Ilanlar/UyeIlanDetay?i=clock-active-1",
            ilan_no="ILN999002",
        ),
        [
            JobPosition(
                title="TEKNİKER (BİLGİSAYAR)",
                source_position_id="clock-active-1:p1",
                education_level="onlisans",
                qualification_codes=["3249"],
                kpss_type="P93",
                kpss_year=2026,
                kpss_min_score=70.0,
                quota=1,
                city="ANKARA",
                kpss_required=True,
            )
        ],
    )

    uid = 888111
    user_repo = UserRepository(db)
    user_repo.get_or_create_user(uid, username="clockuser", first_name="Test")
    profile = Profile(
        user_id=uid,
        education_level="onlisans",
        allow_general=True,
        programs=[UserProgram(user_id=uid, program_name="Bilgisayar Programcılığı")],
        qualification_codes=[
            UserQualificationCode(user_id=uid, code="3001", source_type="general_2001_3001_4001"),
            UserQualificationCode(user_id=uid, code="3249", source_type="program"),
        ],
        kpss_records=[UserKPSS(user_id=uid, kpss_year=2026, kpss_type="P93", kpss_score=82.5)],
        cities=[UserCity(user_id=uid, city_name="ANKARA", is_all=True)],
    )
    user_repo.save_profile(profile)
    PositionActionRepository(db).toggle_action(uid, "clock-expired-1:p1", "saved")
    PositionActionRepository(db).toggle_action(uid, "clock-active-1:p1", "saved")
    NotificationRepository(db).set_settings(uid, enabled=True, include_uncertain=True, remind_deadline=True)

    # 1. Model & Repository invariants
    assert expired_job.is_active is False
    assert active_job.is_active is True
    active_list = job_repo.list_active_jobs(limit=50)
    assert [j.source_job_id for j in active_list] == ["clock-active-1"]
    assert job_repo.count_jobs(active_only=True) == 1

    # 2. Telegram Matching, Notifications & Institution History
    ilan_svc = IlanlarService(str(db))
    matched, unverified, incompatible, _, exp_cnt = ilan_svc.evaluate_all_jobs(profile)
    assert [j.source_job_id for j, _, _ in matched] == ["clock-active-1"]
    assert exp_cnt >= 1

    notif_svc = NotificationService(str(db))
    pending_new = notif_svc.find_pending_notifications(uid)
    assert [j.source_job_id for j, _, _ in pending_new] == ["clock-active-1"]
    pending_rem = notif_svc.find_pending_deadline_reminders(uid, hours_ahead=48.0)
    assert [j.source_job_id for j, _, _ in pending_rem] == ["clock-active-1"]

    hist = get_institution_history("GİB", db_path=db)
    assert hist["found"] is True
    assert hist["active_count"] == 0
    assert hist["archive_count"] == 1

    # 3. Web App (API, Explorer, Summary, Calendar, Detail, .ics)
    app = create_app(db_path=db, cache_root=tmp_path / "raw_cache")
    client = TestClient(app)
    code = WebLinkRepository(db).create_code_for_telegram(uid)["code"]
    client.post("/api/auth/telegram/verify", json={"code": code})

    res_jobs = client.get("/api/jobs?tab=all").json()
    assert [it["title"] for it in res_jobs["items"]] == ["TEKNİKER (BİLGİSAYAR)"]

    assert "ILN999001" not in client.get("/").text
    assert "ILN999002" in client.get("/").text
    assert "SÜRESİ GEÇEN TEKNİKER" not in client.get("/ozet").text

    # /takvim retains expired tracked/matched items as dimmed read-only entries without apply/.ics links
    takvim_html = client.get("/takvim").text
    assert "SÖZLEŞMELİ TEKNİKER (BİLGİSAYAR)" in takvim_html
    assert "Süresi Doldu" in takvim_html
    assert 'class="is-expired"' in takvim_html
    assert f'/api/calendar.ics?scope=job&job_id={expired_job.id}' not in takvim_html
    assert "https://www.turkiye.gov.tr/gelir-idaresi" not in takvim_html
    assert "https://kariyerkapisi.gov.tr/Ilanlar/UyeIlanDetay?i=clock-expired-1" not in takvim_html
    assert "openDrawer" in takvim_html

    # Guest /api/calendar/items returns expired tracked items without links
    guest_client = TestClient(app)
    cal_api = guest_client.post(
        "/api/calendar/items",
        json={"actions": {"saved": ["clock-expired-1:p1", "clock-active-1:p1"], "applied": [], "hidden": []}},
    )
    assert cal_api.status_code == 200
    cal_items = cal_api.json()["tracked"]
    exp_item = next(it for it in cal_items if it["job_id"] == expired_job.id)
    assert exp_item["is_expired"] is True
    assert exp_item["apply_url"] is None
    assert exp_item["ilan_url"] is None

    # Single-job .ics export rejects expired job; bulk saved .ics excludes expired job
    assert client.get(f"/api/calendar.ics?scope=job&job_id={expired_job.id}").status_code == 404
    ics_saved = client.get("/api/calendar.ics?scope=saved")
    assert ics_saved.status_code == 200
    assert "TARIM VE ORMAN" in ics_saved.text
    assert "GELİR İDARESİ" not in ics_saved.text

    # Direct shareable detail URL remains accessible as expired archive without apply/external/.ics buttons
    det_html = client.get(f"/ilan/{expired_job.id}").text
    assert "Süresi Dolmuş / Arşiv" in det_html
    assert "Takvime Ekle (.ics)" not in det_html
    assert "https://www.turkiye.gov.tr/gelir-idaresi" not in det_html
    assert "https://kariyerkapisi.gov.tr/Ilanlar/UyeIlanDetay?i=clock-expired-1" not in det_html
