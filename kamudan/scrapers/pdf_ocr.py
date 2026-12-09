"""Cross-platform OCR fallback for scanned / image-only SBB PDF advertisements."""

from __future__ import annotations

import logging
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

logger = logging.getLogger(__name__)

_WIN_OCR_PS = r"""
param([string[]]$Files)
$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
Add-Type -AssemblyName System.Runtime.WindowsRuntime
[Windows.Storage.StorageFile, Windows.Storage, ContentType=WindowsRuntime] | Out-Null
[Windows.Graphics.Imaging.BitmapDecoder, Windows.Graphics.Imaging, ContentType=WindowsRuntime] | Out-Null
[Windows.Media.Ocr.OcrEngine, Windows.Media.Ocr, ContentType=WindowsRuntime] | Out-Null
[Windows.Globalization.Language, Windows.Globalization, ContentType=WindowsRuntime] | Out-Null

$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]

function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    return $netTask.Result
}

$lang = [Windows.Globalization.Language]::new("tr")
$engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromLanguage($lang)
if (-not $engine) {
    $engine = [Windows.Media.Ocr.OcrEngine]::TryCreateFromUserProfileLanguages()
}
if (-not $engine) {
    throw "No Windows OCR engine available"
}

foreach ($f in $Files) {
    $sf = Await ([Windows.Storage.StorageFile]::GetFileFromPathAsync($f)) ([Windows.Storage.StorageFile])
    $stream = Await ($sf.OpenAsync([Windows.Storage.FileAccessMode]::Read)) ([Windows.Storage.Streams.IRandomAccessStream])
    try {
        $decoder = Await ([Windows.Graphics.Imaging.BitmapDecoder]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
        $bmp = Await ($decoder.GetSoftwareBitmapAsync()) ([Windows.Graphics.Imaging.SoftwareBitmap])
        $res = Await ($engine.RecognizeAsync($bmp)) ([Windows.Media.Ocr.OcrResult])
        Write-Output "===KAMUDAN_OCR_PAGE==="
        foreach ($line in $res.Lines) {
            Write-Output $line.Text
        }
    } finally {
        $stream.Dispose()
    }
}
"""


def _render_pdf_pages_to_pngs(raw_bytes: bytes, out_dir: Path, max_pages: int = 15) -> list[Path]:
    """Render PDF bytes to crisp temporary PNGs via pypdfium2 + PIL."""
    try:
        import pypdfium2
    except ImportError:
        logger.debug("pypdfium2 not installed; skipping scanned PDF rendering.")
        return []

    paths: list[Path] = []
    doc = pypdfium2.PdfDocument(raw_bytes)
    try:
        page_total = min(len(doc), max(1, int(max_pages)))
        for idx in range(page_total):
            page = doc[idx]
            try:
                bitmap = page.render(scale=2.5)
                pil_img = bitmap.to_pil()
                out_path = out_dir / f"page_{idx:02d}.png"
                pil_img.save(str(out_path))
                paths.append(out_path)
            finally:
                page.close()
    finally:
        doc.close()
    return paths


def _ocr_with_tesseract(image_paths: list[Path]) -> str:
    """Run Tesseract CLI (Linux/Docker/optional Windows) across rendered PNG pages."""
    exe = shutil.which("tesseract")
    if not exe:
        return ""

    page_texts: list[str] = []
    for img_path in image_paths:
        text = ""
        for lang_args in (["-l", "tur", "--psm", "6"], ["--psm", "6"]):
            try:
                proc = subprocess.run(
                    [exe, str(img_path), "stdout", *lang_args],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=20,
                )
                if proc.returncode == 0 and proc.stdout.strip():
                    text = proc.stdout.strip()
                    break
            except (OSError, subprocess.SubprocessError):
                break
        if text:
            page_texts.append(text)
    return "\n\n".join(page_texts)


def _ocr_with_windows_media_ocr(image_paths: list[Path], work_dir: Path) -> str:
    """Run built-in Windows 10/11 Turkish OCR (WinRT Windows.Media.Ocr) on rendered PNGs."""
    if sys.platform != "win32" or not image_paths:
        return ""

    ps_file = work_dir / "kamudan_ocr.ps1"
    ps_file.write_text(_WIN_OCR_PS, encoding="utf-8")
    try:
        proc = subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                str(ps_file),
                *[str(p) for p in image_paths],
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=90,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        logger.warning("Windows OCR çalıştırılamadı: %s", type(exc).__name__)
        return ""

    if proc.returncode != 0:
        logger.warning("Windows OCR çıkış kodu %s", proc.returncode)
        return ""

    pages = [p.strip() for p in proc.stdout.split("===KAMUDAN_OCR_PAGE===") if p.strip()]
    return "\n\n".join(pages)


def ocr_pdf_bytes(raw_bytes: bytes, max_pages: int = 15) -> tuple[str, str | None]:
    """
    Attempt OCR on scanned/image-only PDF bytes.
    Returns `(extracted_text, backend_name)` or `("", None)`. Never raises.
    """
    if not raw_bytes:
        return "", None
    try:
        with tempfile.TemporaryDirectory() as tmp_str:
            tmp_dir = Path(tmp_str)
            images = _render_pdf_pages_to_pngs(raw_bytes, tmp_dir, max_pages=max_pages)
            if not images:
                return "", None

            if shutil.which("tesseract"):
                txt = _ocr_with_tesseract(images)
                if txt.strip():
                    return txt, "tesseract"

            if sys.platform == "win32":
                txt = _ocr_with_windows_media_ocr(images, tmp_dir)
                if txt.strip():
                    return txt, "windows_media_ocr"
    except Exception as exc:
        logger.warning("PDF OCR beklenmedik hata: %s", type(exc).__name__)
    return "", None
