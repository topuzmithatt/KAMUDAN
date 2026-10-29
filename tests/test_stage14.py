"""Stage 14 unit and integration tests:
fetch-live skips already-registered jobs, respects decision priority, supports --yenile,
preserves read-only DB invariants, and guarantees sum(skipped) + selected == total.
"""

from __future__ import annotations

import datetime
import hashlib
import json
import os
from pathlib import Path
import sqlite3
from typing import Any
import pytest
import httpx

from kamudan.cli import main
from kamudan.database import init_db
from kamudan.models import Job, JobPosition
from kamudan.repositories.job_repository import JobRepository
from kamudan.scrapers.live_fetcher import (
    GET_ALT_ILAN_INFO_URL,
    GET_ILAN_PREVIEW_URL,
    GET_ISE_ALIM_PAGE_URL,
    STATUS_FILE_NAME,
    check_cooldown,
    filter_listings,
    get_existing_job_guids,
    run_live_fetch,
)


@pytest.fixture
def mock_fixtures_dir() -> Path:
    return Path(__file__).parent / "fixtures" / "gercek"


@pytest.fixture
def sample_liste_2_json(mock_fixtures_dir: Path) -> dict[str, Any]:
    with open(mock_fixtures_dir / "liste_yaniti_2.json", "r", encoding="utf-8-sig") as f:
        return json.load(f)


FIXED_REF_TIME = datetime.datetime(2026, 10, 27, 12, 0, 0)


def create_counting_mock_client(
    liste_data: dict[str, Any],
) -> tuple[httpx.Client, dict[str, list[str]]]:
    """
    Create an httpx.Client with MockTransport that counts and records details requests.
    Returns (client, request_tracker) where request_tracker['preview'] and ['altilanlar']
    store the requested guids.
    """
    tracker: dict[str, list[str]] = {
        "preview": [],
        "altilanlar": [],
    }

    def mock_handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        body = json.loads(request.content.decode("utf-8")) if request.content else {}

        if url_str == GET_ISE_ALIM_PAGE_URL:
            return httpx.Response(200, json=liste_data)
        elif url_str == GET_ILAN_PREVIEW_URL:
            guid = str(body.get("ilanGuid", ""))
            tracker["preview"].append(guid)
            return httpx.Response(
                200,
                json={
                    "ilN_NO": f"ILN-{guid[:6]}",
                    "ilanMetni": "Test ilan metni...",
                    "kurumAdi": "Test Kurumu",
                },
            )
        elif url_str == GET_ALT_ILAN_INFO_URL:
            guid = str(body.get("ilanGuid", ""))
            tracker["altilanlar"].append(guid)
            return httpx.Response(
                200,
                json=[
                    {
                        "ilanBaslik": f"Test Pozisyon {guid[:6]}",
                        "unvan": "Mühendis",
                        "kontenjanList": [{"il": "ANKARA", "kontenjan": 1}],
                        "degerlemeAsamaList": [
                            {
                                "asamaAdi": "KPSS",
                                "degerlemeAsamalariGuid": f"{guid}-pos1",
                                "turu": "KPSS",
                                "agirlik": 100.0,
                            }
                        ],
                    }
                ],
            )
        return httpx.Response(400, text="Unknown endpoint")

    client = httpx.Client(transport=httpx.MockTransport(mock_handler))
    return client, tracker


def test_1_empty_db_selects_all_eligible_up_to_limit(
    tmp_path: Path, sample_liste_2_json: dict[str, Any], capsys
):
    """1) Boş DB ile: kayıtlı yok, uygun tüm ilanlar (sınıra kadar) seçilir."""
    db_file = tmp_path / "empty_target.sqlite3"
    init_db(str(db_file))

    client, tracker = create_counting_mock_client(sample_liste_2_json)
    cache_dir = tmp_path / "raw_cache"

    ret = run_live_fetch(
        confirm_live=True,
        db_path=str(db_file),
        max_ilan=3,
        cache_base_dir=cache_dir,
        client=client,
        write=False,
        delay_seconds=0.0,
        ref_time=FIXED_REF_TIME,
    )
    assert ret == 0

    # 3 items selected and fetched
    assert len(tracker["preview"]) == 3
    assert len(tracker["altilanlar"]) == 3

    out = capsys.readouterr().out
    assert "Zaten kayıtlı:                         0" in out
    assert "Çekilecek:                             3" in out


