"""PDF text extractor and Turkish text cleaner for SBB Kamu İlan advertisements."""

from __future__ import annotations

from dataclasses import dataclass
import io
import logging
from pathlib import Path
import re

from pypdf import PdfReader

logger = logging.getLogger(__name__)

MIN_MEANINGFUL_CHARS = 80

_PAGE_NUM_LINE_RE = re.compile(
    r"^\s*(?:sayfa\s*\d+\s*(?:/|of)\s*\d+|\d+\s*/\s*\d+|[-–—]\s*\d+\s*[-–—]|\d{1,3})\s*$",
    re.IGNORECASE,
)
_MULTI_SPACE_RE = re.compile(r"[ \t\u00a0]+")
_MULTI_BLANK_RE = re.compile(r"\n{3,}")
_HYPHEN_BREAK_RE = re.compile(r"(?<=[A-Za-zÇĞİÖŞÜçğıöşü])-\s*\n\s*(?=[a-zçğıöşü])")


@dataclass(slots=True)
class PdfExtractionResult:
    """Structured result of PDF text extraction."""

    text: str
    page_count: int
    char_count: int
    is_scanned_or_empty: bool
    error: str | None = None


def clean_extracted_pdf_text(raw_text: str) -> str:
    """Clean raw PDF text: normalize spaces, drop standalone page numbers, repair hyphenated line wraps."""
    if not raw_text:
        return ""

    text = raw_text.replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    # Repair word hyphenation split across lines (e.g. "üniversi-\ntelerin" -> "üniversitelerin")
    text = _HYPHEN_BREAK_RE.sub("", text)

    cleaned_lines: list[str] = []
    for line in text.split("\n"):
        norm = _MULTI_SPACE_RE.sub(" ", line).strip()
        if not norm:
            cleaned_lines.append("")
            continue
        if _PAGE_NUM_LINE_RE.match(norm):
            continue
        cleaned_lines.append(norm)

    joined = "\n".join(cleaned_lines)
    joined = _MULTI_BLANK_RE.sub("\n\n", joined).strip()
    return joined


def extract_pdf_text(source: bytes | Path | str) -> PdfExtractionResult:
    """Extract clean UTF-8 Turkish text from PDF bytes or file path without raising on corrupt/scanned PDFs."""
    try:
        if isinstance(source, (Path, str)):
            raw_bytes = Path(source).read_bytes()
        elif isinstance(source, (bytes, bytearray)):
            raw_bytes = bytes(source)
        else:
            return PdfExtractionResult(
                text="",
                page_count=0,
                char_count=0,
                is_scanned_or_empty=True,
                error="Desteklenmeyen PDF kaynak tipi",
            )

        if not raw_bytes or not raw_bytes.lstrip().startswith(b"%PDF"):
            return PdfExtractionResult(
                text="",
                page_count=0,
                char_count=0,
                is_scanned_or_empty=True,
                error="Geçerli PDF başlığı (%PDF) bulunamadı",
            )

        reader = PdfReader(io.BytesIO(raw_bytes))
        if getattr(reader, "is_encrypted", False):
            try:
                reader.decrypt("")
            except Exception:
                return PdfExtractionResult(
                    text="",
                    page_count=len(reader.pages),
                    char_count=0,
                    is_scanned_or_empty=True,
                    error="PDF şifreli",
                )

        pages_text: list[str] = []
        for page in reader.pages:
            try:
                pt = page.extract_text() or ""
                if pt.strip():
                    pages_text.append(pt)
            except Exception as exc:
                logger.warning("PDF sayfa metni okunamadı: %s", type(exc).__name__)

        cleaned = clean_extracted_pdf_text("\n\n".join(pages_text))
        meaningful_chars = len(re.sub(r"\s+", "", cleaned))
        return PdfExtractionResult(
            text=cleaned,
            page_count=len(reader.pages),
            char_count=len(cleaned),
            is_scanned_or_empty=meaningful_chars < MIN_MEANINGFUL_CHARS,
            error=None,
        )
    except Exception as exc:
        logger.warning("PDF ayrıştırma hatası: %s", type(exc).__name__)
        return PdfExtractionResult(
            text="",
            page_count=0,
            char_count=0,
            is_scanned_or_empty=True,
            error=f"{type(exc).__name__}: {exc}",
        )

