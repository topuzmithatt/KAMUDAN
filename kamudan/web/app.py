"""FastAPI application factory for KAMUDAN Web App (with embedded SBB PDF WebView)."""

from __future__ import annotations

from collections import OrderedDict
from pathlib import Path
import threading
from typing import Any

from fastapi import FastAPI, HTTPException, Request, Response
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from kamudan.handlers.ilanlar_handler import (
    extract_job_links_and_meta,
    fetch_sbb_pdf_bytes,
    is_sbb_job,
)
from kamudan.models import Job
from kamudan.repositories.job_repository import JobRepository
from kamudan.services.pdf_server import render_kariyer_kapisi_viewer_html, render_pdf_viewer_html
from kamudan.web.deps import get_cache_root, get_db_path
from kamudan.web.routes.api_analytics import router as api_analytics_router
from kamudan.web.routes.api_jobs import router as api_jobs_router
from kamudan.web.routes.api_profile import router as api_profile_router

WEB_DIR = Path(__file__).resolve().parent
STATIC_DIR = WEB_DIR / "static"
TEMPLATES_DIR = WEB_DIR / "templates"

_MAX_PDF_CACHE_ITEMS = 32


def _find_job_by_id(db_path: Path, job_id: int) -> Job | None:
    repo = JobRepository(str(db_path))
    for job in repo.list_all_jobs(include_quarantined=False):
        if job.id == job_id:
            return job
    return None


def _find_sbb_job(db_path: Path, job_id: int) -> Job | None:
    job = _find_job_by_id(db_path, job_id)
    if job is not None and is_sbb_job(job):
        return job
    return None


def create_app(
    db_path: Path | str | None = None,
    cache_root: Path | str | None = None,
) -> FastAPI:
    """Create and configure the KAMUDAN FastAPI application."""
    application = FastAPI(
        title="KAMUDAN — Kamu Personeli Alım İlanları",
        description="Kariyer Kapısı ve SBB Kamu İlan takip, profil eşleştirme ve arşiv analiz web uygulaması.",
        version="1.0.0",
    )

    if db_path is not None:
        application.state.db_path = Path(db_path)
    if cache_root is not None:
        application.state.cache_root = Path(cache_root)

    pdf_cache_lock = threading.Lock()
    pdf_cache: OrderedDict[tuple[str, int], tuple[bytes, str]] = OrderedDict()

    if STATIC_DIR.exists():
        application.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @application.get("/health", tags=["system"])
    def health_probe() -> JSONResponse:
        return JSONResponse({"status": "ok"})

    @application.api_route("/", methods=["GET", "HEAD"], include_in_schema=False)
    def root_head_probe() -> Response:
        return Response(status_code=200)

    @application.get("/favicon.ico", include_in_schema=False)
    def favicon_svg() -> Response:
        fav_path = STATIC_DIR / "img" / "favicon.svg"
        if not fav_path.exists():
            raise HTTPException(status_code=404, detail="Favicon bulunamadı.")
        return Response(
            content=fav_path.read_bytes(),
            media_type="image/svg+xml",
            headers={
                "Cache-Control": "public, max-age=86400",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @application.get("/view/{job_id}", response_class=HTMLResponse, tags=["pdf"])
    def view_official_job(request: Request, job_id: int) -> HTMLResponse:
        """Render responsive PDF.js viewer (SBB) or official announcement sheet (Kariyer Kapısı)."""
        active_db = get_db_path(request)
        job = _find_job_by_id(active_db, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="İlan bulunamadı.")
        _, basv_u, edev_u, _ = extract_job_links_and_meta(job)
        eff_apply = (edev_u or basv_u) if job.is_active else None
        if is_sbb_job(job):
            html_doc = render_pdf_viewer_html(
                job=job,
                pdf_url=f"/pdf/{job_id}.pdf",
                apply_url=eff_apply,
            )
        else:
            html_doc = render_kariyer_kapisi_viewer_html(
                job=job,
                apply_url=eff_apply,
            )
        return HTMLResponse(
            content=html_doc,
            headers={
                "Cache-Control": "public, max-age=600",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @application.get("/pdf/{job_id}", tags=["pdf"], include_in_schema=False)
    @application.get("/pdf/{job_id}.pdf", tags=["pdf"])
    def serve_sbb_pdf_bytes(request: Request, job_id: int) -> Response:
        """Serve inline PDF bytes for a stored SBB job (local cache first, Referer-backed fallback)."""
        active_db = get_db_path(request)
        job = _find_sbb_job(active_db, job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="PDF bulunamadı.")

        cache_key = (str(active_db), job_id)
        with pdf_cache_lock:
            cached = pdf_cache.get(cache_key)
            if cached is not None:
                pdf_cache.move_to_end(cache_key)
                pdf_bytes, filename = cached
            else:
                pdf_bytes, filename = None, ""

        if not pdf_bytes:
            pdf_bytes, filename = fetch_sbb_pdf_bytes(job, cache_root=get_cache_root(request))
            if pdf_bytes:
                with pdf_cache_lock:
                    pdf_cache[cache_key] = (pdf_bytes, filename)
                    pdf_cache.move_to_end(cache_key)
                    while len(pdf_cache) > _MAX_PDF_CACHE_ITEMS:
                        pdf_cache.popitem(last=False)

        if not pdf_bytes:
            raise HTTPException(status_code=502, detail="Resmî PDF dosyasına şu an ulaşılamıyor.")

        return Response(
            content=pdf_bytes,
            media_type="application/pdf",
            headers={
                "Content-Disposition": f'inline; filename="{filename}"',
                "Cache-Control": "public, max-age=3600",
                "X-Content-Type-Options": "nosniff",
            },
        )

    application.include_router(api_jobs_router)
    application.include_router(api_profile_router)
    application.include_router(api_analytics_router)

    # Optional routers added in M2/M5 (safe lazy registration if present)
    try:
        from kamudan.web.routes.api_auth import router as api_auth_router

        application.include_router(api_auth_router)
    except ImportError:
        pass

    try:
        from kamudan.web.routes.pages import router as pages_router

        application.include_router(pages_router)
    except ImportError:
        pass

    return application


app = create_app()

