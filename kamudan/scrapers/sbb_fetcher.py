"""Polite, safe fetcher and offline cache ingestor for SBB Kamu İlan (kamuilan.sbb.gov.tr)."""

from __future__ import annotations

import datetime
import json
import logging
from pathlib import Path
import re
import sys
import time
from typing import Any
from urllib.parse import quote

from bs4 import BeautifulSoup
import httpx

from kamudan.config import DATA_DIR, KAMUDAN_DB
from kamudan.database import init_db
from kamudan.repositories.job_repository import JobRepository
from kamudan.repositories.qualification_repository import QualificationRepository, normalize_tr
from kamudan.scrapers.live_fetcher import (
    COOLDOWN_MINUTES,
    create_timestamped_backup,
    get_existing_job_guids,
    is_production_database,
    validate_write_target,
)
from kamudan.scrapers.pdf_extractor import PdfExtractionResult, extract_pdf_text
from kamudan.scrapers.sbb_adapter import (
    SBB_BASE_URL,
    SbbAdapter,
    find_duplicate_kariyer_kapisi_job,
    parse_sbb_archive_html,
    parse_sbb_date_range,
    parse_sbb_index_html,
)
from kamudan.services.qualification_service import QualificationService

logger = logging.getLogger(__name__)

SBB_STATUS_FILE_NAME = "sbb_status.json"
SBB_REQUEST_TIMEOUT = 25.0
SBB_REQUEST_DELAY = 3.5
SBB_MAX_PDF_BYTES = 15 * 1024 * 1024  # 15 MB
SBB_DEFAULT_MAX_ILAN = 15
SBB_USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Safari/537.36"

_CAPTCHA_RE = re.compile(r"captcha|turnstile|cloudflare|recaptcha|hcaptcha", re.IGNORECASE)


class FatalSbbFetchError(Exception):
    """Raised on HTTP 403/429/5xx, CAPTCHA challenge, or network failure to abort immediately."""


def check_sbb_cooldown(cache_dir: Path, force: bool = False) -> tuple[bool, str | None]:
    """Check 30-minute cooldown using sbb_status.json."""
    if force:
        return True, None
    status_file = cache_dir / SBB_STATUS_FILE_NAME
    if not status_file.exists():
        return True, None
    try:
        data = json.loads(status_file.read_text(encoding="utf-8"))
        last_str = data.get("last_run_at")
        if not last_str:
            return True, None
        last_dt = datetime.datetime.fromisoformat(last_str)
        now = datetime.datetime.now(last_dt.tzinfo)
        elapsed_min = (now - last_dt).total_seconds() / 60.0
        if elapsed_min < COOLDOWN_MINUTES:
            remaining = int(COOLDOWN_MINUTES - elapsed_min) + 1
            return False, (
                f"Son SBB canlı çekiminden bu yana {elapsed_min:.1f} dakika geçti "
                f"(soğuma süresi: {COOLDOWN_MINUTES} dk, kalan ~{remaining} dk). "
                "Zorlamak için --force ekleyin."
            )
    except Exception:
        return True, None
    return True, None


