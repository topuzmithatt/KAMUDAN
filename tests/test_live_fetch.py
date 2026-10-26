"""Unit and integration tests for fetch-live command with MockTransport (zero network calls)."""

from __future__ import annotations

import datetime
import json
from pathlib import Path
from typing import Any
import pytest
import httpx

from kamudan.cli import main
from kamudan.config import KAMUDAN_DB
from kamudan.database import init_db
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.scrapers.live_fetcher import (
    LiveFetcher,
    FatalLiveFetchError,
    NonFatalJobError,
    clean_job_type,
    is_deadline_active,
    check_cooldown,
    update_cooldown,
    filter_listings,
    run_live_fetch,
    GET_ISE_ALIM_PAGE_URL,
    GET_ILAN_PREVIEW_URL,
    GET_ALT_ILAN_INFO_URL,
    STATUS_FILE_NAME,
)
from kamudan.services.qualification_service import QualificationService


@pytest.fixture
def mock_fixtures_dir() -> Path:
    return Path(__file__).parent / "fixtures" / "gercek"


@pytest.fixture
def sample_list_json(mock_fixtures_dir: Path) -> dict[str, Any]:
    with open(mock_fixtures_dir / "liste_yaniti.json", "r", encoding="utf-8-sig") as f:
        return json.load(f)


@pytest.fixture
def sample_preview_json(mock_fixtures_dir: Path) -> dict[str, Any]:
    with open(mock_fixtures_dir / "onizleme_duzce.json", "r", encoding="utf-8-sig") as f:
        return json.load(f)


@pytest.fixture
def sample_altilanlar_json(mock_fixtures_dir: Path) -> list[dict[str, Any]]:
    with open(mock_fixtures_dir / "altilanlar_duzce.json", "r", encoding="utf-8-sig") as f:
        return json.load(f)


def test_clean_job_type():
    assert clean_job_type("Sözleşmeli Personel İlanları, ") == "Sözleşmeli Personel İlanları"
    assert clean_job_type(" A Grubu Memur (Kariyer Meslek) ,  ") == "A Grubu Memur (Kariyer Meslek)"
    assert clean_job_type(None) == ""
    assert clean_job_type("") == ""


def test_is_deadline_active():
    future = (datetime.datetime.now() + datetime.timedelta(days=2)).isoformat()
    past = (datetime.datetime.now() - datetime.timedelta(days=2)).isoformat()
    assert is_deadline_active(future) is True
    assert is_deadline_active(past) is False
    assert is_deadline_active(None) is True


def test_filter_listings():
    items = [
        {
            "guid": "g1",
            "ilanTuru": "Sözleşmeli Personel İlanları, ",
            "bitTarih": (datetime.datetime.now() + datetime.timedelta(days=5)).isoformat(),
        },
        {
            "guid": "g2",
            "ilanTuru": "İşçi İlanı",  # Not in allowed
            "bitTarih": (datetime.datetime.now() + datetime.timedelta(days=5)).isoformat(),
        },
        {
            "guid": "g3",
            "ilanTuru": "B Grubu Memur",
            "bitTarih": (datetime.datetime.now() - datetime.timedelta(days=1)).isoformat(),  # Past
        },
        {
            "guid": "g4",
            "ilanTuru": "A Grubu Memur (Kariyer Meslek)",
            "bitTarih": (datetime.datetime.now() + datetime.timedelta(days=10)).isoformat(),
        },
    ]

    selected, skipped = filter_listings(
        items,
        allowed_types=["Sözleşmeli Personel İlanları", "A Grubu Memur (Kariyer Meslek)", "B Grubu Memur"],
        max_ilan=1,
    )
    assert len(selected) == 1
    assert selected[0]["guid"] == "g1"
    assert skipped["Tür uyuşmuyor"] == 1  # g2
    assert skipped["Süresi geçmiş"] == 1  # g3
    assert skipped["Azami ilan sınırı aşıldı"] == 1  # g4


def test_cooldown_logic(tmp_path: Path):
    now = datetime.datetime.now(datetime.timezone.utc)
    # 1. No status file
    can_run, _ = check_cooldown(tmp_path, now=now)
    assert can_run is True

    # 2. Update status file to now
    update_cooldown(tmp_path, now=now)

    # 3. Check immediately without force
    can_run, msg = check_cooldown(tmp_path, force=False, now=now)
    assert can_run is False
    assert "dakika" in msg
    assert "beklenmeli" in msg

    # 4. Check with force
    can_run, _ = check_cooldown(tmp_path, force=True, now=now)
    assert can_run is True

    # 5. Check 31 minutes later
    future = now + datetime.timedelta(minutes=31)
    can_run, _ = check_cooldown(tmp_path, force=False, now=future)
    assert can_run is True


