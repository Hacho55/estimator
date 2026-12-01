"""Contratos del almacén vectorial (sesión 8, ADR 0010): ingesta de un documento del corpus."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.schemas.ingestion import Document


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class IngestRequest(_Strict):
    source_path: str = Field(
        max_length=512,
        pattern=r"^historical_budgets:[A-Za-z0-9._:-]+$",  # Id del documento en el corpus: nada de rutas ni NUL.
        description="Id del documento en el corpus limpio: el campo `id` de su línea en el JSONL (`historical_budgets:…`).",
    )
    document_type: Literal["historical_budget"] = Field(description="Siempre `historical_budget`.")
    content: Document = Field(description="El documento entero, tal como está en el JSONL del corpus limpio.")


class IngestResponse(_Strict):
    document_id: int
    chunks_created: int
    embedding_dimension: int
    ingestion_time_ms: int


class DuplicateDocumentResponse(_Strict):
    """409 literal del enunciado."""

    detail: Literal["Document already ingested"] = "Document already ingested"
    document_id: int


class ServiceTokenErrorResponse(BaseModel):
    """401/503 del token de servicio: ``{"error": "unauthorized" | "ingestion_disabled"}``, sin ``detail``."""

    error: Literal["unauthorized", "ingestion_disabled"]


class SearchRequest(_Strict):
    query: str = Field(max_length=2000, description="Qué buscas, en lenguaje natural.")
    k: int = Field(default=5, strict=True, ge=1, le=50, description="Cuántos resultados devolver, de 1 a 50.")

    @field_validator("query")
    @classmethod
    def not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("la consulta no puede estar vacía")
        return value


class SearchResult(_Strict):
    chunk_id: int
    document_id: int
    chunk_type: str
    content: str
    distance: float
    metadata: dict[str, Any]


class SearchResponse(_Strict):
    query: str
    k: int
    search_time_ms: int
    results: list[SearchResult]
