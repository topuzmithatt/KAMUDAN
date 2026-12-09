"""Tests for Engelli/Eski Hükümlü special quota filters (Web + Telegram + Matching) and scanned PDF OCR."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

from kamudan.database import init_db
from kamudan.matching import MatchingEngine, extract_special_quota_requirement
from kamudan.models import (
    Job,
    JobPosition,
    MatchingStatus,
    Profile,
    Qualification,
    UserCity,
    UserKPSS,
    UserProgram,
    UserQualificationCode,
)
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.repositories.user_repository import UserRepository
from kamudan.repositories.web_link_repository import WebLinkRepository
from kamudan.scrapers.pdf_extractor import extract_pdf_text
from kamudan.scrapers.text_parser import PositionTextParser
from kamudan.web.app import create_app


def test_extract_special_quota_requirement_positive_and_boilerplate():
    # Positive: title-based
    assert extract_special_quota_requirement("Proses İşçisi (Engelli)", "Lise mezunu") == (True, False)
    assert extract_special_quota_requirement("Proses İşçisi (Eski Hükümlü)", "Lise mezunu") == (False, True)
    assert extract_special_quota_requirement("Memur (EKPSS)", "Lisans mezunu") == (True, False)
    assert extract_special_quota_requirement("Sürekli İşçi (TMY)", "Lise") == (False, True)

    # Positive: body-based explicit quota
    assert extract_special_quota_requirement(
        "Sürekli İşçi", "En az %40 engelli sağlık kurulu raporuna sahip engelli statüsünde personel alınacaktır."
    ) == (True, False)
    assert extract_special_quota_requirement(
        "Sürekli İşçi", "Eski hükümlü veya TMY belgesi bulunan adaylar başvurabilir."
    ) == (False, True)

    # Negative: 657 DMK & exam accommodation & degree-name false-positive traps
    assert extract_special_quota_requirement(
        "Akreditasyon Uzman Yardımcısı",
        "f) Engelli personel istihdamına ilişkin hükümler saklı kalmak kaydıyla görevini devamlı yapmaya engel akıl hastalığı bulunmamak.",
    ) == (False, False)
    assert extract_special_quota_requirement(
        "40 Devlet Gelir Uzman Yardımcısı",
        "Adaylar sağlık durumlarına uygun olarak Engelli Salonu'nda sınava alınacaktır.",
    ) == (False, False)
    assert extract_special_quota_requirement(
        "1 Zabıta Memuru",
        "Engellilerde beden eğitimi ve spor öğretmenliği, spor yöneticiliği programlarından mezun olmak.",
    ) == (False, False)


def test_matching_engine_special_quotas_default_false_blocks_unmatched():
    engine = MatchingEngine()
    pos_engelli = JobPosition(
        source_position_id="eti:eng",
        title="Proses İşçisi (Engelli)",
        advertisement_title="7 ENGELLİ VE 6 ESKİ HÜKÜMLÜ İŞÇİ ALACAK",
        education_level="ortaogretim",
        kpss_required=False,
        city="BALIKESİR",
        general_conditions=json.dumps({"raw_cleaned_text": "Proses İşçisi (Engelli)\nLise ve Dengi Okul Mezunu"}),
        is_education_unresolved=True,
    )
    pos_hukumlu = JobPosition(
        source_position_id="eti:huk",
        title="Proses İşçisi (Eski Hükümlü)",
        advertisement_title="7 ENGELLİ VE 6 ESKİ HÜKÜMLÜ İŞÇİ ALACAK",
        education_level="ortaogretim",
        kpss_required=False,
        city="BALIKESİR",
        general_conditions=json.dumps({"raw_cleaned_text": "Proses İşçisi (Eski Hükümlü)\nLise ve Dengi Okul Mezunu"}),
        is_education_unresolved=True,
    )

    # Default user (is_disabled=False, is_ex_convict=False)
    default_prof = Profile(
        user_id=1,
        education_level="lisans",
        allow_general=True,
        cities=[UserCity(user_id=1, city_name="BALIKESİR", is_all=True)],
    )
    res_eng = engine.match(default_prof, pos_engelli)
    res_huk = engine.match(default_prof, pos_hukumlu)
    assert res_eng.status == MatchingStatus.UYUMSUZ
    assert "disabled_quota" in res_eng.conflicted_fields
    assert res_eng.near_miss_reasons == []
    assert "engelli kontenjanı" in res_eng.explanation.lower()

    assert res_huk.status == MatchingStatus.UYUMSUZ
    assert "ex_convict_quota" in res_huk.conflicted_fields
    assert res_huk.near_miss_reasons == []
    assert "eski hükümlü" in res_huk.explanation.lower()

    # Disabled user sees Engelli (no longer blocked by disabled_quota), still blocks Eski Hükümlü
    disabled_prof = Profile(
        user_id=2,
        education_level="ortaogretim",
        high_school_type="duz",
        allow_general=True,
        cities=[UserCity(user_id=2, city_name="BALIKESİR", is_all=True)],
        is_disabled=True,
        is_ex_convict=False,
    )
    res_eng_ok = engine.match(disabled_prof, pos_engelli)
    assert "disabled_quota" in res_eng_ok.matched_fields
    assert "disabled_quota" not in res_eng_ok.conflicted_fields
    assert res_eng_ok.status != MatchingStatus.UYUMSUZ

    res_huk_still_blocked = engine.match(disabled_prof, pos_hukumlu)
    assert res_huk_still_blocked.status == MatchingStatus.UYUMSUZ


def test_user_repository_and_web_profile_special_quotas_roundtrip(tmp_path: Path):
    db = tmp_path / "quota_web.sqlite3"
    init_db(db)
    QualificationRepository(db).add_qualifications(
        [
            Qualification(
                level="ortaogretim",
                code="2001",
                education_condition_raw="Ortaöğretim kurumlarının herhangi bir alanından mezun olmak.",
                program_names_derived=["Ortaöğretim (Genel)"],
            )
        ],
        "t-q",
    )

    future = (datetime.date.today() + datetime.timedelta(days=10)).isoformat()
    job_repo = JobRepository(db)
    job_repo.upsert_job(
        Job(
            source_job_id="sbb:ETI1",
            title="7 ENGELLİ VE 6 ESKİ HÜKÜMLÜ İŞÇİ ALACAK",
            institution="ETİ MADEN İŞLETMELERİ GENEL MÜDÜRLÜĞÜ",
            source_hash="eti1",
            raw_data=json.dumps({"source": "sbb_kamuilan"}),
            application_end=future,
            link="https://kamuilan.sbb.gov.tr/ilanDetay.aspx?kod=ETI1",
        ),
        [
            JobPosition(
                title="Proses İşçisi (Engelli)",
                source_position_id="sbb:ETI1:p0",
                education_level="ortaogretim",
                kpss_required=False,
                city="BALIKESİR",
                quota=4,
                is_education_unresolved=True,
            ),
            JobPosition(
                title="Proses İşçisi (Eski Hükümlü)",
                source_position_id="sbb:ETI1:p1",
                education_level="ortaogretim",
                kpss_required=False,
                city="BALIKESİR",
                quota=3,
                is_education_unresolved=True,
            ),
        ],
    )

    uid = 999333
    u_repo = UserRepository(db)
    u_repo.get_or_create_user(uid, username="qtest", first_name="Q")
    u_repo.save_profile(
        Profile(
            user_id=uid,
            education_level="lisans",
            allow_general=True,
            cities=[UserCity(user_id=uid, city_name="ANKARA", is_all=True)],
            is_disabled=True,
            is_ex_convict=False,
        )
    )
    loaded = u_repo.get_profile(uid)
    assert loaded is not None
    assert loaded.is_disabled is True
    assert loaded.is_ex_convict is False

    app = create_app(db_path=db, cache_root=tmp_path / "raw_cache")
    client = TestClient(app)

    # Guest evaluation with defaults (is_disabled=False, is_ex_convict=False): 0 uncertain, 2 unmatched!
    res_def = client.post(
        "/api/jobs/evaluate",
        json={"profile": {"education_level": "lisans", "all_cities": True}, "tab": "uncertain"},
    )
    assert res_def.status_code == 200
    assert res_def.json()["counts"]["uncertain"] == 0
    assert res_def.json()["counts"]["unmatched"] == 2

    # Link Telegram user & verify /profil and PUT /api/profile
    code = WebLinkRepository(db).create_code_for_telegram(uid)["code"]
    client.post("/api/auth/telegram/verify", json={"code": code})

    profil_html = client.get("/profil").text
    assert 'id="prof-disabled"' in profil_html
    assert 'id="prof-ex-convict"' in profil_html

    put_res = client.put(
        "/api/profile",
        json={"education_level": "ortaogretim", "high_school_type": "duz", "all_cities": True, "is_disabled": True, "is_ex_convict": True},
    )
    assert put_res.status_code == 200
    prof_json = put_res.json()["profile"]
    assert prof_json["is_disabled"] is True
    assert prof_json["is_ex_convict"] is True
    reloaded = u_repo.get_profile(uid)
    assert reloaded is not None and reloaded.is_disabled is True and reloaded.is_ex_convict is True


def test_pdf_extractor_ocr_fallback_and_kpss_merged_subline():
    # Create a tiny valid blank PDF (contains no selectable text)
    import io
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(width=200, height=200)
    buf = io.BytesIO()
    writer.write(buf)
    blank_pdf_bytes = buf.getvalue()

    # 1. With OCR disabled or empty OCR -> remains scanned/empty safely
    res_no_ocr = extract_pdf_text(blank_pdf_bytes, enable_ocr=False)
    assert res_no_ocr.is_scanned_or_empty is True
    assert res_no_ocr.ocr_used is False

    with patch("kamudan.scrapers.pdf_ocr.ocr_pdf_bytes", return_value=("", None)):
        res_empty_ocr = extract_pdf_text(blank_pdf_bytes, enable_ocr=True)
        assert res_empty_ocr.is_scanned_or_empty is True
        assert res_empty_ocr.ocr_used is False

    # 2. When OCR recovers meaningful Turkish advertisement text -> ocr_used=True, is_scanned_or_empty=False
    sample_ocr = (
        "BOZKÖY BELEDİYE BAŞKANLIĞINA ZABITA MEMURU ALIM İLANI\n"
        "Lisans düzeyinde eğitim veren spor yöneticiliği programından mezun olmak.\n"
        "KPSS Puan Türü Puanı\n"
        "P3\n"
        "65\n"
        "2026 yılı KPSS puanı esas alınacaktır.\n"
    )
    with patch("kamudan.scrapers.pdf_ocr.ocr_pdf_bytes", return_value=(sample_ocr, "mock_ocr")):
        res_ocr = extract_pdf_text(blank_pdf_bytes, enable_ocr=True)
        assert res_ocr.is_scanned_or_empty is False
        assert res_ocr.ocr_used is True
        assert "65" in res_ocr.text
        assert "P3" in res_ocr.text

    # 3. Verify PositionTextParser extracts KPSS type P3 and score 65.0 from merged vertical OCR table
    parser = PositionTextParser()
    parsed = parser.parse({"unvan": "Zabıta Memuru", "ilanMetni": sample_ocr, "ilAdi": "NİĞDE", "kontenjan": 1})
    assert parsed.kpss_type == "P3"
    assert parsed.kpss_min_score == 65.0
    assert parsed.kpss_year == 2026


def test_makine_compound_overlap_and_pilot_license_matching(tmp_path: Path):
    engine = MatchingEngine()

    # 1. Bilgisayar Programcılığı (3249) vs TEKNİKER (MAKİNE) (3359, 3366 with "bilgisayar destekli makine")
    pos_makine = JobPosition(
        source_position_id="dkmp:makine",
        title="TEKNİKER",
        advertisement_title="TEKNİKER (MAKİNE)",
        education_level="onlisans",
        qualification_codes=["3359", "3366"],
        education_condition_tree={
            "node_type": "ANY_OF",
            "programs": ["makine", "iş makineleri", "bilgisayar destekli makine"],
        },
        kpss_required=True,
        kpss_year=2026,
        kpss_type="P93",
        kpss_min_score=70.0,
        city="KARS",
        is_education_unresolved=False,
    )
    prof_comp = Profile(
        user_id=11,
        education_level="onlisans",
        allow_general=True,
        programs=[UserProgram(user_id=11, program_name="Bilgisayar Programcılığı")],
        qualification_codes=[
            UserQualificationCode(user_id=11, code="3001", source_type="general_2001_3001_4001"),
            UserQualificationCode(user_id=11, code="3249", source_type="program"),
        ],
        kpss_records=[UserKPSS(user_id=11, kpss_year=2026, kpss_type="P93", kpss_score=82.54)],
        cities=[UserCity(user_id=11, city_name="ANKARA", is_all=True)],
    )
    res_mak = engine.match(prof_comp, pos_makine)
    assert res_mak.status == MatchingStatus.UYUMSUZ

    # 2. EGM SÖZLEŞMELİ PİLOT (UÇAK) -> UYUMSUZ for non-pilot, NOT blocked for Pilotaj
    pos_pilot = JobPosition(
        source_position_id="egm:pilot",
        title="PİLOT",
        advertisement_title="SÖZLEŞMELİ PİLOT (UÇAK) ALIM İLANI",
        education_level=None,
        kpss_required=False,
        city="ANKARA",
        general_conditions=json.dumps(
            {
                "raw_cleaned_text": "Sözleşmeli Uçak Pilotu\na. Pilotluk lisansına sahip olmak,\nb. Minimum 2000 saat uçak uçuşu bulunmak."
            }
        ),
    )
    res_nonpilot = engine.match(prof_comp, pos_pilot)
    assert res_nonpilot.status == MatchingStatus.UYUMSUZ
    assert "pilot_license" in res_nonpilot.conflicted_fields
    assert res_nonpilot.near_miss_reasons == []

    prof_pilot = Profile(
        user_id=12,
        education_level="lisans",
        allow_general=True,
        programs=[UserProgram(user_id=12, program_name="Pilotaj")],
        cities=[UserCity(user_id=12, city_name="ANKARA", is_all=True)],
    )
    res_pilot = engine.match(prof_pilot, pos_pilot)
    assert "pilot_license" in res_pilot.matched_fields
    assert "pilot_license" not in res_pilot.conflicted_fields

    # 3. Built-in Kariyer Kapısı viewer renders BBCode and keeps both IlanDetay & UyeIlanDetay links
    db = tmp_path / "kk_view.sqlite3"
    init_db(db)
    repo = JobRepository(db)
    future = (datetime.date.today() + datetime.timedelta(days=5)).isoformat()
    kk_job, _ = repo.upsert_job(
        Job(
            source_job_id="guid-kk-view-1",
            title="TARIM - SÖZLEŞMELİ PERSONEL",
            institution="TARIM VE ORMAN BAKANLIĞI",
            source_hash="kkv1",
            raw_data=json.dumps(
                {
                    "source": "kariyer_kapisi",
                    "preview": {"ilanMetni": "[b]Başvuru Koşulları[/b][br]Detaylı resmi ilan metni burada."},
                }
            ),
            application_end=future,
            link="https://www.turkiye.gov.tr/tarim",
            ilan_no="ILN00002949",
            edevlet_url="https://www.turkiye.gov.tr/tarim",
        ),
        [pos_makine],
    )
    app = create_app(db_path=db, cache_root=tmp_path / "raw_cache")
    client = TestClient(app)
    r = client.get(f"/view/{kk_job.id}")
    assert r.status_code == 200
    assert "<strong>Başvuru Koşulları</strong>" in r.text
    assert "Detaylı resmi ilan metni burada." in r.text
    assert "IlanDetay?i=guid-kk-view-1" in r.text
    assert "UyeIlanDetay?i=guid-kk-view-1" in r.text
    assert client.get(f"/pdf/{kk_job.id}.pdf").status_code == 404