def test_fetch_live_without_confirm_live_makes_zero_network_calls(capsys):
    ret = main(["fetch-live"])
    assert ret == 0
    captured = capsys.readouterr()
    assert "Kuru Çalışma" in captured.out
    assert "'--confirm-live' bayrağı belirtilmediği için hiçbir ağ çağrısı yapılmadı" in captured.out
    assert "GetIseAlimPage" in captured.out


def test_fetch_live_max_ilan_bounds(capsys):
    ret_high = main(["fetch-live", "--confirm-live", "--max-ilan", "11"])
    assert ret_high == 1
    err_high = capsys.readouterr().err
    assert "en fazla 10 olabilir" in err_high

    ret_low = main(["fetch-live", "--confirm-live", "--max-ilan", "0"])
    assert ret_low == 1
    err_low = capsys.readouterr().err
    assert "en az 1 olmalıdır" in err_low


def test_fetch_live_rejects_production_db(capsys):
    ret = main(["fetch-live", "--confirm-live", "--write", "--db", str(Path(KAMUDAN_DB).resolve())])
    assert ret == 1
    err = capsys.readouterr().err
    assert "Üretim veritabanı koruması devrede" in err


def test_mock_transport_request_delay(monkeypatch):
    sleep_calls: list[float] = []
    monkeypatch.setattr("time.sleep", lambda s: sleep_calls.append(s))

    current_time = [1000.0]
    monkeypatch.setattr("time.time", lambda: current_time[0])

    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"searchIlan": []})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    fetcher = LiveFetcher(client=client, delay_seconds=3.0)

    # First request
    fetcher.fetch_listings()
    assert len(sleep_calls) == 0

    # Advance time by 1.0 second (less than 3.0 delay)
    current_time[0] += 1.0

    # Second request should trigger sleep of (3.0 - 1.0) = 2.0s
    fetcher.fetch_listings()
    assert len(sleep_calls) == 1
    assert pytest.approx(sleep_calls[0], 0.01) == 2.0


def test_mock_transport_fatal_http_errors():
    for status in (403, 429, 500, 502, 503):
        def handler(request: httpx.Request) -> httpx.Response:
            return httpx.Response(status, text="Server error")

        client = httpx.Client(transport=httpx.MockTransport(handler))
        fetcher = LiveFetcher(client=client, delay_seconds=0.0)

        with pytest.raises(FatalLiveFetchError) as exc_info:
            fetcher.fetch_listings()
        assert str(status) in str(exc_info.value)


def test_mock_transport_404_and_invalid_json():
    # 404 error
    def handler_404(request: httpx.Request) -> httpx.Response:
        return httpx.Response(404, text="Not found")

    fetcher_404 = LiveFetcher(client=httpx.Client(transport=httpx.MockTransport(handler_404)), delay_seconds=0.0)
    with pytest.raises(NonFatalJobError) as exc_info:
        fetcher_404.fetch_preview("some-guid")
    assert "404" in str(exc_info.value)

    # Empty JSON
    def handler_empty(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="[]")

    fetcher_empty = LiveFetcher(client=httpx.Client(transport=httpx.MockTransport(handler_empty)), delay_seconds=0.0)
    with pytest.raises(NonFatalJobError) as exc_info:
        fetcher_empty.fetch_preview("some-guid")
    assert "Boş JSON" in str(exc_info.value)


def test_live_fetch_workflow_with_mock_transport(
    tmp_path: Path,
    sample_preview_json: dict[str, Any],
    sample_altilanlar_json: list[dict[str, Any]],
    capsys,
):
    target_guid = "9a12db48-4cb1-447d-8153-62ef4fef3bcf"
    duzce_item = {
        "guid": target_guid,
        "kurumAdi": "DÜZCE ÜNİVERSİTESİ REKTÖRLÜĞÜ",
        "birimAdi": "PERSONEL DAİRE BAŞKANLIĞI",
        "ilanBaslik": "DÜZCE ÜNİVERSİTESİ REKTÖRLÜĞÜ - 2026 / 3 SÖZLEŞMELİ PERSONEL ALIM İLANI",
        "ilanTuru": "Sözleşmeli Personel İlanları, ",
        "basTarih": "2026-10-14T08:30:00",
        "bitTarih": (datetime.datetime.now() + datetime.timedelta(days=10)).isoformat(),
        "basvuruLinki": "",
    }
    mock_list_payload = {"searchIlan": [duzce_item]}

    def mock_handler(request: httpx.Request) -> httpx.Response:
        url_str = str(request.url)
        body = json.loads(request.content.decode("utf-8"))

        # Verify User-Agent
        assert request.headers.get("User-Agent") == "KAMUDAN-personal/0.1 (kisisel kullanim, manuel calistirma)"

        if url_str == GET_ISE_ALIM_PAGE_URL:
            return httpx.Response(200, json=mock_list_payload)
        elif url_str == GET_ILAN_PREVIEW_URL:
            if body.get("ilanGuid") == target_guid:
                return httpx.Response(200, json=sample_preview_json)
            return httpx.Response(404, text="Not found")
        elif url_str == GET_ALT_ILAN_INFO_URL:
            if body.get("ilanGuid") == target_guid:
                return httpx.Response(200, json=sample_altilanlar_json)
            return httpx.Response(404, text="Not found")
        return httpx.Response(400, text="Unknown endpoint")

    mock_client = httpx.Client(transport=httpx.MockTransport(mock_handler))
    cache_dir = tmp_path / "raw_cache"

    ret = run_live_fetch(
        confirm_live=True,
        max_ilan=1,
        cache_base_dir=cache_dir,
        client=mock_client,
        write=False,
    )
    assert ret == 0

    # Verify cache files were created
    session_dirs = [d for d in cache_dir.iterdir() if d.is_dir()]
    assert len(session_dirs) == 1
    session_dir = session_dirs[0]

    assert (session_dir / "liste.json").exists()
    assert (session_dir / f"{target_guid}_onizleme.json").exists()
    assert (session_dir / f"{target_guid}_altilanlar.json").exists()
    assert (cache_dir / STATUS_FILE_NAME).exists()

    captured = capsys.readouterr().out
    assert "CANLI ÇEKME / İŞLEME ÖZETİ" in captured
    assert "Toplam Listelenen İlan" in captured
    assert "Ayrıştırılan Toplam Pozisyon" in captured


