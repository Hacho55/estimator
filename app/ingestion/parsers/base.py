"""Contrato de los parsers y registro: un parser por formato, error si se registran dos."""

from __future__ import annotations

import posixpath
from dataclasses import dataclass, field
from typing import Any, Protocol

from app.ingestion.loaders.base import Blob


def file_identity(path: str) -> str:
    """Identidad de un fichero para los ids derivados de la ruta: relativa a la fuente, normalizada y sin extensión.

    Con solo el nombre (``stem``), ``a/acta.pdf`` y ``b/acta.pdf`` colapsaban en el mismo documento.
    """
    normalized = posixpath.normpath(path.replace("\\", "/")).lstrip("/")
    return posixpath.splitext(normalized)[0]


class ParseError(Exception):
    """Un fichero no se pudo interpretar. Se anota en el informe y la ingesta sigue con el resto."""

    def __init__(self, code: str, message: str = "") -> None:
        super().__init__(message or code)
        self.code = code


@dataclass
class ParsedUnit:
    """Una unidad de texto con su procedencia: un turno, una página, una sección.

    ``metadata`` son *propuestas* para ``DocumentMetadata`` (título, página, sector, ``extra``…).
    Los campos del catálogo los pone el normalizador después y pisan cualquier valor que traiga.
    """

    original_id: str  # Id en el origen (TR-…, nombre de fichero). Se vuelve opaco al normalizar.
    part: str  # Sufijo del id del Document: ``turn-0001``, ``page-0002``, ``sec-0003``.
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Rejection:
    path: str
    code: str


@dataclass
class ParseResult:
    records: list[dict[str, Any]] = field(default_factory=list)  # Presupuestos crudos (sin limpiar).
    units: list[ParsedUnit] = field(default_factory=list)
    rejections: list[Rejection] = field(default_factory=list)
    reference: dict[str, Any] | None = None  # Datos de referencia de la capa CAG (tarifas).


class Parser(Protocol):
    name: str
    version: str
    format: str  # Formato del catálogo que atiende: ``json``, ``txt``, ``docx``…

    def parse(self, blob: Blob) -> ParseResult: ...


class ParserRegistry:
    def __init__(self) -> None:
        self._by_format: dict[str, Parser] = {}

    def register(self, parser: Parser) -> None:
        if parser.format in self._by_format:
            raise ValueError(f"ya hay un parser para el formato '{parser.format}': {self._by_format[parser.format].name}")
        self._by_format[parser.format] = parser

    def for_format(self, fmt: str) -> Parser | None:
        return self._by_format.get(fmt)

    def formats(self) -> list[str]:
        return sorted(self._by_format)
