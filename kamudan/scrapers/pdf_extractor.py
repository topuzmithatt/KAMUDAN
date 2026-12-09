"""PDF text and structural table extractor for SBB Kamu İlan advertisements."""

from __future__ import annotations

from dataclasses import dataclass, field
import io
import logging
from pathlib import Path
import re

from pypdf import PdfReader

from kamudan.repositories.qualification_repository import normalize_tr

try:
    import pdfplumber
except ImportError:  # pragma: no cover - optional fallback
    pdfplumber = None  # type: ignore[assignment]

logger = logging.getLogger(__name__)

MIN_MEANINGFUL_CHARS = 80

_PAGE_NUM_LINE_RE = re.compile(
    r"^\s*(?:sayfa\s*\d+\s*(?:/|of)\s*\d+|\d+\s*/\s*\d+|[-–—]\s*\d+\s*[-–—])\s*$",
    re.IGNORECASE,
)
_MULTI_SPACE_RE = re.compile(r"[ \t\u00a0]+")
_MULTI_BLANK_RE = re.compile(r"\n{3,}")
_HYPHEN_BREAK_RE = re.compile(r"(?<=[A-Za-zÇĞİÖŞÜçğıöşü])-\s*\n\s*(?=[a-zçğıöşü])")

_HEADER_KEYWORDS = (
    "unvan",
    "ünvan",
    "pozisyon",
    "kadro",
    "adet",
    "kontenjan",
    "sayı",
    "nitelik",
    "öğrenim",
    "mezuniyet",
    "kpss",
    "puan",
    "fakülte",
    "bölüm",
    "sıra",
    "sınıf",
    "derece",
    "cinsiyet",
    "alan",
    "grup",
    "branş",
    "kod",
    "açıklama",
    "özel şart",
    "aranan",
    "aranılan",
    "görev",
    "birim",
)

# Columns where vertical cell-merge carry-forward is safe (never carry forward quota or sira_no)
_CARRY_FORWARD_HEADER_HINTS = (
    "unvan",
    "ünvan",
    "pozisyon",
    "kadro",
    "öğrenim",
    "mezuniyet",
    "kpss",
    "puan",
    "fakülte",
    "sınıf",
    "cinsiyet",
    "grup",
    "alan",
    "branş",
    "birim",
)
_NO_CARRY_HEADER_HINTS = (
    "sıra",
    "adet",
    "kontenjan",
    "sayı",
    "nitelik",
    "açıklama",
    "şart",
    "kod",
)


@dataclass(slots=True)
class ExtractedPdfTable:
    """Normalized structural table extracted via pdfplumber (with multi-page merging)."""

    headers: list[str]
    rows: list[list[str]]
    page_start: int
    page_end: int
    raw_column_count: int


@dataclass(slots=True)
class PdfExtractionResult:
    """Structured result of PDF text + structural table extraction."""

    text: str
    page_count: int
    char_count: int
    is_scanned_or_empty: bool
    error: str | None = None
    tables: list[ExtractedPdfTable] = field(default_factory=list)
    ocr_used: bool = False


def _clean_cell(val: str | None) -> str:
    if not val:
        return ""
    s = str(val).replace("\r\n", "\n").replace("\r", "\n").replace("\x00", "")
    s = _HYPHEN_BREAK_RE.sub("", s)
    s = s.replace("\n", " ")
    s = _MULTI_SPACE_RE.sub(" ", s).strip()
    return s


def _header_score(row: list[str]) -> int:
    """Count how many distinct cells in a row look like table column headers."""
    score = 0
    for cell in row:
        c = normalize_tr(cell)
        if not c or len(c) > 65:
            continue
        if any(kw in c for kw in _HEADER_KEYWORDS):
            score += 1
    return score


def _is_banner_row(row: list[str]) -> bool:
    """True when a row spans the table as a single title banner (1 non-empty cell in >=3 cols)."""
    if len(row) < 3:
        return False
    non_empty = [c for c in row if c]
    if len(non_empty) == 1:
        # Banner rows usually have long title text or institution name, not a short column header
        return True
    # Sometimes merged title repeats or leaves only first cell populated
    return False


def _drop_empty_columns(rows: list[list[str]]) -> list[list[str]]:
    if not rows:
        return []
    col_cnt = max(len(r) for r in rows)
    padded = [r + [""] * (col_cnt - len(r)) for r in rows]
    keep_cols = [c for c in range(col_cnt) if any(r[c] for r in padded)]
    if not keep_cols:
        return []
    return [[r[c] for c in keep_cols] for r in padded]


def _normalize_header_sig(headers: list[str]) -> tuple[str, ...]:
    return tuple(re.sub(r"[^a-z0-9çğıöşü]+", "", normalize_tr(h)) for h in headers)