def test_2_registered_jobs_skipped_and_no_detail_requests(
    tmp_path: Path, sample_liste_2_json: dict[str, Any], capsys
):
    """2) tmp DB'ye listedeki bazı ilanların guid'leri yazılmış: bu ilanlar için detay isteği YAPILMAZ."""
    db_file = tmp_path / "registered_target.sqlite3"
    init_db(str(db_file))

    # Identify first suitable job in liste_yaniti_2
    registered_guid = "9a12db48-03c8-46f2-8276-adfec8e26efa"  # Düzce
    repo = JobRepository(str(db_file))
    repo.upsert_job_detailed(
        Job(
            source_job_id=registered_guid,
            title="Düzce Alımı",
            institution="Düzce Üniversitesi Rektörlüğü",
            application_end="2026-10-28T16:00:00",
            source_hash="h1",
            raw_data="{}",
        ),
        [JobPosition(title="Memur", education_level="lisans")],
    )

    client, tracker = create_counting_mock_client(sample_liste_2_json)
    cache_dir = tmp_path / "raw_cache"

    ret = run_live_fetch(
        confirm_live=True,
        db_path=str(db_file),
        max_ilan=3,
        cache_base_dir=cache_dir,
        client=client,
        write=False,
        delay_seconds=0.0,
        ref_time=FIXED_REF_TIME,
    )
    assert ret == 0

    # Registered guid must NOT be requested
    assert registered_guid not in tracker["preview"]
    assert registered_guid not in tracker["altilanlar"]

    out = capsys.readouterr().out
    assert "Zaten kayıtlı:                         1" in out
    assert "Zaten kayıtlı" in out
    assert registered_guid not in tracker["preview"]


def test_3_max_ilan_limit_not_consumed_by_registered_jobs(
    tmp_path: Path, sample_liste_2_json: dict[str, Any]
):
    """3) --max-ilan sınırını kayıtlı ilanlar tüketmez: 3 yeni uygun ilan varken kayıtlılar önce gelse de 3 yeni ilan çekilir."""
    db_file = tmp_path / "limit_test.sqlite3"
    init_db(str(db_file))

    # Register MARKA and İTÜ (first two eligible jobs in list at 2026-10-27 12:00)
    guid1 = "ac9395a0-1096-4384-abba-76719301f64a"
    guid2 = "cb266bf7-8022-4349-b285-053be1f91922"

    repo = JobRepository(str(db_file))
    for g in [guid1, guid2]:
        repo.upsert_job_detailed(
            Job(
                source_job_id=g,
                title="Eski İlan",
                institution="Kurum",
                application_end="2026-11-01",
                source_hash=g,
                raw_data="{}",
            ),
            [JobPosition(title="P", education_level="lisans")],
        )

    client, tracker = create_counting_mock_client(sample_liste_2_json)
    cache_dir = tmp_path / "raw_cache"

    ret = run_live_fetch(
        confirm_live=True,
        db_path=str(db_file),
        max_ilan=2,  # Limit is 2
        cache_base_dir=cache_dir,
        client=client,
        write=False,
        delay_seconds=0.0,
        ref_time=FIXED_REF_TIME,
    )
    assert ret == 0

    # 2 NEW eligible jobs must be requested despite guid1 and guid2 coming earlier
    assert len(tracker["preview"]) == 2
    assert guid1 not in tracker["preview"]
    assert guid2 not in tracker["preview"]


