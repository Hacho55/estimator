"""Contrato de los loaders: entregan bytes con un nombre relativo, sin interpretarlos."""

from __future__ import annotations

from collections.abc import Iterator
from dataclasses import dataclass
from typing import Protocol

from app.schemas.ingestion import CatalogSource


class LoaderError(Exception):
    """La fuente no se pudo leer. ``code`` acaba como ``error_code`` del job."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


@dataclass(frozen=True)
class Blob:
    path: str  # Relativa a la fuente; nunca absoluta.
    data: bytes


class Loader(Protocol):
    def load(self, source: CatalogSource) -> Iterator[Blob]: ...