def _is_orphan_continuation_row(row: list[str], headers: list[str]) -> bool:
    """
    Detect a page-break split row where only the wide description/nitelik column has text
    while identity/quota columns are empty.
    """
    if len(row) < 3:
        return False
    non_empty_indices = [i for i, c in enumerate(row) if c]
    if len(non_empty_indices) != 1:
        return False
    idx = non_empty_indices[0]
    h = normalize_tr(headers[idx]) if idx < len(headers) else ""
    # Only merge into previous row if the sole populated cell is the description/qualification column
    # or the rightmost wide text column
    if any(k in h for k in ("nitelik", "açıklama", "şart", "görev", "mezuniyet", "öğrenim", "bölüm")):
        return True
    if idx == len(row) - 1 and len(row[idx]) >= 18:
        return True
    return False


def _is_summary_total_row(row: list[str]) -> bool:
    joined = normalize_tr(" ".join(c for c in row if c))
    if not joined:
        return True
    if re.match(r"^(?:genel\s+)?toplam\b", joined):
        return True
    return False


def _apply_safe_carry_forward(headers: list[str], rows: list[list[str]]) -> list[list[str]]:
    """
    Safely carry forward vertically merged grouping cells from the previous row when
    pdfplumber emits empty strings below a merged cell. Never carries forward quotas or row numbers.
    """
    if not rows or not headers:
        return rows

    carry_cols: set[int] = set()
    for i, h in enumerate(headers):
        hn = normalize_tr(h)
        if not hn:
            continue
        if any(no_k in hn for no_k in _NO_CARRY_HEADER_HINTS):
            continue
        if any(yes_k in hn for yes_k in _CARRY_FORWARD_HEADER_HINTS):
            carry_cols.add(i)

    if not carry_cols:
        return rows

    out: list[list[str]] = []
    for row in rows:
        cur = list(row)
        if out and any(cur):
            prev = out[-1]
            # Only carry forward if this row introduces some new content (e.g. quota, nitelik, alt unvan)
            non_empty_cnt = sum(1 for c in cur if c)
            if non_empty_cnt >= 1:
                for col_idx in carry_cols:
                    if col_idx < len(cur) and col_idx < len(prev) and not cur[col_idx] and prev[col_idx]:
                        cur[col_idx] = prev[col_idx]
        out.append(cur)
    return out


def _fill_horizontal_merged_headers(headers: list[str]) -> list[str]:
    """When a header cell spans multiple columns, pdfplumber leaves right cells empty; inherit from left."""
    out = list(headers)
    for i in range(1, len(out)):
        if not out[i] and out[i - 1]:
            out[i] = out[i - 1]
    return out


def _is_subheader_continuation(row0: list[str], row1: list[str]) -> bool:
    """Detect a 2-row split header (e.g. ['İŞE ALINACAĞI','İŞÇİ','UNVANI','BÖLÜMÜ'] + ['İŞLETME','SAYISI','',''])."""
    if len(row0) != len(row1) or len(row0) < 2:
        return False
    non_empty = [c for c in row1 if c]
    if not non_empty:
        return False
    # Subheader row has at least one empty cell, short tokens only, and NO standalone digits/row numbers
    if len(non_empty) == len(row1):
        return False
    if any(len(c) > 30 or re.search(r"\d", c) for c in non_empty):
        return False
    sub_hints = ("kodu", "sayısı", "türü", "puanı", "işletme", "adedi", "dil", "nitelik", "derece", "alan", "sınıf")
    joined = normalize_tr(" ".join(non_empty))
    return any(h in joined for h in sub_hints)


