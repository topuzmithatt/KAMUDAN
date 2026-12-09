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
    clean_display_title,
    extract_job_links_and_meta,
    fetch_sbb_pdf_bytes,
    format_turkish_date,
    is_sbb_job,
)
from kamudan.models import Job
from kamudan.repositories.job_repository import JobRepository

logger = logging.getLogger(__name__)

_MAX_PDF_CACHE_ITEMS = 32
_VIEW_ROUTE_RE = re.compile(r"^/view/(\d+)/?$")
_PDF_ROUTE_RE = re.compile(r"^/pdf/(\d+)(?:\.pdf)?/?$")


def bbcode_to_safe_html(raw_text: str | None) -> str:
    """Safely convert Kariyer Kapısı BBCode announcement markup to escaped, readable HTML."""
    if not raw_text:
        return ""
    s = html.escape(str(raw_text).replace("\r\n", "\n").replace("\r", "\n"), quote=False)
    tag_pairs = (
        (r"\[b\](.*?)\[/b\]", r"<strong>\1</strong>"),
        (r"\[i\](.*?)\[/i\]", r"<em>\1</em>"),
        (r"\[u\](.*?)\[/u\]", r"<u>\1</u>"),
        (r"\[center\](.*?)\[/center\]", r'<div style="text-align:center;">\1</div>'),
        (r"\[list(?:=[^\]]*)?\](.*?)\[/list\]", r"<ul>\1</ul>"),
    )
    for pat, repl in tag_pairs:
        s = re.sub(pat, repl, s, flags=re.IGNORECASE | re.DOTALL)
    s = re.sub(r"\[\*\]([^\n\[<]*)", r"<li>\1</li>", s)
    s = re.sub(r"\[br\s*/?\]", "<br>", s, flags=re.IGNORECASE)
    s = re.sub(r"\[/?(?:p|size|color|font|align|justify|left|right|b|i|u|list|center|url)(?:=[^\]]*)?\]", "", s, flags=re.IGNORECASE)
    lines = s.split("\n")
    out_lines: list[str] = []
    for ln in lines:
        stripped = ln.strip()
        if not stripped:
            out_lines.append('<div style="height:8px;"></div>')
        else:
            out_lines.append(f"<div>{stripped}</div>")
    return "\n".join(out_lines)


