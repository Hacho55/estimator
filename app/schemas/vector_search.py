"""Contratos del almacén vectorial (sesión 8, ADR 0010): ingesta de un documento del corpus."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.ingestion import Document


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IngestRequest(_Strict):
    source_path: str = Field(max_length=512, pattern=r"^historical_budgets:[A-Za-z0-9._:-]+$")  # Id del documento en el corpus: nada de rutas ni NUL.
    document_type: Literal["historical_budget"]
    content: Document


class IngestResponse(_Strict):
    document_id: int
    chunks_created: int
    embedding_dimension: int
    ingestion_time_ms: int


class DuplicateDocumentResponse(_Strict):
    """409 literal del enunciado."""

    detail: Literal["Document already ingested"] = "Document already ingested"
    document_id: int
