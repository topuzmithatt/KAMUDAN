"""Built-in lightweight HTTP server for viewing SBB official PDF announcements inline.

Serves ONLY read-only SBB jobs stored in SQLite (strict integer job_id lookup — never
acts as an open proxy). Provides:
- GET /health            -> JSON health probe
- GET /pdf/<job_id>.pdf  -> inline PDF bytes (local cache first, Referer-backed fallback)
- GET /view/<job_id>     -> responsive PDF.js web viewer (works seamlessly on desktop
                            browsers and Android/iOS Telegram in-app WebView without
                            forcing file downloads or extra Telegram chat messages)
"""

from __future__ import annotations

from collections import OrderedDict
import html
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
from pathlib import Path
import re
import threading
from typing import Any

from kamudan.handlers.ilanlar_handler import (
    _pretty_institution,
    extract_job_links_and_meta,
    fetch_sbb_pdf_bytes,
    is_sbb_job,
)
from kamudan.models import Job
from kamudan.repositories.job_repository import JobRepository

logger = logging.getLogger(__name__)

_MAX_PDF_CACHE_ITEMS = 32
_VIEW_ROUTE_RE = re.compile(r"^/view/(\d+)/?$")
_PDF_ROUTE_RE = re.compile(r"^/pdf/(\d+)(?:\.pdf)?/?$")


def render_pdf_viewer_html(job: Job, pdf_url: str, apply_url: str | None = None) -> str:
    """Render a sleek, responsive PDF.js web viewer page with native iframe fallback."""
    inst = html.escape(_pretty_institution(job.institution))
    title = html.escape(job.title or "Resmî İlan PDF")
    pdf_u = html.escape(pdf_url, quote=True)
    apply_btn = (
        f'<a class="btn btn-primary" href="{html.escape(apply_url, quote=True)}" target="_blank" rel="noopener">Başvuru</a>'
        if apply_url
        else ""
    )
    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, maximum-scale=3">
<title>{inst} — {title}</title>
<style>
  :root {{
    --bg: #0f172a;
    --bar: #1e293b;
    --text: #f8fafc;
    --muted: #94a3b8;
    --border: #334155;
    --accent: #2563eb;
  }}
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: var(--bg);
    color: var(--text);
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
  }}
  header {{
    position: sticky;
    top: 0;
    z-index: 20;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    padding: 10px 14px;
    background: var(--bar);
    border-bottom: 1px solid var(--border);
  }}
  .meta {{ min-width: 0; }}
  .inst {{ font-size: 14px; font-weight: 700; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .title {{ font-size: 12px; color: var(--muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }}
  .actions {{ display: flex; gap: 8px; flex-shrink: 0; }}
  .btn {{
    display: inline-block;
    padding: 7px 12px;
    border-radius: 8px;
    font-size: 13px;
    font-weight: 600;
    text-decoration: none;
    color: var(--text);
    background: #334155;
  }}
  .btn-primary {{ background: var(--accent); }}
  #status {{
    text-align: center;
    padding: 28px 16px;
    color: var(--muted);
    font-size: 14px;
  }}
  #pages {{
    max-width: 960px;
    margin: 12px auto 32px;
    padding: 0 8px;
    display: flex;
    flex-direction: column;
    align-items: center;
    gap: 12px;
  }}
  canvas {{
    width: 100%;
    height: auto;
    background: #fff;
    border-radius: 6px;
    box-shadow: 0 4px 18px rgba(0, 0, 0, 0.35);
  }}
  iframe.fallback {{
    width: 100%;
    height: calc(100vh - 58px);
    border: 0;
    display: block;
    background: #fff;
  }}
</style>
</head>
<body>
<header>
  <div class="meta">
    <div class="inst">{inst}</div>
    <div class="title">{title}</div>
  </div>
  <div class="actions">
    {apply_btn}
    <a class="btn" href="{pdf_u}" download>İndir</a>
  </div>
