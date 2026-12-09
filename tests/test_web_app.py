"""End-to-end TestClient tests for the KAMUDAN web application (isolated temp DB, offline)."""

from __future__ import annotations

import datetime
import json
from pathlib import Path

from fastapi.testclient import TestClient
import pytest

from kamudan.database import init_db
from kamudan.models import Job, JobPosition, Qualification
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.repositories.user_repository import UserRepository
from kamudan.repositories.web_link_repository import WebLinkRepository
from kamudan.services.notification_service import NotificationRepository
from kamudan.web.app import create_app
from kamudan.web.deps import SESSION_COOKIE_NAME, sign_session_token, verify_session_token

TODAY = datetime.date.today()
FUTURE = (TODAY + datetime.timedelta(days=20)).isoformat()
SOON = (TODAY + datetime.timedelta(days=1)).isoformat()
PAST = (TODAY - datetime.timedelta(days=400)).isoformat()
SBB_KOD = "TESTKOD123"
FAKE_PDF = b"%PDF-1.4\n" + b"0" * 800 + b"\n%%EOF"


def _pos(title: str, sid: str, codes: list[str], level: str = "onlisans") -> JobPosition:
    return JobPosition(
        title=title,
        source_position_id=sid,
        education_level=level,
        qualification_codes=codes,
        kpss_type="P93",
        kpss_year=2026,
        kpss_min_score=70.0,
        quota=2,
        city="ANKARA",
        kpss_required=True,
    )


@pytest.fixture
def web_env(tmp_path: Path):
    db = tmp_path / "web.sqlite3"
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
        "t-test",
    )
    repo = JobRepository(db)

    def mk(sid, title, inst, end, link, raw):
        return Job(
            source_job_id=sid,
            title=title,
            institution=inst,
            source_hash=sid,
            raw_data=json.dumps(raw),
            application_start=TODAY.isoformat(),
            application_end=end,
            link=link,
        )

    repo.upsert_job(
        mk("kk-1", "TEKNİKER (BİLGİSAYAR)", "TARIM VE ORMAN BAKANLIĞI", SOON, None, {"source": "kariyer_kapisi"}),
        [_pos("Tekniker", "kk-1:p1", ["3249"])],
    )
    repo.upsert_job(
        mk(
            f"sbb:{SBB_KOD}",
            "9 MEMUR ALACAK",
            "TEST BELEDİYE BAŞKANLIĞI",
            FUTURE,
            f"https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod={SBB_KOD}",
            {"source": "sbb_kamuilan", "sbb_kod": SBB_KOD},
        ),
        [_pos("Memur", "sbb:p1", ["3001"])],
    )
    repo.upsert_job(
        mk(
            "sbb:ARSIV1",
            "ESKİ ARŞİV İLANI",
            "DEVLET DEMİRYOLLARI İŞLETMESİ",
            PAST,
            "https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=ARSIV1",
            {"source": "sbb_kamuilan", "is_active": False, "is_archive": True, "archive_year": 2021},
        ),
        [_pos("Arşiv Pozisyon", "sbb:arsiv:p1", ["3249"])],
    )

    cache = tmp_path / "raw_cache" / "sbb_test"
    cache.mkdir(parents=True)
    (cache / "a.pdf").write_bytes(FAKE_PDF)
    (cache / "manifest.json").write_text(
        json.dumps({"downloaded": [{"kod": SBB_KOD, "pdf_file": "a.pdf"}]}), encoding="utf-8"
    )

    app = create_app(db_path=db, cache_root=tmp_path / "raw_cache")
    return TestClient(app), db


GUEST = {
    "education_level": "onlisans",
    "programs": ["Bilgisayar Programcılığı"],
    "kpss_records": [{"kpss_year": 2026, "kpss_type": "P93", "kpss_score": 82.5}],
    "all_cities": True,
}


def _job_id(client: TestClient, source: str) -> int:
    return client.get(f"/api/jobs?source={source}&tab=all").json()["items"][0]["job_id"]