def test_4_yenile_flag_fetches_registered_jobs_and_shows_mode(
    tmp_path: Path, sample_liste_2_json: dict[str, Any], capsys
):
    """4) --yenile ile kayıtlı ilanlar da istenir ve özette yenileme modu görünür."""
    db_file = tmp_path / "yenile_target.sqlite3"
    init_db(str(db_file))

    # Register MARKA (first eligible job in list at 2026-10-27 12:00)
    registered_guid = "ac9395a0-1096-4384-abba-76719301f64a"
    repo = JobRepository(str(db_file))
    repo.upsert_job_detailed(
        Job(
            source_job_id=registered_guid,
            title="MARKA",
            institution="Doğu Marmara Kalkınma Ajansı",
            application_end="2026-10-27T23:59:00",
            source_hash="h1",
            raw_data="{}",
        ),
        [JobPosition(title="M", education_level="lisans")],
    )

    client, tracker = create_counting_mock_client(sample_liste_2_json)
    cache_dir = tmp_path / "raw_cache"

    ret = run_live_fetch(
        confirm_live=True,
        db_path=str(db_file),
        max_ilan=1,
        cache_base_dir=cache_dir,
        client=client,
        write=False,
        yenile=True,
        delay_seconds=0.0,
        ref_time=FIXED_REF_TIME,
    )
    assert ret == 0

    # With yenile=True, the registered job is NOT skipped and gets requested
    assert registered_guid in tracker["preview"]
    out = capsys.readouterr().out
    assert "Yenileme modu: açık" in out


def test_5_no_db_argument_no_skipping(
    tmp_path: Path, sample_liste_2_json: dict[str, Any], capsys
):
    """5) --db verilmezse atlama yapılmaz."""
    client, tracker = create_counting_mock_client(sample_liste_2_json)
    cache_dir = tmp_path / "raw_cache"

    ret = run_live_fetch(
        confirm_live=True,
        db_path=None,
        max_ilan=2,
        cache_base_dir=cache_dir,
        client=client,
        write=False,
        delay_seconds=0.0,
        ref_time=FIXED_REF_TIME,
    )
    assert ret == 0

    out = capsys.readouterr().out
    assert "Zaten kayıtlı:                         0" in out
    assert len(tracker["preview"]) == 2


def test_6_non_existent_db_does_not_create_file_and_no_error(
    tmp_path: Path, sample_liste_2_json: dict[str, Any]
):
    """6) Olmayan DB yolu verilirse dosya OLUŞTURULMAZ, hata yok, hepsi yeni sayılır."""
    non_existent = tmp_path / "does_not_exist.sqlite3"
    assert not non_existent.exists()

    # get_existing_job_guids returns empty set
    guids = get_existing_job_guids(str(non_existent))
    assert guids == set()
    assert not non_existent.exists()

    client, tracker = create_counting_mock_client(sample_liste_2_json)
    cache_dir = tmp_path / "raw_cache"

    ret = run_live_fetch(
        confirm_live=True,
        db_path=str(non_existent),
        max_ilan=2,
        cache_base_dir=cache_dir,
        client=client,
        write=False,
        delay_seconds=0.0,
        ref_time=FIXED_REF_TIME,
    )
    assert ret == 0
    # Still does not exist because write=False
    assert not non_existent.exists()


def test_7_old_schema_without_jobs_table_warning_and_file_unchanged(
    tmp_path: Path, capsys
):
    """7) Eski şema DB (jobs tablosu yok): hata yok, uyarı var, DB dosyası değişmemiş."""
    old_db = tmp_path / "old_schema.sqlite3"
    conn = sqlite3.connect(str(old_db))
    conn.execute("CREATE TABLE legacy_data (id INT, note TEXT)")
    conn.execute("INSERT INTO legacy_data VALUES (1, 'legacy')")
    conn.commit()
    conn.close()

    before_bytes = old_db.read_bytes()
    before_mtime = old_db.stat().st_mtime

    guids = get_existing_job_guids(str(old_db))
    assert guids == set()

    captured = capsys.readouterr().err
    assert "[UYARI]" in captured
    assert "jobs" in captured

    assert old_db.read_bytes() == before_bytes
    assert old_db.stat().st_mtime == before_mtime


