"""Parsers de la ingesta: bytes a unidades de texto, registros crudos o datos de referencia."""

from __future__ import annotations

from app.ingestion.parsers.base import ParsedUnit, ParseError, Parser, ParseResult, ParserRegistry, Rejection
from app.ingestion.parsers.budget_json import BudgetJsonParser
from app.ingestion.parsers.docx import DocxParser
from app.ingestion.parsers.pdf import PdfParser
from app.ingestion.parsers.transcript_txt import TranscriptTxtParser
from app.ingestion.parsers.xlsx_rate_card import XlsxRateCardParser


def default_registry() -> ParserRegistry:
    registry = ParserRegistry()
    for parser in (BudgetJsonParser(), TranscriptTxtParser(), DocxParser(), PdfParser(), XlsxRateCardParser()):
        registry.register(parser)
    return registry


__all__ = ["ParseError", "ParseResult", "ParsedUnit", "Parser", "ParserRegistry", "Rejection", "default_registry"]