def update_sbb_cooldown(cache_dir: Path) -> None:
    """Persist current timestamp to sbb_status.json."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    status_file = cache_dir / SBB_STATUS_FILE_NAME
    payload = {"last_run_at": datetime.datetime.now(datetime.timezone.utc).isoformat()}
    status_file.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")


class SbbFetcher:
    """Rate-limited HTTP client for kamuilan.sbb.gov.tr with Referer & immediate block abort."""

    def __init__(
        self,
        client: httpx.Client | None = None,
        delay_seconds: float = SBB_REQUEST_DELAY,
        timeout: float = SBB_REQUEST_TIMEOUT,
    ) -> None:
        self.delay_seconds = max(0.0, float(delay_seconds))
        self.timeout = float(timeout)
        self._external_client = client
        self._client: httpx.Client | None = None
        self._request_count = 0

    def _get_client(self) -> httpx.Client:
        if self._external_client is not None:
            return self._external_client
        if self._client is None:
            self._client = httpx.Client(
                timeout=self.timeout,
                follow_redirects=True,
                headers={
                    "User-Agent": SBB_USER_AGENT,
                    "Accept-Language": "tr-TR,tr;q=0.9,en;q=0.5",
                },
            )
        return self._client

    def close(self) -> None:
        if self._client is not None:
            self._client.close()
            self._client = None

    def _polite_sleep(self) -> None:
        if self._request_count > 0 and self.delay_seconds > 0:
            time.sleep(self.delay_seconds)
        self._request_count += 1

    def _check_response_safety(self, resp: httpx.Response, context: str, check_html: bool = True) -> None:
        if resp.status_code in (403, 429) or resp.status_code >= 500:
            raise FatalSbbFetchError(f"SBB sunucusu HTTP {resp.status_code} döndürdü ({context}); canlı ağ durduruldu.")
        if check_html and _CAPTCHA_RE.search(resp.text[:50000]):
            raise FatalSbbFetchError(f"SBB sayfasında CAPTCHA/WAF algılandı ({context}); canlı ağ durduruldu.")

    def fetch_index_html(self) -> str:
        """Fetch the SBB main listing page HTML."""
        self._polite_sleep()
        try:
            resp = self._get_client().get(SBB_BASE_URL)
        except httpx.HTTPError as exc:
            raise FatalSbbFetchError(f"SBB ana sayfası alınamadı: {type(exc).__name__}") from exc
        self._check_response_safety(resp, "index", check_html=True)
        return resp.text

    def fetch_archive_html(
        self,
        yil: int | None = None,
        kategori: str = "0",
        kurum: str = "",
    ) -> str:
        """Perform a fresh GET for ASP.NET ViewState followed by a polite POST to SBB archive search."""
        index_html = self.fetch_index_html()
        soup = BeautifulSoup(index_html, "html.parser")
        hidden: dict[str, str] = {}
        for inp in soup.find_all("input", type="hidden"):
            name = inp.get("name")
            if name:
                hidden[name] = inp.get("value", "")

        self._polite_sleep()
        form_data = {
            **hidden,
            "txb_ara": "",
            "txb_arsiv_kurum": kurum,
            "ddl_yil": str(yil) if yil else "0",
            "ddl_ktg": str(kategori or "0"),
            "bt_ara2": "SORGULA",
        }
        try:
            resp = self._get_client().post(SBB_BASE_URL, data=form_data, headers={"Referer": SBB_BASE_URL})
        except httpx.HTTPError as exc:
            raise FatalSbbFetchError(f"SBB arşiv sorgusu alınamadı: {type(exc).__name__}") from exc
        self._check_response_safety(resp, f"archive_{yil or 'all'}", check_html=True)
        return resp.text

    def fetch_detail_pdf(self, href_or_kod: str) -> tuple[bytes | None, int]:
        """Fetch one SBB detail PDF with mandatory Referer header. Returns (bytes_or_None, status_code)."""
        self._polite_sleep()
        if href_or_kod.startswith("http"):
            url = href_or_kod
        elif "ilanDetay.aspx" in href_or_kod:
            url = SBB_BASE_URL + href_or_kod.lstrip("/")
        else:
            url = f"{SBB_BASE_URL}ilanDetay.aspx?kod={quote(href_or_kod, safe='')}"

        try:
            resp = self._get_client().get(url, headers={"Referer": SBB_BASE_URL})
        except httpx.HTTPError as exc:
            raise FatalSbbFetchError(f"SBB detay PDF alınamadı: {type(exc).__name__}") from exc

        is_pdf = resp.content.lstrip().startswith(b"%PDF")
        self._check_response_safety(resp, "detail_pdf", check_html=not is_pdf)

        if len(resp.content) > SBB_MAX_PDF_BYTES:
            logger.warning("SBB PDF 10 MB sınırını aştığı için atlandı (%s bayt).", len(resp.content))
            return None, resp.status_code
        return resp.content, resp.status_code


def _load_existing_kk_jobs(db_path: str | Path) -> list[Any]:
    """Safely load existing Kariyer Kapısı jobs from target DB for cross-source dedup."""
    p = Path(db_path)
    if not p.exists() or p.stat().st_size == 0:
        return []
    try:
        repo = JobRepository(str(p))
        return [j for j in repo.list_all_jobs(include_quarantined=False) if j.source != "sbb_kamuilan"]
    except Exception:
        return []


def _load_existing_sbb_sem_map(db_path: str | Path) -> dict[tuple[str, str, str], tuple[str, bool]]:
    """Map normalized (institution, title, application_end[:10]) -> (existing sbb:<kod>, is_active)."""
    p = Path(db_path)
    if not p.exists() or p.stat().st_size == 0:
        return {}
    try:
        repo = JobRepository(str(p))
        out: dict[tuple[str, str, str], tuple[str, bool]] = {}
        for j in repo.list_all_jobs(include_quarantined=False):
            if j.source == "sbb_kamuilan" or (j.source_job_id or "").startswith("sbb:"):
                key = (
                    normalize_tr(j.institution or ""),
                    normalize_tr(j.title or ""),
                    str(j.application_end or "")[:10],
                )
                out[key] = (j.source_job_id, bool(j.is_active))
        return out
    except Exception:
        return {}


def _deactivate_duplicate_sbb_job(db_path: Path, sbb_source_job_id: str, kk_source_job_id: str) -> None:
    """Deactivate a previously stored SBB row once a richer Kariyer Kapısı duplicate is confirmed."""
    if not db_path.exists() or not sbb_source_job_id.startswith("sbb:"):
        return
    import sqlite3

    try:
        conn = sqlite3.connect(str(db_path))
        conn.row_factory = sqlite3.Row
        row = conn.execute(
            "SELECT id, raw_data FROM jobs WHERE source_job_id = ?",
            (sbb_source_job_id,),
        ).fetchone()
        if row:
            try:
                raw = json.loads(row["raw_data"] or "{}")
            except Exception:
                raw = {}
            raw["is_active"] = False
            raw["duplicate_of_kk"] = kk_source_job_id
            conn.execute(
                "UPDATE jobs SET raw_data = ? WHERE id = ?",
                (json.dumps(raw, ensure_ascii=False), row["id"]),
            )
            conn.commit()
        conn.close()
    except Exception as exc:
        logger.warning("Mükerrer SBB kaydı pasife alınamadı (%s): %s", sbb_source_job_id, exc)


def ingest_sbb_items(
    items_with_pdfs: list[tuple[dict[str, Any], PdfExtractionResult | None]],
    write: bool = False,
    db_path: str | None = None,
    allow_production: bool = False,
    yes: bool = False,
    is_archive: bool = False,
    include_academic: bool = False,
    ref_date: datetime.date | None = None,
) -> dict[str, int]:
    """
    Adapt parsed SBB listings + PDF extractions and optionally write to DB with full safety guards
    and Kariyer Kapısı cross-source deduplication.
    """
    stats = {
        "processed": 0,
        "created": 0,
        "updated": 0,
        "unchanged": 0,
        "skipped_duplicate_kk": 0,
        "scanned_or_empty": 0,
        "unresolved": 0,
        "external_ref": 0,
    }

    target_path = Path(db_path).resolve() if db_path else None
    is_prod = is_production_database(target_path) if target_path else False

    if write and target_path:
        if is_prod and not yes:
            print(
                "HATA: Üretim veritabanına yazmak için --allow-production ve --yes bayrakları zorunludur.",
                file=sys.stderr,
            )
            raise RuntimeError("Production write requires --yes")
        if is_prod:
            backup = create_timestamped_backup(target_path)
            print(f"Üretim DB yedeği alındı: {backup.name} ({backup.stat().st_size} bayt)")
        else:
            target_path.parent.mkdir(parents=True, exist_ok=True)
            init_db(str(target_path))

    if write and db_path:
        q_repo = QualificationRepository(db_path)
        if not is_prod and q_repo.count() == 0:
            QualificationService(repo=q_repo).import_all()
    else:
        q_repo = QualificationRepository(db_path, read_only=True) if db_path else QualificationRepository(read_only=True)

    adapter = SbbAdapter(qualification_repo=q_repo)
    existing_kk_jobs = _load_existing_kk_jobs(target_path) if (write and target_path) else []
    existing_sbb_sem = _load_existing_sbb_sem_map(target_path) if (write and target_path) else {}
    job_repo = JobRepository(str(target_path)) if (write and target_path) else None

    for listing, pdf_res in items_with_pdfs:
        job, positions = adapter.adapt_listing(
            listing=listing,
            pdf_result=pdf_res,
            ref_date=ref_date,
            is_archive=is_archive,
            include_academic=include_academic,
        )
        # Re-anchor rotating AES `kod` to existing SBB job ID when same (institution, title, deadline) exists
        sem_key = (
            normalize_tr(job.institution or ""),
            normalize_tr(job.title or ""),
            str(job.application_end or "")[:10],
        )
        was_existing_active_sbb = False
        if sem_key in existing_sbb_sem:
            old_id, old_is_active = existing_sbb_sem[sem_key]
            was_existing_active_sbb = bool(old_is_active)
            # Never downgrade an existing active SBB job with passive archive metadata
            if is_archive and old_is_active:
                stats["unchanged"] += 1
                continue
            if old_id != job.source_job_id:
                job.source_job_id = old_id
                for pi, p in enumerate(positions):
                    p.source_position_id = f"{old_id}:p{pi}"
        else:
            existing_sbb_sem[sem_key] = (job.source_job_id, bool(job.is_active))
        stats["processed"] += 1
        if pdf_res is None or pdf_res.is_scanned_or_empty:
            stats["scanned_or_empty"] += 1
        for p in positions:
            if p.is_education_unresolved:
                stats["unresolved"] += 1
            if p.is_external_reference:
                stats["external_ref"] += 1

        if not write or job_repo is None:
            continue

        dup_kk = find_duplicate_kariyer_kapisi_job(job, existing_kk_jobs)
        if dup_kk is not None:
            stats["skipped_duplicate_kk"] += 1
            if was_existing_active_sbb and target_path is not None:
                _deactivate_duplicate_sbb_job(target_path, job.source_job_id, dup_kk.source_job_id)
            logger.info(
                "SBB ilanı mevcut Kariyer Kapısı kaydıyla mükerrer olduğu için atlandı: %s <-> %s",
                job.source_job_id,
                dup_kk.source_job_id,
            )
            continue

        res = job_repo.upsert_job_detailed(job, positions)
        if res.status == "created":
            stats["created"] += 1
        elif res.status == "updated":
            stats["updated"] += 1
        else:
            stats["unchanged"] += 1

    return stats


def run_sbb_from_cache(
    cache_folder: str | Path,
    write: bool = False,
    db_path: str | None = None,
    max_ilan: int | None = None,
    allow_production: bool = False,
    yes: bool = False,
    include_academic: bool = False,
    is_archive: bool = False,
    metadata_only: bool = False,
    ref_date: datetime.date | None = None,
) -> tuple[int, dict[str, int]]:
    """Process an offline SBB cache folder containing manifest.json + PDFs."""
    folder = Path(cache_folder)
    manifest_path = folder / "manifest.json"
    if not manifest_path.exists():
        print(f"HATA: Önbellek klasöründe manifest.json bulunamadı: {folder}", file=sys.stderr)
        return 1, {}

    if write:
        valid, err_msg = validate_write_target(db_path, allow_production=allow_production)
        if not valid:
            print(err_msg, file=sys.stderr)
            return 1, {}

    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if metadata_only:
        raw_items = manifest.get("all_listings") or manifest.get("unique_downloaded") or manifest.get("downloaded") or []
    else:
        raw_items = manifest.get("unique_downloaded") or manifest.get("downloaded") or manifest.get("all_listings") or []

    selected: list[dict[str, Any]] = []
    seen_sem: set[tuple[str, str, str]] = set()
    for it in raw_items:
        if it.get("is_academic") and not include_academic:
            continue
        sk = (
            normalize_tr(str(it.get("institution") or "")),
            normalize_tr(str(it.get("title") or "")),
            normalize_tr(str(it.get("date_range") or "")),
        )
        if sk in seen_sem:
            continue
        seen_sem.add(sk)
        selected.append(it)
        if max_ilan is not None and len(selected) >= max_ilan:
            break

    items_with_pdfs: list[tuple[dict[str, Any], PdfExtractionResult | None]] = []
    for it in selected:
        if metadata_only:
            items_with_pdfs.append((it, None))
            continue
        pdf_name = it.get("pdf_file")
        if pdf_name and (folder / pdf_name).exists():
            pdf_res = extract_pdf_text(folder / pdf_name)
        elif it.get("extracted_text") is not None:
            txt = str(it.get("extracted_text") or "")
            pdf_res = PdfExtractionResult(
                text=txt,
                page_count=int(it.get("page_count") or 1),
                char_count=len(txt),
                is_scanned_or_empty=len(re.sub(r"\s+", "", txt)) < 80,
            )
        else:
            pdf_res = None
        items_with_pdfs.append((it, pdf_res))

    try:
        stats = ingest_sbb_items(
            items_with_pdfs=items_with_pdfs,
            write=write,
            db_path=db_path,
            allow_production=allow_production,
            yes=yes,
            is_archive=is_archive or bool(manifest.get("is_archive")),
            include_academic=include_academic,
            ref_date=ref_date,
        )
    except RuntimeError:
        return 1, {}

    mode_lbl = "YAZMA" if write else "DRY-RUN"
    print(
        f"[SBB {mode_lbl}] işlenen={stats['processed']} | yeni={stats['created']} | güncellenen={stats['updated']} | "
        f"değişmeyen={stats['unchanged']} | KK_mükerrer_atlanan={stats['skipped_duplicate_kk']} | "
        f"belirsiz={stats['unresolved']} | dış_atıf={stats['external_ref']}"
    )
    return 0, stats


def run_sbb_fetch(
    confirm_live: bool = False,
    from_cache: str | Path | None = None,
    write: bool = False,
    db_path: str | None = None,
    max_ilan: int | None = None,
    force: bool = False,
    allow_production: bool = False,
    yes: bool = False,
    include_academic: bool = False,
    metadata_only: bool = False,
    arsiv: bool = False,
    yil: int | None = None,
    sayfa_limiti: int = 1,
    cache_base_dir: Path | None = None,
    client: httpx.Client | None = None,
    delay_seconds: float = SBB_REQUEST_DELAY,
    ref_date: datetime.date | None = None,
) -> int:
    """Main entry point for CLI `fetch-sbb` command (supports active and passive archive modes)."""
    cache_root = cache_base_dir or (DATA_DIR / "raw_cache")

    if write:
        valid, err_msg = validate_write_target(db_path, allow_production=allow_production)
        if not valid:
            print(err_msg, file=sys.stderr)
            return 1

    if from_cache:
        rc, _ = run_sbb_from_cache(
            cache_folder=from_cache,
            write=write,
            db_path=db_path,
            max_ilan=max_ilan,
            allow_production=allow_production,
            yes=yes,
            include_academic=include_academic,
            is_archive=arsiv,
            metadata_only=metadata_only,
            ref_date=ref_date,
        )
        return rc

    effective_max = max_ilan if max_ilan is not None else SBB_DEFAULT_MAX_ILAN
    if effective_max < 1:
        print(f"HATA: --max-ilan en az 1 olmalıdır (verilen: {effective_max}).", file=sys.stderr)
        return 1
    safe_page_limit = max(1, min(5, int(sayfa_limiti or 1)))

    if not confirm_live:
        mode_tag = f"ARŞİV (yıl={yil or 'tümü'}, sayfa_limiti={safe_page_limit})" if arsiv else "AKTİF İLANLAR"
        print(f"=== SBB KAMU İLAN DRY-RUN ({mode_tag} — CANLI AĞ KAPALI) ===")
        print(f"Hedef: {SBB_BASE_URL}")
        print(f"Maksimum ilan: {effective_max} | Akademik dahil: {include_academic} | Yalnızca metadata: {metadata_only}")
        print("Canlı ağa çıkmak için --confirm-live, çevrimdışı önbellekten okumak için --from-cache <klasör> ekleyin.")
        return 0

    can_run, msg = check_sbb_cooldown(cache_root, force=force)
    if not can_run:
        print(f"HATA: {msg}", file=sys.stderr)
        return 1

    existing_ids = get_existing_job_guids(db_path) if db_path else set()
    existing_sbb_sem = _load_existing_sbb_sem_map(db_path) if db_path else {}
    existing_sbb_inst_title = {(inst, ttl) for inst, ttl, _ in existing_sbb_sem.keys()}
    existing_kk_jobs = _load_existing_kk_jobs(db_path) if db_path else []
    ts = datetime.datetime.now().strftime("%Y%m%d-%H%M%S")
    prefix = "sbb_arsiv" if arsiv else "sbb"
    session_dir = cache_root / f"{prefix}_{ts}"
    session_dir.mkdir(parents=True, exist_ok=True)

    fetcher = SbbFetcher(client=client, delay_seconds=delay_seconds)
    try:
        if arsiv:
            arch_html = fetcher.fetch_archive_html(yil=yil, kategori="0")
            (session_dir / f"arsiv_{yil or 'all'}.html").write_text(arch_html, encoding="utf-8")
            listings, idx_stats = parse_sbb_archive_html(
                arch_html, year_hint=yil, include_academic=include_academic
            )
            print(
                f"SBB arşiv tarandı (yıl={yil or 'tümü'}): toplam={idx_stats['total_unique']}, "
                f"kapsam_içi={idx_stats['in_scope']}, akademik_atlanan={idx_stats['academic_skipped']}"
            )
        else:
            index_html = fetcher.fetch_index_html()
            (session_dir / "index.html").write_text(index_html, encoding="utf-8")
            listings, idx_stats = parse_sbb_index_html(index_html, include_academic=include_academic)
            print(
                f"SBB ana sayfa tarandı: toplam={idx_stats['total_unique']}, kapsam_içi={idx_stats['in_scope']}, "
                f"akademik_atlanan={idx_stats['academic_skipped']}"
            )

        # Skip already-registered SBB jobs BEFORE downloading PDFs (handles SBB's rotating AES kod tokens!)
        from kamudan.models import Job as _TmpJob

        fresh: list[dict[str, Any]] = []
        skipped_known = 0
        for it in listings:
            if f"sbb:{it['kod']}" in existing_ids:
                skipped_known += 1
                continue
            inst_n = normalize_tr(str(it.get("institution") or ""))
            title_n = normalize_tr(str(it.get("title") or ""))
            _, est_end, _ = parse_sbb_date_range(
                date_range=str(it.get("date_range") or ""),
                pdf_text="",
                ref_date=ref_date,
            )
            sem_key = (inst_n, title_n, str(est_end or "")[:10])
            if sem_key in existing_sbb_sem or (not arsiv and (inst_n, title_n) in existing_sbb_inst_title):
                skipped_known += 1
                continue
            if not arsiv and existing_kk_jobs:
                probe_job = _TmpJob(
                    source_job_id=f"sbb:{it['kod']}",
                    title=str(it.get("title") or ""),
                    institution=str(it.get("institution") or ""),
                    application_end=est_end,
                    source_hash="",
                    raw_data="{}",
                )
                if find_duplicate_kariyer_kapisi_job(probe_job, existing_kk_jobs) is not None:
                    skipped_known += 1
                    continue
            fresh.append(it)
            if len(fresh) >= effective_max:
                break

        if not fresh:
            update_sbb_cooldown(cache_root)
            logger.info("SBB kontrolü tamamlandı: yeni ilan yok (zaten kayıtlı/mükerrer=%s).", skipped_known)
            print(f"[SBB] Yeni ilan yok (atlanan={skipped_known}).")
            return 0
        items_with_pdfs: list[tuple[dict[str, Any], PdfExtractionResult | None]] = []
        downloaded_meta: list[dict[str, Any]] = []

        for idx, it in enumerate(fresh, 1):
            if metadata_only:
                items_with_pdfs.append((it, None))
                downloaded_meta.append({**it, "pdf_file": None})
                continue
            pdf_bytes, status_code = fetcher.fetch_detail_pdf(it["href"])
            if pdf_bytes is None:
                continue
            fname = f"{'arsiv' if arsiv else 'ilan'}_{idx:02d}.pdf"
            (session_dir / fname).write_bytes(pdf_bytes)
            pdf_res = extract_pdf_text(pdf_bytes)
            items_with_pdfs.append((it, pdf_res))
            downloaded_meta.append(
                {
                    **it,
                    "pdf_file": fname,
                    "size_bytes": len(pdf_bytes),
                    "http_status": status_code,
                    "page_count": pdf_res.page_count,
                    "char_count": pdf_res.char_count,
                    "is_scanned_or_empty": pdf_res.is_scanned_or_empty,
                    "ocr_used": bool(getattr(pdf_res, "ocr_used", False)),
                }
            )

        manifest = {
            "captured_at": datetime.datetime.now(datetime.timezone.utc).isoformat(),
            "is_archive": arsiv,
            "archive_year": yil,
            "stats": idx_stats,
            "all_listings": listings,
            "downloaded": downloaded_meta,
        }
        (session_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        update_sbb_cooldown(cache_root)

        stats = ingest_sbb_items(
            items_with_pdfs=items_with_pdfs,
            write=write,
            db_path=db_path,
            allow_production=allow_production,
            yes=yes,
            is_archive=arsiv,
            include_academic=include_academic,
            ref_date=ref_date,
        )
        mode_lbl = "ARŞİV YAZMA" if (arsiv and write) else ("YAZMA" if write else "DRY-RUN")
        print(
            f"[SBB {mode_lbl}] işlenen={stats['processed']} | yeni={stats['created']} | güncellenen={stats['updated']} | "
            f"KK_mükerrer_atlanan={stats['skipped_duplicate_kk']} | belirsiz={stats['unresolved']}"
        )
        return 0
    except FatalSbbFetchError as exc:
        print(f"HATA (CANLI AĞ DURDURULDU): {exc}", file=sys.stderr)
        return 1
    except RuntimeError:
        return 1
    finally:
        fetcher.close()

