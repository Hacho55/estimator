"""Propuestas en DOCX: una unidad por sección Heading 1. Reutiliza el extractor del camino online."""

from __future__ import annotations

from app.attachments.extractor import docx_sections
from app.ingestion.loaders.base import Blob
from app.ingestion.parsers.base import ParsedUnit, ParseError, ParseResult, file_identity


class DocxParser:
    name = "docx"
    version = "1"
    format = "docx"

    def parse(self, blob: Blob) -> ParseResult:
        try:
            doc_title, sections = docx_sections(blob.data)
        except Exception as exc:  # noqa: BLE001 - zip corrupto, límite de tamaño, XML roto…
            raise ParseError("unreadable_docx") from exc
        if not sections:
            raise ParseError("empty_docx")
        stem = file_identity(blob.path)
        units = [
            ParsedUnit(stem, f"sec-{number:04d}", text, {"title": doc_title, "section_title": title})
            for number, (title, text) in enumerate(sections, start=1)
        ]
        return ParseResult(units=units)