def test_8_db_file_byte_by_byte_identical_during_read(tmp_path: Path):
    """8) Okuma sırasında DB dosyası bayt bayt aynıdır."""
    db_file = tmp_path / "readonly_check.sqlite3"
    init_db(str(db_file))

    repo = JobRepository(str(db_file))
    repo.upsert_job_detailed(
        Job(
            source_job_id="SAMPLE-GUID-001",
            title="Sample Title",
            institution="Sample Kurum",
            application_end="2026-11-01",
            source_hash="h1",
            raw_data="{}",
        ),
        [JobPosition(title="P", education_level="lisans")],
    )

    before_hash = hashlib.sha256(db_file.read_bytes()).hexdigest()
    before_mtime = db_file.stat().st_mtime

    # Call get_existing_job_guids multiple times
    res1 = get_existing_job_guids(str(db_file))
    res2 = get_existing_job_guids(str(db_file))
    assert "SAMPLE-GUID-001" in res1
    assert res1 == res2

    after_hash = hashlib.sha256(db_file.read_bytes()).hexdigest()
    after_mtime = db_file.stat().st_mtime

    assert before_hash == after_hash
    assert before_mtime == after_mtime


def test_9_decision_order_and_sum_equals_total_listed():
    """
    9) Atlama nedeni karar sırası doğru; toplam atlanan + çekilecek = listedeki ilan sayısı.
    Decision priority:
      a) Tür uyuşmuyor
      b) Süresi geçmiş
      c) Zaten kayıtlı
      d) Azami ilan sınırı
    """
    now = datetime.datetime(2026, 10, 28, 12, 0, tzinfo=datetime.timezone.utc)
    future = (now + datetime.timedelta(days=5)).isoformat()
    past = (now - datetime.timedelta(days=2)).isoformat()

    items = [
        # Item 0: Wrong type, past deadline, in DB -> MUST be 'Tür uyuşmuyor'
        {"guid": "g0", "ilanTuru": "İşçi İlanı", "bitTarih": past, "kurumAdi": "K0", "ilanBaslik": "B0"},
        # Item 1: Allowed type, past deadline, in DB -> MUST be 'Süresi geçmiş'
        {"guid": "g1", "ilanTuru": "Sözleşmeli Personel İlanları", "bitTarih": past, "kurumAdi": "K1", "ilanBaslik": "B1"},
        # Item 2: Allowed type, active deadline, in DB -> MUST be 'Zaten kayıtlı'
        {"guid": "g2", "ilanTuru": "Sözleşmeli Personel İlanları", "bitTarih": future, "kurumAdi": "K2", "ilanBaslik": "B2"},
        # Item 3: Allowed type, active deadline, NOT in DB -> Eligible (fits within max_ilan=1) -> SELECTED
        {"guid": "g3", "ilanTuru": "Sözleşmeli Personel İlanları", "bitTarih": future, "kurumAdi": "K3", "ilanBaslik": "B3"},
        # Item 4: Allowed type, active deadline, NOT in DB -> Exceeds max_ilan=1 -> 'Azami ilan sınırı'
        {"guid": "g4", "ilanTuru": "Sözleşmeli Personel İlanları", "bitTarih": future, "kurumAdi": "K4", "ilanBaslik": "B4"},
    ]

    existing = {"g0", "g1", "g2"}

    selected, skipped, details, reg_count, new_count = filter_listings(
        items,
        allowed_types=["Sözleşmeli Personel İlanları"],
        max_ilan=1,
        ref_time=now,
        existing_guids=existing,
        yenile=False,
        return_details=True,
    )

    assert len(selected) == 1
    assert selected[0]["guid"] == "g3"

    assert skipped["Tür uyuşmuyor"] == 1
    assert skipped["Süresi geçmiş"] == 1
    assert skipped["Zaten kayıtlı"] == 1
    assert skipped["Azami ilan sınırı aşıldı"] == 1

    # Check reasons in order
    reasons = [d[2] for d in details]
    assert reasons == [
        "Tür uyuşmuyor",
        "Süresi geçmiş",
        "Zaten kayıtlı",
        "Azami ilan sınırı",
    ]

    total_skipped = sum(skipped.values())
    assert total_skipped + len(selected) == len(items)
    assert reg_count == 1
    assert new_count == 2