</header>
<div id="status">PDF yükleniyor...</div>
<main id="pages"></main>
<script src="https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.min.js" crossorigin="anonymous"></script>
<script>
(async function () {{
  const pdfUrl = {json.dumps(pdf_url)};
  const statusEl = document.getElementById("status");
  const pagesEl = document.getElementById("pages");

  function showNativeFallback() {{
    statusEl.remove();
    const iframe = document.createElement("iframe");
    iframe.className = "fallback";
    iframe.src = pdfUrl;
    document.body.appendChild(iframe);
  }}

  if (typeof pdfjsLib === "undefined") {{
    showNativeFallback();
    return;
  }}

  try {{
    pdfjsLib.GlobalWorkerOptions.workerSrc =
      "https://cdnjs.cloudflare.com/ajax/libs/pdf.js/3.11.174/pdf.worker.min.js";
    const doc = await pdfjsLib.getDocument(pdfUrl).promise;
    statusEl.textContent = doc.numPages + " sayfa";
    const dpr = Math.min(window.devicePixelRatio || 1, 2);
    const maxW = Math.min(window.innerWidth - 16, 944);

    for (let num = 1; num <= doc.numPages; num++) {{
      const page = await doc.getPage(num);
      const baseVp = page.getViewport({{ scale: 1 }});
      const scale = (maxW / baseVp.width) * dpr;
      const vp = page.getViewport({{ scale }});
      const canvas = document.createElement("canvas");
      canvas.width = Math.floor(vp.width);
      canvas.height = Math.floor(vp.height);
      pagesEl.appendChild(canvas);
      await page.render({{ canvasContext: canvas.getContext("2d"), viewport: vp }}).promise;
    }}
    statusEl.remove();
  }} catch (err) {{
    showNativeFallback();
  }}
}})();
</script>
</body>
</html>"""


class SbbPdfServer:
    """Thread-safe embedded HTTP server serving cached/live SBB PDFs inline."""

    def __init__(
        self,
        db_path: str | Path | None = None,
        cache_root: Path | None = None,
        host: str = "127.0.0.1",
        port: int = 8765,
    ) -> None:
        self.db_path = str(db_path) if db_path else None
        self.cache_root = cache_root
        self.host = host
        self.port = int(port)
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None
        self._cache_lock = threading.Lock()
        self._pdf_cache: OrderedDict[int, tuple[bytes, str]] = OrderedDict()

    @property
    def bound_port(self) -> int:
        if self._httpd is not None:
            return int(self._httpd.server_address[1])
        return self.port

    @property
    def local_base_url(self) -> str:
        display_host = "127.0.0.1" if self.host in ("0.0.0.0", "") else self.host
        return f"http://{display_host}:{self.bound_port}"

    def _find_sbb_job(self, job_id: int) -> Job | None:
        repo = JobRepository(self.db_path)
        for job in repo.list_all_jobs(include_quarantined=False):
            if job.id == job_id and is_sbb_job(job):
                return job
        return None

    def _get_pdf(self, job: Job) -> tuple[bytes | None, str]:
        assert job.id is not None
        with self._cache_lock:
            cached = self._pdf_cache.get(job.id)
            if cached is not None:
                self._pdf_cache.move_to_end(job.id)
                return cached

        pdf_bytes, filename = fetch_sbb_pdf_bytes(job, cache_root=self.cache_root)
        if pdf_bytes:
            with self._cache_lock:
                self._pdf_cache[job.id] = (pdf_bytes, filename)
                self._pdf_cache.move_to_end(job.id)
                while len(self._pdf_cache) > _MAX_PDF_CACHE_ITEMS:
                    self._pdf_cache.popitem(last=False)
        return pdf_bytes, filename

    def start(self) -> str:
        """Start the HTTP server in a daemon thread and return its local base URL."""
        if self._httpd is not None:
            return self.local_base_url

        parent = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, format: str, *args: Any) -> None:
                logger.debug("PDF server: " + format, *args)

            def _send_bytes(
                self,
                status: int,
                body: bytes,
                content_type: str,
                extra_headers: dict[str, str] | None = None,
            ) -> None:
                self.send_response(status)
                self.send_header("Content-Type", content_type)
                self.send_header("Content-Length", str(len(body)))
                self.send_header("X-Content-Type-Options", "nosniff")
                if extra_headers:
                    for k, v in extra_headers.items():
                        self.send_header(k, v)
                self.end_headers()
                if self.command != "HEAD":
                    self.wfile.write(body)

            def do_HEAD(self) -> None:
                self.do_GET()

            def do_GET(self) -> None:
                path = self.path.split("?", 1)[0]

                if path == "/health":
                    self._send_bytes(
                        HTTPStatus.OK,
                        b'{"status":"ok"}',
                        "application/json; charset=utf-8",
                    )
                    return

                m_view = _VIEW_ROUTE_RE.match(path)
                if m_view:
                    job_id = int(m_view.group(1))
                    job = parent._find_sbb_job(job_id)
                    if job is None:
                        self._send_bytes(
                            HTTPStatus.NOT_FOUND,
                            "İlan bulunamadı.".encode("utf-8"),
                            "text/plain; charset=utf-8",
                        )
                        return
                    _, basv_u, edev_u, _ = extract_job_links_and_meta(job)
                    html_doc = render_pdf_viewer_html(
                        job=job,
                        pdf_url=f"/pdf/{job_id}.pdf",
                        apply_url=edev_u or basv_u,
                    )
                    self._send_bytes(
                        HTTPStatus.OK,
                        html_doc.encode("utf-8"),
                        "text/html; charset=utf-8",
                        {"Cache-Control": "public, max-age=600"},
                    )
                    return

                m_pdf = _PDF_ROUTE_RE.match(path)
                if m_pdf:
                    job_id = int(m_pdf.group(1))
                    job = parent._find_sbb_job(job_id)
                    if job is None:
                        self._send_bytes(
                            HTTPStatus.NOT_FOUND,
                            "PDF bulunamadı.".encode("utf-8"),
                            "text/plain; charset=utf-8",
                        )
                        return
                    pdf_bytes, filename = parent._get_pdf(job)
                    if not pdf_bytes:
                        self._send_bytes(
                            HTTPStatus.BAD_GATEWAY,
                            "Resmî PDF dosyasına şu an ulaşılamıyor.".encode("utf-8"),
                            "text/plain; charset=utf-8",
                        )
                        return
                    self._send_bytes(
                        HTTPStatus.OK,
                        pdf_bytes,
                        "application/pdf",
                        {
                            "Content-Disposition": f'inline; filename="{filename}"',
                            "Cache-Control": "public, max-age=3600",
                        },
                    )
                    return

                self._send_bytes(
                    HTTPStatus.NOT_FOUND,
                    b"Not Found",
                    "text/plain; charset=utf-8",
                )

        self._httpd = ThreadingHTTPServer((self.host, self.port), _Handler)
        self._httpd.daemon_threads = True
        self._thread = threading.Thread(target=self._httpd.serve_forever, name="kamudan-pdf-server", daemon=True)
        self._thread.start()
        logger.info("SBB PDF WebView sunucusu başlatıldı: %s", self.local_base_url)
        return self.local_base_url

    def stop(self) -> None:
        """Cleanly stop the background HTTP server."""
        if self._httpd is not None:
            try:
                self._httpd.shutdown()
                self._httpd.server_close()
            except Exception:
                pass
            self._httpd = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None

