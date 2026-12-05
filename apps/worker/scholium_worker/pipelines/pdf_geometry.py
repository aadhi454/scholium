"""PyMuPDF PDF extraction preserving 1-based pages and normalized bounding-box geometry."""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field

import pymupdf

MIN_PAGE_TEXT_CHARS = 20

_HEADING_PREFIX = re.compile(r"^(chapter|unit|section|part|module|topic)\b", re.IGNORECASE)
_NUMBERED_HEADING = re.compile(r"^\d+(?:\.\d+){0,3}\s+\S")
_ALLCAPS_HEADING = re.compile(r"^[A-Z][A-Z0-9 &'()\-:/]{3,70}$")


class PDFValidationError(ValueError):
    """Typed validation error for invalid, encrypted, or empty PDFs."""


@dataclass(frozen=True)
class TextLineSpan:
    """One extracted line of text with its normalized [x0, y0, x1, y1] rect on the page."""

    text: str
    char_start: int
    char_end: int
    bbox: list[float]  # [x0, y0, x1, y1] normalized in [0.0, 1.0]
    is_heading: bool = False


@dataclass(frozen=True)
class ExtractedPageGeometry:
    page_number: int
    text: str
    lines: tuple[TextLineSpan, ...]
    is_empty: bool
    image_only: bool
    headings: tuple[str, ...] = ()


@dataclass(frozen=True)
class ExtractedPDF:
    filename: str
    sha256: str
    file_size_bytes: int
    page_count: int
    pages: tuple[ExtractedPageGeometry, ...]
    empty_pages: tuple[int, ...] = ()
    image_only_pages: tuple[int, ...] = ()
    sections: tuple[str, ...] = field(default_factory=tuple)


def validate_pdf_bytes(data: bytes, *, filename: str, max_upload_mb: int) -> None:
    if not filename.lower().endswith(".pdf"):
        raise PDFValidationError("Only .pdf files are supported.")
    if not data:
        raise PDFValidationError("Uploaded PDF is empty.")
    if len(data) > max_upload_mb * 1024 * 1024:
        raise PDFValidationError(f"PDF exceeds the {max_upload_mb} MB limit.")
    if b"%PDF-" not in data[:1024]:
        raise PDFValidationError("File does not have a valid %PDF- header.")


def _dominant_font_size(blocks: list[dict]) -> float:
    counts: dict[float, int] = {}
    for block in blocks:
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            for span in line.get("spans", []):
                txt = str(span.get("text", "")).strip()
                if not txt:
                    continue
                size = round(float(span.get("size", 0.0)) * 2) / 2
                counts[size] = counts.get(size, 0) + len(txt)
    return max(counts.items(), key=lambda kv: kv[1])[0] if counts else 0.0


def _is_heading_line(text: str, max_size: float, bold: bool, body_size: float) -> bool:
    if len(text) < 3 or len(text) > 110:
        return False
    if sum(c.isalpha() for c in text) < 3:
        return False
    pattern = bool(
        _HEADING_PREFIX.match(text) or _NUMBERED_HEADING.match(text) or _ALLCAPS_HEADING.match(text)
    )
    larger = body_size > 0 and max_size >= body_size * 1.12
    strong_bold = bold and body_size > 0 and max_size >= body_size * 0.95
    if not (pattern or larger or strong_bold):
        return False
    if text.endswith((".", ",", ";")) and not pattern:
        return False
    return not (len(text.split()) > 16 and not pattern)


def extract_pdf_with_geometry(
    data: bytes, *, filename: str, max_upload_mb: int = 50
) -> ExtractedPDF:
    """Extract page text and normalized line bounding boxes from raw PDF bytes."""
    validate_pdf_bytes(data, filename=filename, max_upload_mb=max_upload_mb)
    sha256 = hashlib.sha256(data).hexdigest()

    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as exc:
        raise PDFValidationError("Uploaded file is not a readable PDF.") from exc

    try:
        if doc.needs_pass:
            raise PDFValidationError("Encrypted/password-protected PDFs are not supported.")
        if doc.page_count <= 0:
            raise PDFValidationError("PDF contains zero pages.")

        pages: list[ExtractedPageGeometry] = []
        empty_pages: list[int] = []
        image_only_pages: list[int] = []
        all_sections: list[str] = []

        for page_num, page in enumerate(doc, start=1):
            rect = page.rect
            pw = float(rect.width) or 1.0
            ph = float(rect.height) or 1.0

            page_dict = page.get_text("dict", sort=True)
            blocks = page_dict.get("blocks", [])
            body_size = _dominant_font_size(blocks)

            line_spans: list[TextLineSpan] = []
            page_headings: list[str] = []
            text_parts: list[str] = []
            cursor = 0

            for block in blocks:
                if block.get("type") != 0:
                    continue
                for line in block.get("lines", []):
                    spans = line.get("spans", [])
                    line_text = "".join(str(s.get("text", "")) for s in spans).strip()
                    if not line_text:
                        continue
                    bbox_raw = line.get("bbox", (0.0, 0.0, 0.0, 0.0))
                    norm_bbox = [
                        round(max(0.0, min(1.0, float(bbox_raw[0]) / pw)), 4),
                        round(max(0.0, min(1.0, float(bbox_raw[1]) / ph)), 4),
                        round(max(0.0, min(1.0, float(bbox_raw[2]) / pw)), 4),
                        round(max(0.0, min(1.0, float(bbox_raw[3]) / ph)), 4),
                    ]
                    max_size = max((float(s.get("size", 0.0)) for s in spans), default=0.0)
                    bold = any(
                        "bold" in str(s.get("font", "")).lower()
                        or bool(int(s.get("flags", 0)) & 16)
                        for s in spans
                    )
                    is_heading = _is_heading_line(line_text, max_size, bold, body_size)
                    if is_heading:
                        page_headings.append(line_text)
                        if line_text not in all_sections:
                            all_sections.append(line_text)

                    if text_parts:
                        text_parts.append("\n")
                        cursor += 1
                    start = cursor
                    text_parts.append(line_text)
                    cursor += len(line_text)
                    line_spans.append(
                        TextLineSpan(
                            text=line_text,
                            char_start=start,
                            char_end=cursor,
                            bbox=norm_bbox,
                            is_heading=is_heading,
                        )
                    )

            full_text = "".join(text_parts).strip()
            is_empty = len(full_text) < MIN_PAGE_TEXT_CHARS
            has_images = bool(page.get_images(full=True))
            image_only = is_empty and has_images

            if is_empty:
                empty_pages.append(page_num)
                if image_only:
                    image_only_pages.append(page_num)

            pages.append(
                ExtractedPageGeometry(
                    page_number=page_num,
                    text=full_text,
                    lines=tuple(line_spans),
                    is_empty=is_empty,
                    image_only=image_only,
                    headings=tuple(page_headings),
                )
            )

        if all(p.is_empty for p in pages):
            raise PDFValidationError(
                "No extractable text found in PDF (possibly scanned images; OCR is not enabled in MVP)."
            )

        return ExtractedPDF(
            filename=filename,
            sha256=sha256,
            file_size_bytes=len(data),
            page_count=len(pages),
            pages=tuple(pages),
            empty_pages=tuple(empty_pages),
            image_only_pages=tuple(image_only_pages),
            sections=tuple(all_sections),
        )
    finally:
        doc.close()