def test_all_pages_render(web_env):
    client, _ = web_env
    for path in ["/", "/profil", "/ozet", "/analiz", "/analiz?year=2021", "/kurum", "/takvim", "/health"]:
        r = client.get(path)
        assert r.status_code == 200, path
    home_html = client.get("/").text
    assert "/static/img/favicon.svg" in home_html
    assert "/static/img/logo-light.svg" in home_html
    assert "/static/img/logo-dark.svg" in home_html
    for svg_path in [
        "/favicon.ico",
        "/static/img/favicon.svg",
        "/static/img/logo-light.svg",
        "/static/img/logo-dark.svg",
    ]:
        sr = client.get(svg_path)
        assert sr.status_code == 200, svg_path
        assert "image/svg+xml" in sr.headers.get("content-type", "")
        assert "viewBox=" in sr.text
    kk = _job_id(client, "kariyer_kapisi")
    r = client.get(f"/ilan/{kk}")
    assert r.status_code == 200
    assert "resmî ilan metnini" in r.text
    assert client.get("/ilan/999999").status_code == 404
    assert "Kesinlikle uygunsunuz" not in client.get("/").text


def test_wal_pragmas(web_env):
    from kamudan.web.deps import ensure_wal_pragmas

    _, db = web_env
    p = ensure_wal_pragmas(db)
    assert p["journal_mode"] == "wal" and p["busy_timeout"] == 5000 and p["foreign_keys"] == 1


def test_archive_never_leaks(web_env):
    client, _ = web_env
    for tab in ["all", "last_3_days", "no_kpss", "saved", "applied", "hidden"]:
        items = client.get(f"/api/jobs?tab={tab}").json()["items"]
        assert all("ESKİ ARŞİV" not in i["job_title"] for i in items)
    for tab in ["matched", "uncertain", "near_miss", "all", "unmatched"]:
        res = client.post("/api/jobs/evaluate", json={"profile": GUEST, "tab": tab}).json()
        assert all("ARŞİV" not in i["job_title"] for i in res["items"]), tab
    assert client.get("/api/jobs?tab=all").json()["total"] == 2


def test_guest_evaluate_matching(web_env):
    client, _ = web_env
    res = client.post("/api/jobs/evaluate", json={"profile": GUEST, "tab": "matched"}).json()
    titles = [i["title"] for i in res["items"]]
    assert res["has_profile"] is True
    assert "Tekniker" in titles
    assert all(i["status"] == "matched" for i in res["items"])


def test_qualification_search_and_locations(web_env):
    client, _ = web_env
    q = client.get("/api/qualifications/search?level=onlisans&q=bilgisayar").json()
    assert any(i["code"] == "3249" for i in q["items"])
    assert client.get("/api/qualifications/search?level=onlisans&q=3249").json()["count"] >= 1
    assert client.get("/api/qualifications/search?level=lisans&q=uydurma_bolum_xyz").json()["count"] == 0
    assert client.get("/api/locations").json()["count"] == 81


def test_unified_links_and_pdf_serving(web_env):
    client, _ = web_env
    sbb = _job_id(client, "sbb_kamuilan")
    kk = _job_id(client, "kariyer_kapisi")
    item = client.get("/api/jobs?source=sbb_kamuilan&tab=all").json()["items"][0]
    assert item["ilan_url"] == f"/view/{sbb}"
    assert "kamuilan.sbb.gov.tr" not in item["ilan_url"]
    kk_item = client.get("/api/jobs?source=kariyer_kapisi&tab=all").json()["items"][0]
    assert kk_item["ilan_url"] == f"/view/{kk}"

    assert client.get(f"/view/{sbb}").status_code == 200
    pdf = client.get(f"/pdf/{sbb}.pdf")
    assert pdf.status_code == 200 and pdf.content[:4] == b"%PDF"
    assert pdf.headers["content-type"] == "application/pdf"
    # Kariyer Kapısı official announcement sheet opens at /view/{kk}, while /pdf/{kk}.pdf stays 404
    r_kk_view = client.get(f"/view/{kk}")
    assert r_kk_view.status_code == 200
    assert "Tarım ve Orman Bakanlığı" in r_kk_view.text
    assert "IlanDetay?i=kk-1" in r_kk_view.text
    assert "UyeIlanDetay?i=kk-1" in r_kk_view.text
    assert client.get(f"/pdf/{kk}.pdf").status_code == 404


