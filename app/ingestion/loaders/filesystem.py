"""Loader de disco: ficheros bajo ``INGESTION_DATA_ROOT/location``, filtrados por formato."""

from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path

from app.config import get_settings
from app.ingestion.loaders.base import Blob, LoaderError
from app.schemas.ingestion import CatalogSource

SUFFIXES: dict[str, frozenset[str]] = {
    "json": frozenset({".json"}),
    "txt": frozenset({".txt"}),
    "md": frozenset({".md"}),
    "docx": frozenset({".docx"}),
    "pdf": frozenset({".pdf"}),
    "xlsx": frozenset({".xlsx"}),
    "csv": frozenset({".csv"}),
    "xml": frozenset({".xml"}),
    "yaml": frozenset({".yaml", ".yml"}),
}


def _allowed(fmt: str) -> frozenset[str]:
    if fmt == "mixed":
        return frozenset().union(*SUFFIXES.values())
    return SUFFIXES.get(fmt, frozenset())


class FilesystemLoader:
    def __init__(self, root: str | Path | None = None) -> None:
        self._root = Path(root if root is not None else get_settings().INGESTION_DATA_ROOT)

    def _folder(self, location: str) -> Path:
        root = self._root.resolve()
        folder = (root / location).resolve()
        if Path(location).is_absolute() or not folder.is_relative_to(root):
            raise LoaderError("location_outside_root", "la ubicación de la fuente sale de INGESTION_DATA_ROOT")
        if not folder.is_dir():
            raise LoaderError("location_missing", f"no existe la carpeta de la fuente: {location}")
        return folder

    def load(self, source: CatalogSource) -> Iterator[Blob]:
        root = self._root.resolve()
        folder = self._folder(source.location)
        suffixes = _allowed(source.format)
        for path in sorted(folder.rglob("*")):
            if not path.is_file() or path.suffix.lower() not in suffixes:
                continue
            real = path.resolve()
            if not real.is_relative_to(root):  # Un enlace simbólico no puede sacar ficheros de la raíz.
                raise LoaderError("location_outside_root", f"{path.name} apunta fuera de INGESTION_DATA_ROOT")
            yield Blob(path=path.relative_to(folder).as_posix(), data=real.read_bytes())
