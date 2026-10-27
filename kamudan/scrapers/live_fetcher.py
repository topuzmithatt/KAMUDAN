"""Live fetching service for Kariyer Kapısı public API with safe defaults, rate limiting, and caching."""

from __future__ import annotations

import datetime
import json
import logging
from pathlib import Path
import sys
import time
from typing import Any, Sequence

import httpx

from kamudan.config import DATA_DIR, KAMUDAN_DB
from kamudan.database import init_db
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository
from kamudan.scrapers.kariyer_kapisi_adapter import KariyerKapisiAdapter, to_iso_date
from kamudan.services.qualification_service import QualificationService

logger = logging.getLogger(__name__)

API_BASE_URL = "https://api.kariyerkapisi.gov.tr/api"
GET_ISE_ALIM_PAGE_URL = f"{API_BASE_URL}/ilan/GetIseAlimPage"
GET_ILAN_PREVIEW_URL = f"{API_BASE_URL}/ilan/GetIlanPreviewPublic"
GET_ALT_ILAN_INFO_URL = f"{API_BASE_URL}/altilan/GetAltIlanInfoByIlanIdPublic"

USER_AGENT = "KAMUDAN-personal/0.1 (kisisel kullanim, manuel calistirma)"
REQUEST_TIMEOUT = 20.0
REQUEST_DELAY = 3.0
COOLDOWN_MINUTES = 30
STATUS_FILE_NAME = "status.json"

DEFAULT_ALLOWED_TYPES = [
    "Sözleşmeli Personel İlanları",
    "A Grubu Memur (Kariyer Meslek)",
    "B Grubu Memur",
]


class FatalLiveFetchError(Exception):
    """Raised when server returns 403, 429, or 5xx, or when network connection fails."""
    pass


class NonFatalJobError(Exception):
    """Raised when an individual job returns 404 or corrupted data."""
    pass


def clean_job_type(raw_type: str | None) -> str:
    """Trim trailing commas, whitespace, and normalize."""
    if not raw_type:
        return ""
    return str(raw_type).rstrip(", ").strip()


def is_deadline_active(bit_tarih_str: str | None, now: datetime.datetime | None = None) -> bool:
    """Check if job application deadline has not passed."""
    if not bit_tarih_str:
        return True
    iso_str = to_iso_date(bit_tarih_str)
    if not iso_str:
        return True
    ref = now or datetime.datetime.now()
    try:
        dt = datetime.datetime.fromisoformat(iso_str)
        if dt.tzinfo is not None and ref.tzinfo is None:
            ref = ref.astimezone(dt.tzinfo)
        elif dt.tzinfo is None and ref.tzinfo is not None:
            dt = dt.astimezone(ref.tzinfo)
        return dt >= ref
    except (ValueError, TypeError):
        # Bilinçli: Ayrıştırılamayan tarih formatında aktif kabul et
        return True