def test_ics_export(web_env):
    client, _ = web_env
    kk = _job_id(client, "kariyer_kapisi")
    r = client.get(f"/api/calendar.ics?scope=job&job_id={kk}")
    assert r.status_code == 200 and b"BEGIN:VCALENDAR" in r.content
    assert r.headers["content-type"].startswith("text/calendar")
    assert client.get("/api/calendar.ics?scope=saved").status_code == 404


def test_analytics_and_kurum_abbreviation(web_env):
    client, _ = web_env
    a = client.get("/api/analytics").json()
    assert a["passive_jobs"] == 1 and a["active_jobs"] == 1
    h = client.get("/api/institutions/TCDD").json()
    assert h["found"] is True and h["archive_count"] == 1
    page = client.get("/kurum/tcdd")
    assert page.status_code == 200 and "DEMİRYOLLARI" in page.text.upper()
    assert client.get("/kurum/boyle_bir_kurum_yok_xyz").status_code == 200


def test_session_token_security():
    tok = sign_session_token(42)
    assert verify_session_token(tok) == 42
    flipped = "0" if tok[-1] != "0" else "1"
    assert verify_session_token(tok[:-1] + flipped) is None
    assert verify_session_token(sign_session_token(42, expires_at=1)) is None
    assert verify_session_token("garbage") is None


def test_auth_required_endpoints(web_env):
    client, _ = web_env
    assert client.get("/api/profile").json()["authenticated"] is False
    assert client.put("/api/profile", json={}).status_code == 401
    assert client.get("/api/notifications/settings").status_code == 401
    assert client.post("/api/positions/x:y/action", json={"action": "save"}).status_code == 401


def test_telegram_linking_and_bidirectional_sync(web_env):
    client, db = web_env
    uid = 777001
    UserRepository(db).get_or_create_user(uid)
    code = WebLinkRepository(db).create_code_for_telegram(uid)["code"]
    assert len(code) == 6

    r = client.post(
        "/api/auth/telegram/verify",
        json={"code": code, "import_guest_profile": True, "guest_profile": GUEST},
    )
    assert r.status_code == 200 and r.json()["imported_guest_profile"] is True
    set_cookie = r.headers["set-cookie"].lower()
    assert SESSION_COOKIE_NAME in set_cookie and "httponly" in set_cookie
    # reusable permanent code across devices/browsers
    assert client.post("/api/auth/telegram/verify", json={"code": code}).status_code == 200

    # Web -> DB (Telegram side) visible
    prof = UserRepository(db).get_profile(uid)
    assert prof.education_level == "onlisans" and "3249" in prof.all_codes

    # Profile update via web
    upd = dict(GUEST, keyword_filters={"exclude": ["şoför"], "prefer": ["tekniker"]})
    assert client.put("/api/profile", json=upd).status_code == 200
    from kamudan.repositories.user_extras_repository import UserExtrasRepository

    assert UserExtrasRepository(db).get_keyword_filters(uid)["exclude"] == ["şoför"]

    # Action + note -> DB
    pid = "kk-1:p1"
    a = client.post(f"/api/positions/{pid}/action", json={"action": "save"}).json()
    assert a["active"] is True
    client.put(f"/api/positions/{pid}/note", json={"note": "belgeler hazır"})
    assert UserExtrasRepository(db).get_note(uid, pid) == "belgeler hazır"
    assert client.get("/api/jobs?tab=saved").json()["total"] == 1
    assert client.get("/takvim").status_code == 200
    assert client.get("/api/calendar.ics?scope=saved").status_code == 200

    # Notification settings both ways
    client.put("/api/notifications/settings", json={"enabled": True, "digest_mode": "daily"})
    assert NotificationRepository(str(db)).get_settings(uid).digest_mode == "daily"
    NotificationRepository(str(db)).set_settings(uid, include_uncertain=True)
    assert client.get("/api/notifications/settings").json()["include_uncertain"] is True

    # Telegram -> Web: profile changed in DB shows up on web
    p2 = UserRepository(db).get_profile(uid)
    p2.allow_general = False
    UserRepository(db).save_profile(p2)
    assert client.get("/api/profile").json()["profile"]["allow_general"] is False

    out = client.post("/api/auth/logout")
    assert out.status_code == 200
    client.cookies.clear()
    assert client.get("/api/auth/me").json()["authenticated"] is False


