"""Unit tests for PDF geometry extraction and page-bounded chunking."""

from __future__ import annotations

import pytest

from scholium_worker.pipelines.chunker import chunk_pdf_with_geometry
from scholium_worker.pipelines.pdf_geometry import PDFValidationError, extract_pdf_with_geometry
from tests.conftest import make_test_pdf


def test_extract_pdf_preserves_pages_and_normalized_bboxes() -> None:
    pdf_bytes = make_test_pdf(
        [
            (
                "1.1 Virtual Memory Basics",
                "Virtual memory separates logical addresses used by a process from physical RAM frames. "
                "A page table maps virtual page numbers to physical frame numbers.",
            ),
            (
                "1.2 Demand Paging",
                "Demand paging loads pages into physical memory only when a page fault occurs during execution.",
            ),
        ]
    )
    extracted = extract_pdf_with_geometry(pdf_bytes, filename="os_notes.pdf")
    assert extracted.page_count == 2
    assert "1.1 Virtual Memory Basics" in extracted.sections
    assert "1.2 Demand Paging" in extracted.sections

    chunks = chunk_pdf_with_geometry(extracted, chunk_size=400, chunk_overlap=50)
    assert len(chunks) >= 2
    for ch in chunks:
        assert 1 <= ch.page_number <= 2
        assert ch.bboxes, "Every chunk must carry PDF bounding-box coordinates"
        for rect in ch.bboxes:
            assert len(rect) == 4
            assert all(0.0 <= coord <= 1.0 for coord in rect)
            assert rect[2] > rect[0] and rect[3] > rect[1]


def test_rejects_encrypted_and_invalid_pdfs() -> None:
    encrypted = make_test_pdf([("Title", "Secret text")], encrypt=True)
    with pytest.raises(PDFValidationError, match="Encrypted"):
        extract_pdf_with_geometry(encrypted, filename="locked.pdf")

    with pytest.raises(PDFValidationError, match="valid %PDF-"):
        extract_pdf_with_geometry(b"not a pdf", filename="fake.pdf")

    with pytest.raises(PDFValidationError, match=".pdf"):
        extract_pdf_with_geometry(b"%PDF-1.4", filename="notes.txt")