def test_from_cache_offline_and_upsert_pipeline(
    tmp_path: Path,
    sample_preview_json: dict[str, Any],
    sample_altilanlar_json: list[dict[str, Any]],
    capsys,
):
    target_guid = "9a12db48-4cb1-447d-8153-62ef4fef3bcf"
    duzce_item = {
        "guid": target_guid,
        "kurumAdi": "DÜZCE ÜNİVERSİTESİ REKTÖRLÜĞÜ",
        "birimAdi": "PERSONEL DAİRE BAŞKANLIĞI",
        "ilanBaslik": "DÜZCE ÜNİVERSİTESİ REKTÖRLÜĞÜ - 2026 / 3 SÖZLEŞMELİ PERSONEL ALIM İLANI",
        "ilanTuru": "Sözleşmeli Personel İlanları, ",
        "basTarih": "2026-10-14T08:30:00",
        "bitTarih": (datetime.datetime.now() + datetime.timedelta(days=10)).isoformat(),
        "basvuruLinki": "",
    }
    mock_list_payload = {"searchIlan": [duzce_item]}

    cache_dir = tmp_path / "test_session_cache"
    cache_dir.mkdir(parents=True)

    with open(cache_dir / "liste.json", "w", encoding="utf-8") as f:
        json.dump(mock_list_payload, f, ensure_ascii=False)
    with open(cache_dir / f"{target_guid}_onizleme.json", "w", encoding="utf-8") as f:
        json.dump(sample_preview_json, f, ensure_ascii=False)
    with open(cache_dir / f"{target_guid}_altilanlar.json", "w", encoding="utf-8") as f:
        json.dump(sample_altilanlar_json, f, ensure_ascii=False)

    test_db = tmp_path / "offline_test.sqlite3"

    # 1. First run with --write: should create
    ret1 = main([
        "fetch-live",
        "--from-cache",
        str(cache_dir),
        "--max-ilan",
        "1",
        "--write",
        "--db",
        str(test_db),
    ])
    assert ret1 == 0
    out1 = capsys.readouterr().out
    assert "[oluşturuldu]" in out1
    assert "DÜZCE ÜNİVERSİTESİ" in out1

    # Verify database contents
    j_repo = JobRepository(str(test_db))
    job = j_repo.get_job_by_source_id(target_guid)
    assert job is not None
    assert job.ilan_no == "ILN00002935"
    assert job.edevlet_url == "https://www.turkiye.gov.tr/duzce-universitesi-kariyer-kapisi-kamu-ise-alim"
    assert len(job.positions) == 18
    assert j_repo.count_positions() == 18

    # 2. Second run with same data: should report unchanged
    ret2 = main([
        "fetch-live",
        "--from-cache",
        str(cache_dir),
        "--max-ilan",
        "1",
        "--write",
        "--db",
        str(test_db),
    ])
    assert ret2 == 0
    out2 = capsys.readouterr().out
    assert "[değişiklik yok]" in out2

    # 3. Third run with updated preview: should report updated
    modified_preview = dict(sample_preview_json)
    modified_preview["eDevletServisURL"] = "https://www.turkiye.gov.tr/duzce-universitesi-guncel"
    with open(cache_dir / f"{target_guid}_onizleme.json", "w", encoding="utf-8") as f:
        json.dump(modified_preview, f, ensure_ascii=False)

    ret3 = main([
        "fetch-live",
        "--from-cache",
        str(cache_dir),
        "--max-ilan",
        "1",
        "--write",
        "--db",
        str(test_db),
    ])
    assert ret3 == 0
    out3 = capsys.readouterr().out
    assert "[güncellendi" in out3
    assert "edevlet_url" in out3