def test_web_code_flow_started_on_web(web_env):
    client, db = web_env
    code = client.post("/api/auth/telegram/request-code").json()["code"]
    repo = WebLinkRepository(db)
    # not yet approved in Telegram
    assert client.post("/api/auth/telegram/verify", json={"code": code}).status_code == 400
    code2 = client.post("/api/auth/telegram/request-code").json()["code"]
    assert repo.bind_telegram_to_code(code2, 555) is True
    assert client.post("/api/auth/telegram/verify", json={"code": code2}).status_code == 200


def test_expired_link_code_rejected(web_env):
    _, db = web_env
    repo = WebLinkRepository(db)
    c = repo.create_code_for_telegram(1, ttl_seconds=60)["code"]
    import sqlite3

    with sqlite3.connect(str(db)) as conn:
        conn.execute("UPDATE web_link_codes SET expires_at='2000-01-01T00:00:00+00:00' WHERE code=?", (c,))
    assert repo.consume_code(c) is None


def test_web_command_generates_code(web_env):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from kamudan.handlers.web_link_handler import web_command

    _, db = web_env
    msg = SimpleNamespace(reply_text=AsyncMock())
    upd = SimpleNamespace(
        effective_user=SimpleNamespace(id=888, username="u", first_name="F", last_name=None),
        effective_message=msg,
    )
    asyncio.run(web_command(upd, SimpleNamespace(args=[]), db_path=db))
    assert msg.reply_text.await_count == 1
    text = msg.reply_text.call_args.args[0]
    import re

    code = re.search(r"<code>(\d{6})</code>", text).group(1)
    assert WebLinkRepository(db).consume_code(code) == 888


def test_detail_prioritizes_matched_and_focused_position(web_env):
    client, db = web_env
    repo = JobRepository(db)
    multi_job = Job(
        source_job_id="kk-multi",
        title="ÇOK POZİSYONLU TEKNİKER İLANI",
        institution="GELİR İDARESİ BAŞKANLIĞI",
        source_hash="kk-multi",
        raw_data=json.dumps({"source": "kariyer_kapisi"}),
        application_start=TODAY.isoformat(),
        application_end=FUTURE,
    )
    pos_unmatched = _pos("SÖZLEŞMELİ TEKNİKER (ELEKTRİK)", "kk-multi:elektrik", ["3290"])
    pos_matched = _pos("SÖZLEŞMELİ TEKNİKER (BİLGİSAYAR)", "kk-multi:bilgisayar", ["3249"])
    saved_job, _ = repo.upsert_job(multi_job, [pos_unmatched, pos_matched])
    jid = saved_job.id

    # Guest evaluate puts matched position first even though unmatched was inserted first
    guest_res = client.post(f"/api/jobs/{jid}/evaluate", json=GUEST).json()
    assert [p["action_key"] for p in guest_res["positions"]] == [
        "kk-multi:bilgisayar",
        "kk-multi:elektrik",
    ]
    assert guest_res["positions"][0]["status"] == "matched"

    # ?pos=<clicked> puts clicked position first with is_focused=True
    focused_res = client.post(f"/api/jobs/{jid}/evaluate?pos=kk-multi:elektrik", json=GUEST).json()
    assert [p["action_key"] for p in focused_res["positions"]] == [
        "kk-multi:elektrik",
        "kk-multi:bilgisayar",
    ]
    assert focused_res["positions"][0]["is_focused"] is True
    assert focused_res["positions"][1]["is_focused"] is False

    # Authenticated GET /api/jobs/{id} & HTML /ilan/{id} also prioritize matched first
    uid = 777009
    UserRepository(db).get_or_create_user(uid)
    code = WebLinkRepository(db).create_code_for_telegram(uid)["code"]
    client.post(
        "/api/auth/telegram/verify",
        json={"code": code, "import_guest_profile": True, "guest_profile": GUEST},
    )

    api_res = client.get(f"/api/jobs/{jid}").json()
    assert [p["action_key"] for p in api_res["positions"]] == [
        "kk-multi:bilgisayar",
        "kk-multi:elektrik",
    ]
    page_html = client.get(f"/ilan/{jid}").text
    assert page_html.index("SÖZLEŞMELİ TEKNİKER (BİLGİSAYAR)") < page_html.index(
        "SÖZLEŞMELİ TEKNİKER (ELEKTRİK)"
    )


