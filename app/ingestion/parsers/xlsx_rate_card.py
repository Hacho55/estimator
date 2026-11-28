"""Tarifas en XLSX: la tabla más su ``valid_from``. Es dato de referencia de la capa CAG, no un Document."""

from __future__ import annotations

import math
from datetime import date, datetime
from io import BytesIO
from pathlib import PurePosixPath

from app.ingestion.cleaning.normalize import canonical_role
from app.ingestion.loaders.base import Blob
from app.ingestion.parsers.base import ParseError, ParseResult

_COLUMNS = {"rate_eur_hour": "rate_eur_hour", "min": "min_eur_hour", "max": "max_eur_hour"}


class XlsxRateCardParser:
    name = "xlsx_rate_card"
    version = "1"
    format = "xlsx"

    def parse(self, blob: Blob) -> ParseResult:
        from openpyxl import load_workbook

        try:
            sheet = load_workbook(BytesIO(blob.data), read_only=True, data_only=True).worksheets[0]
            rows = [list(row) for row in sheet.iter_rows(values_only=True)]
        except Exception as exc:  # noqa: BLE001
            raise ParseError("unreadable_xlsx") from exc
        if not rows:
            raise ParseError("empty_xlsx")
        header = [str(cell).strip().lower() if cell is not None else "" for cell in rows[0]]
        valid_from = _valid_from(rows[0], header)
        if valid_from is None:
            raise ParseError("rate_card_without_valid_from")
        if "role" not in header:
            raise ParseError("rate_card_without_role_column")
        index = {name: header.index(name) for name in ("role", *_COLUMNS) if name in header}
        rates: dict[str, dict[str, float]] = {}
        unknown: list[str] = []
        invalid_rows = 0
        for row in rows[1:]:
            role = row[index["role"]] if index["role"] < len(row) else None
            if not isinstance(role, str) or not role.strip():
                continue
            values = _usable_rates(row, index)
            if values is None:  # Tarifa ausente, cero, negativa o no finita: la fila no sirve.
                invalid_rows += 1
                continue
            if canonical_role(role) is None:
                unknown.append(role.strip())
            rates[role.strip()] = values
        if not rates:
            raise ParseError("no_usable_rates" if invalid_rows else "empty_rate_card")
        reference = {
            "file": PurePosixPath(blob.path).name, "valid_from": valid_from.isoformat(), "rates": rates,
            "unknown_roles": unknown, "invalid_rows": invalid_rows,
        }
        return ParseResult(reference=reference)


def _positive(value: object) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    number = float(value)
    return number if math.isfinite(number) and number > 0 else None


def _usable_rates(row: list, index: dict[str, int]) -> dict[str, float] | None:
    """Tarifas de una fila: ``rate_eur_hour`` obligatoria y las columnas presentes (mín/máx), todas finitas y > 0."""
    values: dict[str, float] = {}
    for source, target in _COLUMNS.items():
        if source not in index:
            continue
        cell = row[index[source]] if index[source] < len(row) else None
        if cell is None and source != "rate_eur_hour":
            continue  # Mín/máx vacíos: sin límite declarado.
        number = _positive(cell)
        if number is None:
            return None
        values[target] = number
    return values if "rate_eur_hour" in values else None


def _valid_from(first_row: list, header: list[str]) -> date | None:
    if "valid_from" not in header:
        return None
    position = header.index("valid_from") + 1
    value = first_row[position] if position < len(first_row) else None
    if isinstance(value, datetime):
        return value.date()
    return value if isinstance(value, date) else None
