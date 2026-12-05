"""Page-bounded chunking that preserves section titles and merged line bounding boxes."""

from __future__ import annotations

from dataclasses import dataclass

from scholium_worker.pipelines.pdf_geometry import ExtractedPDF, TextLineSpan


@dataclass(frozen=True)
class GeometryChunk:
    page_number: int
    chunk_index: int
    section_title: str | None
    content: str
    bboxes: list[list[float]]


def _split_spans(text: str, chunk_size: int, chunk_overlap: int) -> list[tuple[int, int]]:
    length = len(text)
    if length <= chunk_size:
        return [(0, length)]
    spans: list[tuple[int, int]] = []
    start = 0
    while start < length:
        hard_end = min(start + chunk_size, length)
        end = hard_end
        if hard_end < length:
            min_bound = start + max(int(chunk_size * 0.55), chunk_size - chunk_overlap)
            for sep in ("\n\n", ". ", "! ", "? ", "\n"):
                idx = text.rfind(sep, min_bound, hard_end)
                if idx >= 0:
                    end = idx + len(sep)
                    break
            if end <= start:
                end = hard_end
        spans.append((start, end))
        if end >= length:
            break
        next_start = max(end - chunk_overlap, start + 1)
        while (
            0 < next_start < end and text[next_start - 1].isalnum() and text[next_start].isalnum()
        ):
            next_start += 1
        if next_start >= end:
            next_start = start + 1
        start = next_start
    return spans


def _merge_line_bboxes(
    lines: tuple[TextLineSpan, ...], abs_start: int, abs_end: int
) -> list[list[float]]:
    """Collect overlapping line bounding boxes and coalesce adjacent vertically aligned lines."""
    matched = [ln.bbox for ln in lines if ln.char_end > abs_start and ln.char_start < abs_end]
    if not matched:
        return []
    # Keep compact per-line rects (capped at 16 for JSON compactness) or coalesce slightly
    if len(matched) <= 12:
        return matched
    # Coalesce consecutive lines into blocks of ~3 lines to keep payloads crisp
    grouped: list[list[float]] = []
    for i in range(0, len(matched), 3):
        grp = matched[i : i + 3]
        grouped.append(
            [
                min(b[0] for b in grp),
                min(b[1] for b in grp),
                max(b[2] for b in grp),
                max(b[3] for b in grp),
            ]
        )
    return grouped


def chunk_pdf_with_geometry(
    extracted: ExtractedPDF,
    *,
    chunk_size: int = 900,
    chunk_overlap: int = 150,
) -> list[GeometryChunk]:
    """Produce page-bounded chunks with bounding-box overlays for PDF highlighting."""
    chunks: list[GeometryChunk] = []
    idx = 0
    active_section: str | None = None

    for page in extracted.pages:
        if page.is_empty or not page.text:
            continue

        # Split page into heading-delimited segments
        segments: list[tuple[int, int, str | None]] = []
        cursor = 0
        current_sec = active_section
        for ln in page.lines:
            if ln.is_heading:
                if ln.char_start > cursor:
                    segments.append((cursor, ln.char_start, current_sec))
                current_sec = ln.text
                cursor = ln.char_start
        if cursor < len(page.text):
            segments.append((cursor, len(page.text), current_sec))
        if not segments:
            segments.append((0, len(page.text), active_section))

        for seg_start, seg_end, sec_title in segments:
            seg_text = page.text[seg_start:seg_end]
            if not seg_text.strip():
                continue
            for rel_start, rel_end in _split_spans(seg_text, chunk_size, chunk_overlap):
                raw_slice = seg_text[rel_start:rel_end]
                stripped = raw_slice.strip()
                if not stripped:
                    continue
                lead = len(raw_slice) - len(raw_slice.lstrip())
                trail = len(raw_slice) - len(raw_slice.rstrip())
                abs_start = seg_start + rel_start + lead
                abs_end = seg_start + rel_end - trail
                bboxes = _merge_line_bboxes(page.lines, abs_start, abs_end)
                chunks.append(
                    GeometryChunk(
                        page_number=page.page_number,
                        chunk_index=idx,
                        section_title=sec_title,
                        content=stripped,
                        bboxes=bboxes,
                    )
                )
                idx += 1

        if page.headings:
            active_section = page.headings[-1]

    return chunks