def test_critical_warnings_formatted_without_list_brackets(web_env):
    client, db = web_env
    repo = JobRepository(db)
    pos = _pos("TEKNİKER TEST UYARI", "kk-warn:p1", ["3249"])
    pos.general_conditions = json.dumps(
        {
            "uncontrolled_conditions": [
                "35 yaşını doldurmamış olmak",
                "MEB onaylı bilgisayar sertifikası",
            ]
        },
        ensure_ascii=False,
    )
    saved_job, _ = repo.upsert_job(
        Job(
            source_job_id="kk-warn",
            title="TEKNİKER TEST UYARI İLANI",
            institution="ÖRNEK KURUM",
            source_hash="kk-warn",
            raw_data=json.dumps({"source": "kariyer_kapisi"}),
            application_start=TODAY.isoformat(),
            application_end=FUTURE,
        ),
        [pos],
    )
    jid = saved_job.id

    detail_json = client.get(f"/api/jobs/{jid}").json()
    assert detail_json["positions"][0]["critical_warnings_text"] == "Yaş · Belge/Sertifika"

    home_html = client.get("/").text
    assert "Yaş · Belge/Sertifika" in home_html
    assert "['Yaş']" not in home_html
    assert "['Belge/Sertifika']" not in home_html

    detail_html = client.get(f"/ilan/{jid}").text
    assert "Yaş · Belge/Sertifika" in detail_html
    assert "['Yaş']" not in detail_html


def test_city_popover_for_multicity_non_nationwide_jobs(web_env):
    client, db = web_env
    repo = JobRepository(db)

    pos_multi = _pos("TEKNİKER ÇOK İLLİ", "kk-cities:multi", ["3249"])
    pos_multi.city = "ANKARA, İSTANBUL, İZMİR, BURSA"
    pos_tr = _pos("MEMUR TÜRKİYE GENELİ", "kk-cities:tr", ["3249"])
    pos_tr.city = "Türkiye Geneli"

    repo.upsert_job(
        Job(
            source_job_id="kk-cities",
            title="ÇOK İLLİ VE TÜRKİYE GENELİ TESTİ",
            institution="TEST KURUMU",
            source_hash="kk-cities",
            raw_data=json.dumps({"source": "kariyer_kapisi"}),
            application_start=TODAY.isoformat(),
            application_end=FUTURE,
        ),
        [pos_multi, pos_tr],
    )

    items = client.get("/api/jobs?tab=all&q=TEST").json()["items"]
    by_ak = {it["action_key"]: it for it in items}

    m = by_ak["kk-cities:multi"]
    assert m["city_has_more"] is True
    assert m["city_list"] == ["ANKARA", "İSTANBUL", "İZMİR", "BURSA"]
    assert m["city_compact"] == "ANKARA, İSTANBUL (+2 il)"

    tr = by_ak["kk-cities:tr"]
    assert tr["city_has_more"] is False
    assert tr["city_list"] == []

    home_html = client.get("/").text
    assert 'class="city-trigger"' in home_html
    assert "İlan İlleri (4)" in home_html
    assert "ANKARA, İSTANBUL, İZMİR, BURSA" in home_html