def check_cooldown(
    cache_dir: Path,
    force: bool = False,
    now: datetime.datetime | None = None,
) -> tuple[bool, str]:
    """
    Check if at least 30 minutes have elapsed since the last successful live fetch.
    Returns (can_run: bool, message: str).
    """
    status_file = cache_dir / STATUS_FILE_NAME
    if not status_file.exists():
        return True, "Önceki canlı çekim kaydı yok."

    try:
        with open(status_file, "r", encoding="utf-8") as f:
            data = json.load(f)
        last_str = data.get("last_successful_fetch")
        if not last_str:
            return True, "Önceki başarılı çekim zamanı boş."

        last_dt = datetime.datetime.fromisoformat(last_str)
        ref = now or datetime.datetime.now(datetime.timezone.utc)
        if last_dt.tzinfo is None and ref.tzinfo is not None:
            last_dt = last_dt.replace(tzinfo=datetime.timezone.utc)
        elif last_dt.tzinfo is not None and ref.tzinfo is None:
            ref = ref.replace(tzinfo=datetime.timezone.utc)

        elapsed_seconds = (ref - last_dt).total_seconds()
        cooldown_seconds = COOLDOWN_MINUTES * 60
        if elapsed_seconds < cooldown_seconds:
            minutes_passed = int(elapsed_seconds // 60)
            if not force:
                msg = (
                    f"Son başarılı canlı çekimden bu yana henüz {minutes_passed} dakika geçti "
                    f"(en az 30 dakika beklenmeli, Son çekim: {last_str}). "
                    "Lütfen bekleyin veya zorlamak için --force bayrağını kullanın."
                )
                return False, msg
            else:
                return True, f"--force kullanıldı ({minutes_passed} dk önce çekilmişti)."
        return True, "Bekleme süresi dolmuş."
    except (json.JSONDecodeError, OSError, ValueError) as exc:
        # Bilinçli: Bozuk/okunamayan durum dosyasında çekime izin verilir
        return True, f"Durum dosyası okunamadı ({type(exc).__name__}), devam ediliyor."


def update_cooldown(cache_dir: Path, now: datetime.datetime | None = None) -> None:
    """Record current timestamp as last successful fetch."""
    status_file = cache_dir / STATUS_FILE_NAME
    ref = now or datetime.datetime.now(datetime.timezone.utc)
    cache_dir.mkdir(parents=True, exist_ok=True)
    with open(status_file, "w", encoding="utf-8") as f:
        json.dump({"last_successful_fetch": ref.isoformat()}, f, indent=2, ensure_ascii=False)


class LiveFetcher:
    """Sequential HTTP client for Kariyer Kapısı public API with polite rate limiting."""

    def __init__(
        self,
        client: httpx.Client | None = None,
        cache_dir: Path | None = None,
        delay_seconds: float = REQUEST_DELAY,
        timeout_seconds: float = REQUEST_TIMEOUT,
        user_agent: str = USER_AGENT,
    ) -> None:
        self.cache_dir = cache_dir or (DATA_DIR / "raw_cache")
        self.delay_seconds = delay_seconds
        self.timeout_seconds = timeout_seconds
        self.user_agent = user_agent
        self._external_client = client is not None
        self.client = client or httpx.Client(
            timeout=timeout_seconds,
            headers={"User-Agent": user_agent, "Content-Type": "application/json"},
        )
        self._last_request_time: float | None = None

    def close(self) -> None:
        if not self._external_client:
            self.client.close()

    def _sleep_delay(self) -> None:
        if self._last_request_time is not None and self.delay_seconds > 0:
            elapsed = time.time() - self._last_request_time
            if elapsed < self.delay_seconds:
                sleep_needed = self.delay_seconds - elapsed
                time.sleep(sleep_needed)

    def _post_json(self, url: str, payload: dict[str, Any]) -> Any:
        self._sleep_delay()
        t0 = time.time()
        headers = {"User-Agent": self.user_agent, "Content-Type": "application/json"}
        try:
            resp = self.client.post(url, json=payload, headers=headers)
        except httpx.RequestError as exc:
            raise FatalLiveFetchError(f"Ağ bağlantı hatası ({url}): {exc}") from exc
        finally:
            self._last_request_time = time.time()

        elapsed = time.time() - t0
        byte_len = len(resp.content)
        # Log strictly status, duration, bytes — never the payload/body
        logger.info(
            "HTTP POST %s -> %d (%d bayt, %.2f sn)",
            url,
            resp.status_code,
            byte_len,
            elapsed,
        )

        if resp.status_code in (403, 429) or resp.status_code >= 500:
            raise FatalLiveFetchError(
                f"Kritik HTTP {resp.status_code} ({resp.reason_phrase}) yanıtı alındı: {url}"
            )

        if resp.status_code == 404:
            raise NonFatalJobError(f"HTTP 404 (Bulunamadı): {url}")

        if resp.status_code != 200:
            raise NonFatalJobError(f"HTTP {resp.status_code} beklenmeyen durum: {url}")

        try:
            data = resp.json()
            if data is None or (isinstance(data, (dict, list)) and len(data) == 0):
                raise NonFatalJobError(f"Boş JSON yanıtı: {url}")
            return data
        except (json.JSONDecodeError, ValueError) as exc:
            raise NonFatalJobError(f"Geçersiz JSON yanıtı: {type(exc).__name__}") from exc

    def fetch_listings(self) -> dict[str, Any]:
        """Fetch primary recruitment listings page."""
        payload = {"krM_ID": 0, "searchText": "", "il": "0", "ilanTuru": "0"}
        return self._post_json(GET_ISE_ALIM_PAGE_URL, payload)

    def fetch_preview(self, guid: str) -> dict[str, Any]:
        """Fetch advertisement public preview."""
        payload = {"ilanGuid": guid}
        return self._post_json(GET_ILAN_PREVIEW_URL, payload)

    def fetch_subpositions(self, guid: str) -> list[dict[str, Any]] | dict[str, Any]:
        """Fetch sub-positions and quota list for advertisement."""
        payload = {"ilanGuid": guid}
        return self._post_json(GET_ALT_ILAN_INFO_URL, payload)


def print_dry_run_info(max_ilan: int, ilan_turleri: list[str]) -> None:
    """Print informative explanation when --confirm-live is not provided."""
    print("=== KAMUDAN Canlı Çekme (fetch-live) - Kuru Çalışma ===")
    print("BİLGİ: '--confirm-live' bayrağı belirtilmediği için hiçbir ağ çağrısı yapılmadı.\n")
    print("Bu komut, Kariyer Kapısı herkese açık API uç noktalarından canlı veri çekmek için tasarlanmıştır:")
    print(f"  1. Arama Listesi: {GET_ISE_ALIM_PAGE_URL}")
    print(f"  2. İlan Önizleme: {GET_ILAN_PREVIEW_URL}")
    print(f"  3. Alt İlanlar:   {GET_ALT_ILAN_INFO_URL}\n")
    print("Güvenlik, Nezaket ve Hız Sınırları:")
    print("  - İstekler ardışık olarak ve aralarında en az 3 saniye beklenerek yapılır.")
    print(f"  - Bir çalıştırmada en fazla {max_ilan} ilan detaylandırılır (üst sınır: 10).")
    print(f"  - Filtrelenen ilan türleri: {', '.join(ilan_turleri)}")
    print("  - Yalnızca son başvuru tarihi geçmemiş ilanlar seçilir.")
    print("  - Son başarılı canlı çekimden sonra en az 30 dakika beklenir (aşmak için: --force).")
    print("  - Yanıt gövdeleri loglanmaz; yalnızca durum kodu, süre ve bayt sayısı kaydedilir.")
    print("  - Ham yanıtlar data/raw_cache/<YYYYMMDD-HHMMSS>/ altına kaydedilir.")
    print("  - Veritabanına yazmak için --write ve --db <test_db_yolu> gereklidir (üretim DB kabul edilmez).\n")
    print("Canlı çekmeyi başlatmak için lütfen komuta '--confirm-live' bayrağını ekleyin:")
    print("  python -m kamudan.cli fetch-live --confirm-live\n")
    print("Önbellekten çevrimdışı çalıştırmak için:")
    print("  python -m kamudan.cli fetch-live --from-cache <klasör_yolu>")


def print_summary_table(
    total_listed: int,
    selected_count: int,
    skipped_counts: dict[str, int],
    total_positions: int,
    unresolved_positions: int,
    errors: list[tuple[str, str]],
    is_cache: bool = False,
    cached_total: int | None = None,
    unresolved_level: int = 0,
    unresolved_program: int = 0,
) -> None:
    """Display final summary table of the fetch-live run."""
    print("\n" + "=" * 55)
    print("           CANLI ÇEKME / İŞLEME ÖZETİ")
    print("=" * 55)
    if is_cache:
        c_tot = cached_total if cached_total is not None else selected_count
        print(f"Toplam Listelenen İlan:                {total_listed}")
        print(f"Önbellekte Bulunan İlan:               {c_tot}")
        print(f"İşlenen İlan:                          {selected_count}")
        print(f"Özet: Önbellekte {c_tot} ilan, {selected_count} işlendi")
    else:
        print(f"Toplam Listelenen İlan:                {total_listed}")
        print(f"Detayı Çekilen / Seçilen İlan:         {selected_count}")

    total_skipped = sum(skipped_counts.values())
    print(f"Atlanan İlan Sayısı:                   {total_skipped}")
    for reason, count in skipped_counts.items():
        if count > 0:
            print(f"  - {reason}: {count}")

    print("-" * 55)
    print(f"Ayrıştırılan Toplam Pozisyon:          {total_positions}")
    print(f"  - Düzey Belirlenemeyen:              {unresolved_level}")
    print(f"  - Program Listesi Çözülemeyen (Düzey Belirli): {unresolved_program}")
    print(f"Öğrenim Koşulu Çözülemeyen (UNRESOLVED): {unresolved_positions}")
    print("-" * 55)

    if errors:
        print("Hata Oluşan İlanlar:")
        for guid, err in errors:
            print(f"  - [{guid}]: {err}")
    else:
        print("Hata Oluşan İlanlar:                   Yok (Tüm işlemler başarılı)")
    print("=" * 55)


def filter_listings(
    listings: list[dict[str, Any]],
    allowed_types: list[str],
    max_ilan: int,
    ref_time: datetime.datetime | None = None,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Filter searchIlan items by type, active deadline, and max_ilan limit."""
    selected: list[dict[str, Any]] = []
    skipped: dict[str, int] = {
        "Tür uyuşmuyor": 0,
        "Süresi geçmiş": 0,
        "Azami ilan sınırı aşıldı": 0,
    }

    allowed_types_clean = {clean_job_type(t) for t in allowed_types}

    for item in listings:
        c_type = clean_job_type(item.get("ilanTuru"))
        if c_type not in allowed_types_clean:
            skipped["Tür uyuşmuyor"] += 1
            continue

        if not is_deadline_active(item.get("bitTarih"), now=ref_time):
            skipped["Süresi geçmiş"] += 1
            continue

        if len(selected) >= max_ilan:
            skipped["Azami ilan sınırı aşıldı"] += 1
            continue

        selected.append(item)

    return selected, skipped


def process_jobs_pipeline(
    jobs_data: list[tuple[dict[str, Any], list[dict[str, Any]] | dict[str, Any], dict[str, Any] | None]],
    write: bool = False,
    db_path: str | None = None,
) -> tuple[int, int, int, int]:
    """Adapt parsed jobs, write to database if requested, and count positions."""
    total_positions = 0
    unresolved_level = 0
    unresolved_program = 0

    q_repo = QualificationRepository(db_path) if (write and db_path) else QualificationRepository()
    adapter = KariyerKapisiAdapter(qualification_repo=q_repo)

    if write:
        target_path = Path(db_path).resolve() # type: ignore
        target_path.parent.mkdir(parents=True, exist_ok=True)
        init_db(str(target_path))
        if q_repo.count() == 0:
            svc = QualificationService(repo=q_repo)
            svc.import_all()
        j_repo = JobRepository(str(target_path))
    else:
        j_repo = None

    from kamudan.cli import _format_position_summary, _format_upsert_status

    for list_item, pos_data, preview_data in jobs_data:
        guid = str(list_item.get("guid") or "KK-LIVE").strip()
        job, positions = adapter.adapt_real_job(
            list_item=list_item,
            positions_data=pos_data,
            preview_data=preview_data,
            fallback_job_id=guid,
        )

        total_positions += len(positions)
        for p in positions:
            is_unres = p.is_education_unresolved or (
                p.education_condition_tree and p.education_condition_tree.get("node_type") == "UNRESOLVED"
            )
            if is_unres:
                if not p.education_level:
                    unresolved_level += 1
                else:
                    unresolved_program += 1

        if write and j_repo is not None:
            res = j_repo.upsert_job_detailed(job, positions)
            saved = res.job
            print(f"\n[{_format_upsert_status(res)}] {len(positions)} pozisyon '{db_path}' veritabanında işlendi.")
            print(f"  - İlan ID:      {saved.source_job_id} (DB ID: {saved.id})")
            print(f"  - Kurum:        {saved.institution}")
            print(f"  - Başlık:       {saved.title}")
            print(f"  - Son Başvuru:  {saved.application_end or 'belirtilmemiş'}")
            print(f"  - {_format_position_summary(res)}")
        else:
            print(f"\n[DRY-RUN] İlan ayrıştırıldı: {job.title}")
            print(f"  - İlan ID:      {job.source_job_id}")
            print(f"  - Kurum:        {job.institution}")
            print(f"  - Pozisyonlar:  {len(positions)} adet")
            print(f"  - Son Başvuru:  {job.application_end or 'belirtilmemiş'}")

    unresolved_positions = unresolved_level + unresolved_program
    return total_positions, unresolved_positions, unresolved_level, unresolved_program


def run_live_fetch(
    confirm_live: bool = False,
    from_cache: str | None = None,
    max_ilan: int | None = None,
    ilan_turleri: list[str] | None = None,
    force: bool = False,
    write: bool = False,
    db_path: str | None = None,
    cache_base_dir: Path | None = None,
    client: httpx.Client | None = None,
) -> int:
    """Execute live fetch or from-cache processing with complete error handling and safeguards."""
    cache_root = cache_base_dir or (DATA_DIR / "raw_cache")
    effective_types = ilan_turleri or DEFAULT_ALLOWED_TYPES

    # Validate production DB write protection
    if write:
        if not db_path:
            print("HATA: --write bayrağı kullanıldığında --db <yol> parametresi zorunludur.", file=sys.stderr)
            return 1
        target_path = Path(db_path).resolve()
        configured_prod = Path(KAMUDAN_DB).resolve()
        if target_path == configured_prod:
            print(
                f"HATA: Belirtilen hedef veritabanı yolu ({target_path}), sistemde ayarlı KAMUDAN_DB ({configured_prod}) ile aynıdır!\n"
                "Üretim veritabanı koruması devrede: Ayarlı üretim veritabanına doğrudan canlı veri aktarılamaz.\n"
                "Lütfen yalnızca farklı bir veritabanı dosyası belirtin (örn: --db data/test_live.sqlite3).",
                file=sys.stderr,
            )
            return 1

    # 1. Mode: --from-cache
    if from_cache:
        if max_ilan is not None and max_ilan < 1:
            print(f"HATA: --max-ilan değeri en az 1 olmalıdır (verilen: {max_ilan}).", file=sys.stderr)
            return 1
        return run_from_cache(
            cache_folder=from_cache,
            write=write,
            db_path=db_path,
            max_ilan=max_ilan,
            ilan_turleri=effective_types,
        )

    effective_max = max_ilan if max_ilan is not None else 3

    # Validate max_ilan for live mode
    if effective_max > 10:
        print(f"HATA: --max-ilan değeri en fazla 10 olabilir (verilen: {effective_max}).", file=sys.stderr)
        return 1
    if effective_max < 1:
        print(f"HATA: --max-ilan değeri en az 1 olmalıdır (verilen: {effective_max}).", file=sys.stderr)
        return 1

    # 2. Mode: Dry-run check without --confirm-live
    if not confirm_live:
        print_dry_run_info(effective_max, effective_types)
        return 0

    # 3. Check cooldown
    can_run, msg = check_cooldown(cache_root, force=force)
    if not can_run:
        print(f"HATA: {msg}", file=sys.stderr)
        return 1

    # Create timestamped session cache folder
    now_ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    session_dir = cache_root / now_ts
    session_dir.mkdir(parents=True, exist_ok=True)

    fetcher = LiveFetcher(client=client, cache_dir=cache_root)
    errors: list[tuple[str, str]] = []
    jobs_data: list[tuple[dict[str, Any], Any, Any]] = []

    try:
        print(f"Kariyer Kapısı arama listesi çekiliyor ({GET_ISE_ALIM_PAGE_URL})...")
        list_raw = fetcher.fetch_listings()
        with open(session_dir / "liste.json", "w", encoding="utf-8") as f:
            json.dump(list_raw, f, ensure_ascii=False, indent=2)

        adapter = KariyerKapisiAdapter()
        raw_items = list_raw.get("searchIlan") or list_raw.get("searchIlans") or []
        if isinstance(list_raw, list):
            raw_items = list_raw

        total_listed = len(raw_items)
        selected_items, skipped_counts = filter_listings(
            raw_items, allowed_types=effective_types, max_ilan=max_ilan
        )

        print(f"Toplam {total_listed} ilan arasından {len(selected_items)} ilan seçildi.")

        for idx, item in enumerate(selected_items, 1):
            guid = str(item.get("guid") or f"NO-GUID-{idx}").strip()
            kurum = item.get("kurumAdi") or "-"
            print(f"\n[{idx}/{len(selected_items)}] Detaylar çekiliyor: {kurum} ({guid})")

            # 1. Preview
            preview_data = None
            try:
                preview_data = fetcher.fetch_preview(guid)
                with open(session_dir / f"{guid}_onizleme.json", "w", encoding="utf-8") as f:
                    json.dump(preview_data, f, ensure_ascii=False, indent=2)
            except FatalLiveFetchError:
                raise
            except NonFatalJobError as err:
                print(f"  [UYARI] İlan önizlemesi alınamadı: {err}")
                errors.append((guid, f"Önizleme alınamadı: {err}"))

            # 2. Sub-positions
            pos_data = None
            try:
                pos_data = fetcher.fetch_subpositions(guid)
                with open(session_dir / f"{guid}_altilanlar.json", "w", encoding="utf-8") as f:
                    json.dump(pos_data, f, ensure_ascii=False, indent=2)
            except FatalLiveFetchError:
                raise
            except NonFatalJobError as err:
                print(f"  [HATA] Alt ilanlar alınamadı: {err}")
                errors.append((guid, f"Alt ilanlar alınamadı: {err}"))
                continue

            jobs_data.append((item, pos_data, preview_data))

        # Process through pipeline
        total_pos, unres_pos, unres_lvl, unres_prog = process_jobs_pipeline(jobs_data, write=write, db_path=db_path)

        # Update cooldown upon successful run
        update_cooldown(cache_root)

        # Print summary
        print_summary_table(
            total_listed=total_listed,
            selected_count=len(jobs_data),
            skipped_counts=skipped_counts,
            total_positions=total_pos,
            unresolved_positions=unres_pos,
            unresolved_level=unres_lvl,
            unresolved_program=unres_prog,
            errors=errors,
        )
        print(f"\nHam yanıtlar önbelleğe kaydedildi: {session_dir}")
        return 0

    except FatalLiveFetchError as fatal_err:
        print(f"\nKRİTİK HATA: {fatal_err}", file=sys.stderr)
        print("İşlem derhal durduruldu. O ana kadar alınan yanıtlar önbellekte tutuldu.", file=sys.stderr)
        print(f"Önbellek klasörü: {session_dir}", file=sys.stderr)
        return 1
    finally:
        fetcher.close()


def run_from_cache(
    cache_folder: str,
    write: bool = False,
    db_path: str | None = None,
    max_ilan: int | None = None,
    ilan_turleri: list[str] | None = None,
) -> int:
    """Process raw cached JSON files from a specified directory offline without network."""
    cache_path = Path(cache_folder).resolve()
    if not cache_path.exists() or not cache_path.is_dir():
        print(f"HATA: Belirtilen önbellek klasörü bulunamadı: {cache_folder}", file=sys.stderr)
        return 1

    print(f"Önbellek klasöründen okunuyor: {cache_path}")

    liste_file = cache_path / "liste.json"
    raw_items: list[dict[str, Any]] = []
    if liste_file.exists():
        with open(liste_file, "r", encoding="utf-8-sig") as f:
            list_raw = json.load(f)
        if isinstance(list_raw, dict):
            raw_items = list_raw.get("searchIlan") or list_raw.get("searchIlans") or []
        elif isinstance(list_raw, list):
            raw_items = list_raw

    # Find all altilanlar files
    alt_files = sorted(list(cache_path.glob("*_altilanlar.json")))
    if not alt_files and not raw_items:
        print(f"HATA: '{cache_folder}' klasöründe geçerli liste.json veya *_altilanlar.json dosyası bulunamadı.", file=sys.stderr)
        return 1

    jobs_data: list[tuple[dict[str, Any], Any, Any]] = []
    errors: list[tuple[str, str]] = []

    listings_by_guid = {str(it.get("guid")).strip(): it for it in raw_items if it.get("guid")}
    cached_guids = [f.name.replace("_altilanlar.json", "") for f in alt_files]
    cached_total = len(cached_guids)

    # In cache mode, candidates are all listings whose files exist in the cache directory
    available_items: list[dict[str, Any]] = []
    seen_guids: set[str] = set()

    if raw_items:
        for it in raw_items:
            guid = str(it.get("guid")).strip()
            if guid in cached_guids and guid not in seen_guids:
                available_items.append(it)
                seen_guids.add(guid)

    for guid in cached_guids:
        if guid not in seen_guids:
            available_items.append(listings_by_guid.get(guid, {"guid": guid, "kurumAdi": "Önbellek İlanı"}))
            seen_guids.add(guid)

    total_listed = len(raw_items) if raw_items else cached_total
    skipped_counts: dict[str, int] = {}

    if max_ilan is not None:
        target_items = available_items[:max_ilan]
        if len(available_items) > max_ilan:
            skipped_counts["Azami ilan sınırı aşıldı"] = len(available_items) - max_ilan
    else:
        target_items = available_items

    for it in target_items:
        guid = str(it.get("guid")).strip()
        alt_f = cache_path / f"{guid}_altilanlar.json"
        oniz_f = cache_path / f"{guid}_onizleme.json"
        if not alt_f.exists():
            errors.append((guid, "Önbellekte alt ilan dosyası yok"))
            continue
        with open(alt_f, "r", encoding="utf-8-sig") as f:
            pos_data = json.load(f)
        preview_data = None
        if oniz_f.exists():
            with open(oniz_f, "r", encoding="utf-8-sig") as f:
                preview_data = json.load(f)
        jobs_data.append((it, pos_data, preview_data))

    total_pos, unres_pos, unres_lvl, unres_prog = process_jobs_pipeline(jobs_data, write=write, db_path=db_path)

    print_summary_table(
        total_listed=total_listed,
        selected_count=len(jobs_data),
        skipped_counts=skipped_counts,
        total_positions=total_pos,
        unresolved_positions=unres_pos,
        unresolved_level=unres_lvl,
        unresolved_program=unres_prog,
        errors=errors,
        is_cache=True,
        cached_total=cached_total,
    )
    return 0