def extract_pdf_tables(raw_bytes: bytes) -> list[ExtractedPdfTable]:
    """
    Extract structured tables from PDF bytes via pdfplumber, automatically:
    - skipping full-width title banner rows,
    - identifying header rows,
    - merging consecutive multi-page tables with matching column schemas,
    - stitching orphan page-break continuation rows back into the previous row,
    - safely carrying forward vertically merged grouping cells.
    """
    if pdfplumber is None or not raw_bytes or not raw_bytes.lstrip().startswith(b"%PDF"):
        return []

    raw_tables: list[tuple[int, list[list[str]]]] = []
    try:
        with pdfplumber.open(io.BytesIO(raw_bytes)) as pdf:
            for page_idx, page in enumerate(pdf.pages, 1):
                try:
                    page_tables = page.extract_tables() or []
                except Exception:
                    continue
                for tbl in page_tables:
                    if not tbl:
                        continue
                    cleaned = [[_clean_cell(c) for c in row] for row in tbl]
                    cleaned = [r for r in cleaned if any(r)]
                    cleaned = _drop_empty_columns(cleaned)
                    if cleaned and len(cleaned[0]) >= 2:
                        raw_tables.append((page_idx, cleaned))
    except Exception as exc:
        logger.warning("pdfplumber tablo çıkarımı başarısız: %s", type(exc).__name__)
        return []

    merged: list[ExtractedPdfTable] = []

    for page_idx, rows in raw_tables:
        # Strip leading banner rows (e.g. merged institution title row above header)
        work = list(rows)
        while len(work) >= 2 and _is_banner_row(work[0]) and _header_score(work[0]) < 2:
            work.pop(0)
        if not work:
            continue

        col_cnt = len(work[0])
        first_score = _header_score(work[0])

        # Try merging into previous table if consecutive page & compatible column count
        if merged:
            prev = merged[-1]
            same_or_next_page = page_idx in (prev.page_end, prev.page_end + 1)
            first_row_norm = normalize_tr(" ".join(work[0]))
            is_different_section = any(
                k in first_row_norm
                for k in ("değerlendirme bileşen", "hesaplama yöntem", "ağırlık", "sınav konu", "yazılı sınav", "sözlü sınav")
            )
            if same_or_next_page and col_cnt == prev.raw_column_count and not is_different_section:
                prev_sig = _normalize_header_sig(prev.headers)
                first_sig = _normalize_header_sig(work[0])
                is_repeated_header = first_sig == prev_sig and first_score >= 2
                is_continuation_data = first_score < 2
                if is_repeated_header or is_continuation_data:
                    cont_rows = work[1:] if is_repeated_header else work
                    for r in cont_rows:
                        if _is_summary_total_row(r):
                            continue
                        if prev.rows and _is_orphan_continuation_row(r, prev.headers):
                            for ci, val in enumerate(r):
                                if val and ci < len(prev.rows[-1]):
                                    prev.rows[-1][ci] = (prev.rows[-1][ci] + " " + val).strip()
                        else:
                            prev.rows.append(r)
                    prev.page_end = page_idx
                    continue

        # Detect header row within first 2 rows
        header_idx = 0
        if len(work) >= 2 and first_score < 2 and _header_score(work[1]) >= 2:
            header_idx = 1

        headers = list(work[header_idx])
        data_start = header_idx + 1
        # Merge 2-row split header if row immediately below is a sub-header continuation
        if data_start < len(work) and _is_subheader_continuation(headers, work[data_start]):
            sub = work[data_start]
            headers = [
                f"{headers[i]} {sub[i]}".strip() if sub[i] else headers[i]
                for i in range(len(headers))
            ]
            data_start += 1
        if _header_score(headers) >= 2:
            headers = _fill_horizontal_merged_headers(headers)

        data_rows_raw = work[data_start:]
        if not data_rows_raw:
            continue

        data_rows: list[list[str]] = []
        for r in data_rows_raw:
            if _is_summary_total_row(r):
                continue
            if data_rows and _is_orphan_continuation_row(r, headers):
                for ci, val in enumerate(r):
                    if val and ci < len(data_rows[-1]):
                        data_rows[-1][ci] = (data_rows[-1][ci] + " " + val).strip()
            else:
                data_rows.append(r)

        if not data_rows:
            continue

        merged.append(
            ExtractedPdfTable(
                headers=headers,
                rows=data_rows,
                page_start=page_idx,
                page_end=page_idx,
                raw_column_count=col_cnt,
            )
        )

    # Apply safe vertical carry-forward after multi-page merging is complete
    for tbl in merged:
        if _header_score(tbl.headers) >= 2:
            tbl.rows = _apply_safe_carry_forward(tbl.headers, tbl.rows)

    return merged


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


def extract_pdf_text(
    source: bytes | Path | str,
    extract_tables: bool = True,
    enable_ocr: bool = True,
) -> PdfExtractionResult:
    """Extract clean UTF-8 Turkish text and structured tables (with automatic OCR fallback) from PDF."""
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
        is_scanned = meaningful_chars < MIN_MEANINGFUL_CHARS
        ocr_used = False

        if is_scanned and enable_ocr and len(reader.pages) > 0:
            from kamudan.scrapers.pdf_ocr import ocr_pdf_bytes

            ocr_raw, _backend = ocr_pdf_bytes(raw_bytes)
            if ocr_raw.strip():
                ocr_cleaned = clean_extracted_pdf_text(ocr_raw)
                ocr_meaningful = len(re.sub(r"\s+", "", ocr_cleaned))
                if ocr_meaningful >= MIN_MEANINGFUL_CHARS:
                    cleaned = ocr_cleaned
                    meaningful_chars = ocr_meaningful
                    is_scanned = False
                    ocr_used = True

        tables = (
            extract_pdf_tables(raw_bytes)
            if (extract_tables and not is_scanned and not ocr_used)
            else []
        )

        return PdfExtractionResult(
            text=cleaned,
            page_count=len(reader.pages),
            char_count=len(cleaned),
            is_scanned_or_empty=is_scanned,
            error=None,
            tables=tables,
            ocr_used=ocr_used,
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