def test_upcoming_start_badge_and_countdown(web_env):
    client, db = web_env
    repo = JobRepository(db)

    future_start = (TODAY + datetime.timedelta(days=5)).isoformat() + "T09:00:00"
    future_end = (TODAY + datetime.timedelta(days=12)).isoformat() + "T17:00:00"

    up_job, _ = repo.upsert_job(
        Job(
            source_job_id="kk-upcoming",
            title="YAKINDA BAŞLAYACAK İLAN",
            institution="HSK TEST",
            source_hash="kk-upcoming",
            raw_data=json.dumps({"source": "kariyer_kapisi"}),
            application_start=future_start,
            application_end=future_end,
        ),
        [_pos("VHKİ", "kk-upcoming:p1", ["3249"])],
    )

    items = client.get("/api/jobs?tab=all&q=HSK%20TEST").json()["items"]
    assert len(items) == 1
    assert items[0]["is_upcoming"] is True
    assert items[0]["start_badge_text"].startswith("Başlangıç: ")
    assert "5 gün sonra başlıyor" in items[0]["start_detail_text"]

    # Today-start job from web_env must NOT be marked upcoming
    kk1_items = client.get("/api/jobs?tab=all&q=TARIM").json()["items"]
    assert kk1_items[0]["is_upcoming"] is False

    home_html = client.get("/").text
    assert "Başvurular Henüz Başlamadı" in home_html
    assert items[0]["start_badge_text"] in home_html

    detail_html = client.get(f"/ilan/{up_job.id}").text
    assert "Henüz Başlamadı" in detail_html
    assert "5 gün sonra başlıyor" in detail_html

    # /kurum & /ozet parity
    kurum_html = client.get("/kurum/HSK%20TEST").text
    assert items[0]["start_badge_text"] in kurum_html
    assert "Başvurular Henüz Başlamadı" in kurum_html
    ozet_html = client.get("/ozet").text
    assert items[0]["start_badge_text"] in ozet_html

    # /takvim parity (save position as authenticated user)
    uid = 777012
    UserRepository(db).get_or_create_user(uid)
    code = WebLinkRepository(db).create_code_for_telegram(uid)["code"]
    client.post("/api/auth/telegram/verify", json={"code": code})
    client.post("/api/positions/kk-upcoming:p1/action", json={"action": "save"})
    takvim_html = client.get("/takvim").text
    assert items[0]["start_badge_text"] in takvim_html
    assert "Başvurular Henüz Başlamadı" in takvim_html


def test_interactive_monthly_calendar_on_takvim(web_env):
    client, db = web_env
    uid = 777022
    UserRepository(db).get_or_create_user(uid)
    code = WebLinkRepository(db).create_code_for_telegram(uid)["code"]
    client.post(
        "/api/auth/telegram/verify",
        json={"code": code, "import_guest_profile": True, "guest_profile": GUEST},
    )
    client.post("/api/positions/kk-1:p1/action", json={"action": "save"})

    html = client.get("/takvim").text
    assert 'id="kamudan-calendar-root"' in html
    assert "/static/js/calendar.js" in html
    assert "SERVER_TRACKED_ITEMS" in html
    assert "SERVER_MATCHED_ITEMS" in html
    assert TODAY.isoformat() in html
    assert SOON in html
    assert 'data-trk-ak="kk-1:p1"' in html

    js_res = client.get("/static/js/calendar.js")
    assert js_res.status_code == 200
    assert "KamudanCalendar" in js_res.text
