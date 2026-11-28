"""Contratos en PDF: una unidad por página. Un PDF sin capa de texto (escaneo) se rechaza (ADR 0001)."""

from __future__ import annotations

from app.attachments.extractor import pdf_pages
from app.ingestion.loaders.base import Blob
from app.ingestion.parsers.base import ParsedUnit, ParseError, ParseResult, Rejection, file_identity


class PdfParser:
    name = "pdf"
    version = "1"
    format = "pdf"

    def parse(self, blob: Blob) -> ParseResult:
        try:
            pages = pdf_pages(blob.data)
        except Exception as exc:  # noqa: BLE001 - PDF corrupto o cifrado.
            raise ParseError("unreadable_pdf") from exc
        if not pages:
            return ParseResult(rejections=[Rejection(blob.path, "scanned_pdf_rejected")])
        stem = file_identity(blob.path)
        return ParseResult(units=[ParsedUnit(stem, f"page-{number:04d}", text, {"page_number": number}) for number, text in pages])
