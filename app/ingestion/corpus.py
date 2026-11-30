"""Lectura del corpus limpio por id: la única puerta al índice vectorial (ADR 0010)."""

from __future__ import annotations

import re
from pathlib import Path

from app.schemas.ingestion import Document

_SOURCE_NAME = re.compile(r"^[a-z_]+$")
INDEXED_SOURCE = "historical_budgets"


def find_corpus_document(documents_dir: Path, document_id: str) -> Document | None:
    """El documento del corpus con ese id, o ``None``. Solo el histórico, y nunca una ruta que venga del cliente."""
    source_name, sep, _ = document_id.partition(":")
    if not sep or source_name != INDEXED_SOURCE or not _SOURCE_NAME.fullmatch(source_name):
        return None
    path = Path(documents_dir) / f"{source_name}.jsonl"
    if not path.is_file():
        return None
    with path.open(encoding="utf-8", newline="") as handle:
        for line in handle:  # Línea a línea (``newline=""``: solo ``\n`` separa) y se para al encontrarlo.
            if not line.strip() or document_id not in line:  # Descarta rápido lo que no puede ser.
                continue
            document = Document.model_validate_json(line)
            if document.id == document_id:
                return document
    return None
