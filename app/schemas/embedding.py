"""Contratos de los embeddings (sesión 7, F2)."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.chunking import Chunk


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class EmbeddingIdentity(_Strict):
    """Modelo y dimensión: dos vectores solo se comparan si coinciden. Un índice, una identidad."""

    model: str = Field(min_length=1)
    dimensions: int = Field(gt=0)


class EmbeddingBatch(_Strict):
    """Lo que devuelve el cliente del modelo, en el mismo orden que los textos."""

    identity: EmbeddingIdentity
    vectors: list[list[float]]
    input_tokens: int = Field(ge=0)  # Del proveedor, no del recuento previo.
    cost_usd: float | None = Field(default=None, ge=0)  # ``None``: el proxy no lo informó; no se inventa.
    known_cost_usd: float = Field(default=0.0, ge=0)  # Lo informado, aunque falte alguna llamada: para los topes.
    calls: int = Field(ge=0)
    latency_ms: float = Field(ge=0)

    @model_validator(mode="after")
    def _sized(self) -> EmbeddingBatch:
        if any(len(vector) != self.identity.dimensions for vector in self.vectors):
            raise ValueError("hay vectores que no miden lo que dice su identidad")
        return self


class EmbeddedChunk(_Strict):
    chunk: Chunk
    identity: EmbeddingIdentity
    embedding: list[float] = Field(min_length=1)

    @model_validator(mode="after")
    def _sized(self) -> EmbeddedChunk:
        if len(self.embedding) != self.identity.dimensions:
            raise ValueError("el vector no mide lo que dice su identidad")
        return self


class EmbeddingRun(_Strict):
    """Resultado de embeber un lote de chunks, con lo que costó y lo que salió de la caché."""

    chunks: list[EmbeddedChunk]
    cached: int = Field(default=0, ge=0)
    embedded: int = Field(default=0, ge=0)  # Textos distintos enviados al modelo.
    input_tokens: int = Field(default=0, ge=0)
    cost_usd: float | None = Field(default=0.0, ge=0)
    calls: int = Field(default=0, ge=0)
    latency_ms: float = Field(default=0.0, ge=0)
