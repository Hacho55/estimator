"""Presupuestos históricos: JSON crudo tal como lo exporta el CRM. No limpia: devuelve diccionarios."""

from __future__ import annotations

import json

from app.ingestion.loaders.base import Blob
from app.ingestion.parsers.base import ParseError, ParseResult


class BudgetJsonParser:
    name = "budget_json"
    version = "1"
    format = "json"

    def parse(self, blob: Blob) -> ParseResult:
        try:
            data = json.loads(blob.data.decode("utf-8-sig"))
        except (UnicodeDecodeError, ValueError) as exc:
            raise ParseError("invalid_json") from exc
        items = data if isinstance(data, list) else [data]
        return ParseResult(records=items)  # Lo que no sea un objeto lo rechaza la limpieza.