def render_kariyer_kapisi_viewer_html(job: Job, apply_url: str | None = None) -> str:
    """Render an editorial, responsive full-text viewer for Kariyer Kapısı official announcements."""
    inst = html.escape(_pretty_institution(job.institution))
    title = html.escape(clean_display_title(job.title or "Kamu Personeli Alım İlanı"))
    birim = html.escape(str(job.birim_adi or "").strip())
    iln_no = html.escape(str(job.ilan_no or "").strip())
    ilan_turu = html.escape(str(job.ilan_turu or "").strip())
    start_str = html.escape(format_turkish_date(job.application_start) if job.application_start else "")
    end_str = html.escape(format_turkish_date(job.application_end) if job.application_end else "Belirtilmemiş")

    guid = (job.source_job_id or "").strip()
    kk_public = html.escape(f"https://kariyerkapisi.gov.tr/IlanDetay?i={guid}", quote=True)
    kk_member = html.escape(f"https://kariyerkapisi.gov.tr/Ilanlar/UyeIlanDetay?i={guid}", quote=True)

    raw_preview_text = ""
    if job.raw_data:
        try:
            rm = json.loads(job.raw_data)
            if isinstance(rm, dict):
                prev = rm.get("preview") or {}
                if isinstance(prev, dict) and prev.get("ilanMetni"):
                    raw_preview_text = str(prev["ilanMetni"])
                if not birim and isinstance(prev, dict) and prev.get("birimAdi"):
                    birim = html.escape(str(prev["birimAdi"]).strip())
                if not iln_no and isinstance(prev, dict) and prev.get("ilN_NO"):
                    iln_no = html.escape(str(prev["ilN_NO"]).strip())
        except (json.JSONDecodeError, TypeError):
            pass

    body_html = bbcode_to_safe_html(raw_preview_text)
    if not body_html:
        body_html = '<p style="color:#6B7280;">Ana ilan metni bulunamadı; alt pozisyon şartlarını aşağıda inceleyebilirsiniz.</p>'

    pos_blocks: list[str] = []
    for idx, p in enumerate(job.positions, 1):
        p_title = html.escape(clean_display_title(p.advertisement_title or p.title or f"Pozisyon {idx}"))
        p_city = html.escape(str(p.city or "Belirtilmemiş"))
        p_quota = str(p.quota) if p.quota is not None else "Belirtilmemiş"
        if not p.kpss_required or (p.kpss_type is None and p.kpss_year is None):
            p_kpss = "KPSS Aranmıyor"
        else:
            p_kpss = f"{p.kpss_year or ''} {p.kpss_type or 'KPSS'}".strip()
            if p.kpss_min_score is not None:
                p_kpss += f" ({p.kpss_min_score}+)"

        p_raw = ""
        if p.general_conditions:
            try:
                gc = json.loads(p.general_conditions)
                if isinstance(gc, dict) and gc.get("raw_cleaned_text"):
                    p_raw = str(gc["raw_cleaned_text"])
            except (json.JSONDecodeError, TypeError):
                pass
        if not p_raw and p.source_evidences:
            p_raw = "\n".join(str(getattr(ev, "snippet", "") or getattr(ev, "raw_quote", "")) for ev in p.source_evidences if (getattr(ev, "snippet", None) or getattr(ev, "raw_quote", None)))
        p_body = bbcode_to_safe_html(p_raw) if p_raw else ""

        pos_blocks.append(
            f'<section class="pos-card">'
            f'<div class="pos-head"><strong>{idx}. {p_title}</strong>'
            f'<span class="pos-meta">İl: {p_city} · Kontenjan: {html.escape(p_quota)} · {html.escape(p_kpss)}</span></div>'
            f'{f"<div class=\"pos-body\">{p_body}</div>" if p_body else ""}'
            f"</section>"
        )

    apply_btn = (
        f'<a class="btn btn-primary" href="{html.escape(apply_url, quote=True)}" target="_blank" rel="noopener">Başvuru (e-Devlet)</a>'
        if (apply_url and job.is_active)
        else ""
    )
    meta_badges: list[str] = []
    if iln_no:
        meta_badges.append(f'<span class="badge mono">{iln_no}</span>')
    if ilan_turu:
        meta_badges.append(f'<span class="badge">{ilan_turu}</span>')
    if not job.is_active:
        meta_badges.append('<span class="badge badge-expired">Süresi Dolmuş</span>')

    return f"""<!DOCTYPE html>
<html lang="tr">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>KAMUDAN | {inst} — {title}</title>
<link rel="icon" type="image/svg+xml" href="/static/img/favicon.svg">
<style>
  * {{ box-sizing: border-box; }}
  body {{
    margin: 0;
    background: #F8F9FA;
    color: #111827;
    font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif;
    line-height: 1.55;
  }}
  header {{
    position: sticky;
    top: 0;
    z-index: 20;
    background: #FFFFFF;
    border-bottom: 1px solid #E5E7EB;
    padding: 10px 16px;
  }}
  .header-inner {{
    max-width: 920px;
    margin: 0 auto;
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 12px;
    flex-wrap: wrap;
  }}
  .meta {{ min-width: 0; flex: 1; }}
  .inst {{ font-size: 15px; font-weight: 700; color: #111827; }}
  .sub {{ font-size: 12.5px; color: #4B5563; }}
  .actions {{ display: flex; gap: 6px; flex-wrap: wrap; }}
  .btn {{
    display: inline-block;
    padding: 6px 11px;
    border-radius: 5px;
    font-size: 12.5px;
    font-weight: 500;
    text-decoration: none;
    color: #111827;
    background: #F1F3F5;
    border: 1px solid #D1D5DB;
  }}
  .btn:hover {{ background: #E5E7EB; }}
  .btn-primary {{ background: #1E3A5F; border-color: #1E3A5F; color: #FFFFFF; }}
  .btn-primary:hover {{ background: #152A45; }}
  main {{
    max-width: 920px;
    margin: 18px auto 36px;
    padding: 0 14px;
  }}
  .doc-sheet {{
    background: #FFFFFF;
    border: 1px solid #E5E7EB;
    border-radius: 6px;
    padding: 20px 22px;
  }}
  .badge {{
    display: inline-block;
    padding: 2px 7px;
    font-size: 11.5px;
    font-weight: 600;
    border-radius: 4px;
    background: #EEF2F6;
    color: #1E3A5F;
    border: 1px solid #D1D5DB;
  }}
  .badge-expired {{ background: #FEF2F2; color: #991B1B; border-color: #FECACA; }}
  .mono {{ font-family: ui-monospace, SFMono-Regular, Menlo, monospace; }}
  .date-bar {{
    display: flex;
    flex-wrap: wrap;
    gap: 10px 20px;
    padding: 10px 12px;
    margin: 12px 0 14px;
    background: #F8F9FA;
    border: 1px solid #E5E7EB;
    border-radius: 5px;
    font-size: 13px;
  }}
  .note-bar {{
    font-size: 12px;
    color: #6B7280;
    margin-bottom: 14px;
  }}
  .announcement-body {{
    font-size: 14px;
    color: #1F2937;
    word-break: break-word;
  }}
  .pos-section-title {{
    margin: 22px 0 10px;
    font-size: 15px;
    font-weight: 700;
    border-top: 1px solid #E5E7EB;
    padding-top: 16px;
  }}
  .pos-card {{
    border: 1px solid #E5E7EB;
    border-radius: 5px;
    padding: 12px 14px;
    margin-bottom: 10px;
    background: #F8F9FA;
  }}
  .pos-head {{
    display: flex;
    flex-direction: column;
    gap: 3px;
    font-size: 13.5px;
  }}
  .pos-meta {{ font-size: 12.5px; color: #4B5563; }}
  .pos-body {{
    margin-top: 8px;
    padding-top: 8px;
    border-top: 1px solid #E5E7EB;
    font-size: 13px;
    color: #374151;
  }}
</style>
</head>
<body>
<header>
  <div class="header-inner">
    <div class="meta">
      <div class="inst">{inst}{f" · {birim}" if birim else ""}</div>
      <div class="sub">{title}</div>
    </div>
    <div class="actions">
      {apply_btn}
      <a class="btn" href="{kk_public}" target="_blank" rel="noopener">Kariyer Kapısı (Genel)</a>
      <a class="btn" href="{kk_member}" target="_blank" rel="noopener">Kariyer Kapısı (Üye)</a>
    </div>
  </div>
</header>
<main>
  <article class="doc-sheet">
    <div style="display:flex;gap:6px;flex-wrap:wrap;margin-bottom:8px;">{"".join(meta_badges)}</div>
    <h1 style="margin:0 0 6px;font-size:18px;line-height:1.35;">{title}</h1>
    <div class="date-bar">
      {f"<div><strong>Başlangıç:</strong> {start_str}</div>" if start_str else ""}
      <div><strong>Son Başvuru:</strong> {end_str}</div>
      <div><strong>Kadro / Pozisyon:</strong> {len(job.positions)}</div>
    </div>
    <div class="note-bar">
      Kariyer Kapısı doğrudan linkleri e-Devlet oturum durumunuza göre liste sayfasına yönlendirebildiği için resmî ilan metni aşağıda birebir sunulmuştur.
    </div>
    <div class="announcement-body">{body_html}</div>
    {f'<h2 class="pos-section-title">Alt Pozisyonlar ve Şartlar ({len(job.positions)})</h2>' + "".join(pos_blocks) if pos_blocks else ""}
  </article>
</main>
</body>
</html>"""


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
<title>KAMUDAN | {inst} — {title}</title>
<link rel="icon" type="image/svg+xml" href="/static/img/favicon.svg">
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

    def _find_job_by_id(self, job_id: int) -> Job | None:
        repo = JobRepository(self.db_path)
        for job in repo.list_all_jobs(include_quarantined=False):
            if job.id == job_id:
                return job
        return None

    def _find_sbb_job(self, job_id: int) -> Job | None:
        job = self._find_job_by_id(job_id)
        if job is not None and is_sbb_job(job):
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

                if path in ("/favicon.ico", "/static/img/favicon.svg"):
                    fav_path = Path(__file__).resolve().parent.parent / "web" / "static" / "img" / "favicon.svg"
                    if fav_path.exists():
                        self._send_bytes(
                            HTTPStatus.OK,
                            fav_path.read_bytes(),
                            "image/svg+xml",
                            {"Cache-Control": "public, max-age=86400"},
                        )
                        return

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
                    job = parent._find_job_by_id(job_id)
                    if job is None:
                        self._send_bytes(
                            HTTPStatus.NOT_FOUND,
                            "İlan bulunamadı.".encode("utf-8"),
                            "text/plain; charset=utf-8",
                        )
                        return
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

