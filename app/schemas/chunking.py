"""Contratos del troceado (sesión 7). ``Chunk`` es lo único que verá el embedder; lo produce ``app/rag/chunking``."""

from __future__ import annotations

import hashlib
from datetime import date
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.ingestion import AccessLevel, Authority

DocumentKind = Literal["budget", "meeting", "sections", "pages"]
ChunkLevel = Literal["document", "component", "part", "sentence", "parent", "child"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class ChunkMetadata(_Strict):
    """Campos filtrables y de trazabilidad. No se embeben. Nada de personas ni de cliente."""

    source_name: str
    source_id: str  # Opaco y citable.
    document_ids: list[str] = Field(min_length=1)  # Documentos de la ingesta de los que sale: auditar, invalidar, olvidar.
    content_ids: list[str] = Field(min_length=1)  # De ellos, los que están en su texto: solo estos cuentan como respuesta.
    kind: DocumentKind
    strategy: str  # Clave con versión y parámetros: dos configuraciones no se mezclan en un índice.
    level: ChunkLevel
    part: int = Field(ge=0)
    parent_chunk_id: str | None = None
    component: str | None = None  # Fase, sección o bloque del que sale.
    sector: str | None = None
    project_type: str | None = None
    authority: Authority | Literal["n/a"] = "n/a"
    valid_from: date | None = None
    title: str | None = None
    technologies: list[str] = Field(default_factory=list)
    hours: float | None = Field(default=None, ge=0)  # Del componente si lo hay; si no, del documento.
    budget_ref: str | None = None
    access_level: AccessLevel
    catalog_version: str
    exportable: bool  # Puede enviarse a un modelo externo: sin datos personales o ya seudonimizado.
    split: bool = False  # Salió de partir una unidad demasiado larga.


class Chunk(_Strict):
    chunk_id: str = Field(min_length=1)
    text: str = Field(min_length=1)  # Lo que se embebe: cabecera del padre más el cuerpo.
    return_text: str | None = None  # Lo que se devuelve si no es ``text`` (ventana de frases).
    token_count: int = Field(gt=0)  # De ``text``, con el tokenizador del modelo que vectoriza.
    body_start: int = Field(ge=0)  # Carácter de ``text`` donde acaba la cabecera.
    body_tokens: int = Field(ge=0)  # Sin la cabecera: un huérfano no deja de serlo por llevarla.
    metadata: ChunkMetadata

    @property
    def fingerprint(self) -> str:
        """Huella del contenido embebible. Si cambia el texto o la estrategia, el vector guardado ya no vale."""
        return hashlib.sha256(f"{self.metadata.strategy}\x1f{self.text}".encode()).hexdigest()

    @property
    def body(self) -> str:
        return self.text[self.body_start :]

    @property
    def payload(self) -> str:
        return self.return_text or self.text


class Propositions(_Strict):
    """Respuesta del modelo de la estrategia proposicional."""

    propositions: list[str] = Field(min_length=1, max_length=40)


class SituatingContext(_Strict):
    """Respuesta del modelo de la estrategia contextual."""

    context: str = Field(min_length=1, max_length=600)


class ChunkingResult(_Strict):
    """Salida de una estrategia. El coste y los fallos van aquí y no en el objeto: un chunker compartido los pisaría."""

    strategy: str
    documents: int = Field(ge=0)
    chunks: list[Chunk]
    oversized: int = Field(default=0, ge=0)  # Unidades que superaron el límite y hubo que partir o aceptar.
    degraded: int = Field(default=0, ge=0)  # Unidades en las que falló el modelo y se usó la versión sin él.
    extra_api_calls: int = Field(default=0, ge=0)
    extra_tokens: int = Field(default=0, ge=0)
    extra_cost_usd: float | None = Field(default=0.0, ge=0)  # ``None``: alguna llamada no informó su coste.

    @model_validator(mode="after")
    def _unique_ids(self) -> ChunkingResult:
        ids = [chunk.chunk_id for chunk in self.chunks]
        if len(ids) != len(set(ids)):
            raise ValueError("chunk_id repetidos: se pisarían al indexar")
        known = set(ids)
        if any(c.metadata.parent_chunk_id not in known for c in self.chunks if c.metadata.parent_chunk_id):
            raise ValueError("parent_chunk_id que no existe en el resultado")
        return self
