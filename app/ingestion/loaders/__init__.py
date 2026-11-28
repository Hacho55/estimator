"""Loaders de la ingesta: de dónde salen los bytes."""

from __future__ import annotations

from app.ingestion.loaders.base import Blob, Loader, LoaderError
from app.ingestion.loaders.filesystem import FilesystemLoader
from app.ingestion.loaders.http import HttpBudgetLoader
from app.schemas.ingestion import CatalogSource


def loader_for(source: CatalogSource) -> Loader:
    """Loader según el tipo de fuente del catálogo. ``python_module`` y ``runtime`` no se ingieren."""
    if source.kind == "filesystem":
        return FilesystemLoader()
    if source.kind == "http":
        return HttpBudgetLoader()
    raise LoaderError("unsupported_kind", f"la ingesta no sabe leer fuentes de tipo {source.kind}")


__all__ = ["Blob", "FilesystemLoader", "HttpBudgetLoader", "Loader", "LoaderError", "loader_for"]