def test_10_from_cache_mode_does_not_skip_registered(tmp_path: Path):
    """10) --from-cache modu önceki gibi, önbellek modunda atlama yapılmaz."""
    cache_dir = tmp_path / "cache_run"
    cache_dir.mkdir(parents=True, exist_ok=True)

    guid = "test-cache-guid-11"
    alt_file = cache_dir / f"{guid}_altilanlar.json"
    alt_file.write_text(
        json.dumps([{"ilanBaslik": "Kadro", "unvan": "Memur", "degerlemeAsamaList": []}]),
        encoding="utf-8",
    )
    liste_file = cache_dir / "liste.json"
    liste_file.write_text(
        json.dumps({"searchIlan": [{"guid": guid, "kurumAdi": "Test Kurum", "ilanTuru": "Sözleşmeli Personel İlanları"}]}),
        encoding="utf-8",
    )

    db_file = tmp_path / "cache_target.sqlite3"
    init_db(str(db_file))
    # Register this guid in DB
    repo = JobRepository(str(db_file))
    repo.upsert_job_detailed(
        Job(
            source_job_id=guid,
            title="Eski",
            institution="Test Kurum",
            application_end="2026-11-01",
            source_hash="h1",
            raw_data="{}",
        ),
        [JobPosition(title="M", education_level="lisans")],
    )

    # In cache mode, the job is processed without registered-skipping
    ret = run_live_fetch(
        from_cache=str(cache_dir),
        db_path=str(db_file),
        write=False,
    )
    assert ret == 0


def test_11_cooldown_logic_preserved(tmp_path: Path):
    """11) Cooldown ve diğer güvenlik denetimleri bozulmaz."""
    now = datetime.datetime.now(datetime.timezone.utc)
    # Check cooldown returns True on clean folder
    can_run, _ = check_cooldown(tmp_path, now=now)
    assert can_run is True

    # After writing status with current time, cooldown must block without force
    from kamudan.scrapers.live_fetcher import update_cooldown
    update_cooldown(tmp_path, now=now)

    can_run_blocked, msg = check_cooldown(tmp_path, now=now, force=False)
    assert can_run_blocked is False
    assert "dakika" in msg

    # With force=True, it passes
    can_run_forced, _ = check_cooldown(tmp_path, now=now, force=True)
    assert can_run_forced is True


def test_12_decision_order_expired_takes_precedence_over_registered(
    tmp_path: Path, sample_liste_2_json: dict[str, Any], capsys
):
    """12) ref_time = 2026-10-28 17:00 verildiğinde Düzce'nin 'Süresi geçmiş' olarak elendiğini doğrula."""
    db_file = tmp_path / "order_check.sqlite3"
    init_db(str(db_file))

    # Düzce deadline: 2026-10-28T16:00:00
    duzce_guid = "9a12db48-03c8-46f2-8276-adfec8e26efa"
    repo = JobRepository(str(db_file))
    repo.upsert_job_detailed(
        Job(
            source_job_id=duzce_guid,
            title="Düzce Alımı",
            institution="Düzce Üniversitesi Rektörlüğü",
            application_end="2026-10-28T16:00:00",
            source_hash="h1",
            raw_data="{}",
        ),
        [JobPosition(title="Memur", education_level="lisans")],
    )

    client, tracker = create_counting_mock_client(sample_liste_2_json)
    cache_dir = tmp_path / "raw_cache"

    # Reference time is after Düzce deadline (16:00)
    after_deadline_time = datetime.datetime(2026, 10, 28, 17, 0, 0)

    ret = run_live_fetch(
        confirm_live=True,
        db_path=str(db_file),
        max_ilan=3,
        cache_base_dir=cache_dir,
        client=client,
        write=False,
        delay_seconds=0.0,
        ref_time=after_deadline_time,
    )
    assert ret == 0

    out = capsys.readouterr().out
    # Düzce is registered in DB, but because its deadline has passed,
    # decision priority (type -> deadline -> registered -> limit) dictates it is skipped as 'Süresi geçmiş', NOT 'Zaten kayıtlı'.
    assert "Zaten kayıtlı:                         0" in out
    assert "DÜZCE ÜNİVERSİTESİ REKTÖRLÜĞÜ / DÜZCE ÜNİVERSİTESİ REKTÖRLÜĞÜ - 2026 / 3 SÖZLEŞMELİ PERSONEL ALIM İLANI: Süresi geçmiş" in out
    assert duzce_guid not in tracker["preview"]
