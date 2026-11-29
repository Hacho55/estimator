"""Interfaz común y construcción del chunk: cabecera, recuento, metadatos e id iguales para todas las estrategias."""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from dataclasses import dataclass, field

from app.rag.chunking.source import Block, RenderOptions, SourceDocument
from app.rag.tokens import MAX_INPUT_TOKENS, count_tokens
from app.schemas.chunking import Chunk, ChunkingResult, ChunkLevel, ChunkMetadata

OVERSIZED_TOKENS = 800  # Por encima, un chunk mezcla temas: se parte repitiendo la cabecera.
ORPHAN_TOKENS = 20  # Por debajo (sin cabecera), puntúa alto sin decir nada.


class ChunkTooLarge(ValueError):
    """No cabe en una entrada del modelo de embeddings. Se avisa antes de llamar a la API."""


@dataclass
class Draft:
    """Lo que acumula una estrategia mientras trocea."""

    chunks: list[Chunk] = field(default_factory=list)
    oversized: int = 0
    degraded: int = 0
    api_calls: int = 0
    tokens: int = 0
    cost_usd: float = 0.0


class Chunker(ABC):
    """Documentos → chunks. Sin estado entre llamadas: el coste y los fallos van en el resultado."""

    name: str
    version = "1"
    paid = False  # Llama a un modelo al trocear: nunca se ejecuta sin pedirlo por su nombre.

    def __init__(self, options: RenderOptions | None = None) -> None:
        self.options = options or RenderOptions()

    @property
    def params(self) -> str:
        """Parámetros que cambian el resultado, dentro de la clave."""
        return ""

    @property
    def key(self) -> str:
        return f"{self.name}-v{self.version}" + (f"-{self.params}" if self.params else "") + self.options.key

    def chunk(self, sources: Iterable[SourceDocument]) -> ChunkingResult:
        draft, total = Draft(), 0
        for source in sources:
            if source.options != self.options:
                raise ValueError(f"{source.source_id} se preparó con otras opciones de render: la clave mentiría")
            total += 1
            self._chunk_one(source, draft)
        return ChunkingResult(
            strategy=self.key, documents=total, chunks=draft.chunks, oversized=draft.oversized, degraded=draft.degraded,
            extra_api_calls=draft.api_calls, extra_tokens=draft.tokens, extra_cost_usd=draft.cost_usd,
        )

    @abstractmethod
    def _chunk_one(self, source: SourceDocument, draft: Draft) -> None: ...

    # ------------------------------------------------------------------ piezas comunes

    def header(self, source: SourceDocument) -> str:
        return source.header if self.options.header else ""

    def render(self, source: SourceDocument, body: str) -> str:
        header = self.header(source)
        return f"{header}\n\n{body}" if header else body

    def body_budget(self, source: SourceDocument, size: int) -> int:
        """Tokens que quedan para el cuerpo: la cabecera cuenta contra el tamaño."""
        left = size - count_tokens(self.render(source, "")) if self.header(source) else size
        if left < 1:
            raise ChunkTooLarge(f"la cabecera de {source.source_id} no deja sitio en {size} tokens")
        return left

    def add(
        self,
        draft: Draft,
        source: SourceDocument,
        body: str,
        *,
        level: ChunkLevel,
        part: int,
        suffix: str,
        blocks: Iterable[Block] | None = None,
        return_body: str | None = None,
        parent: str | None = None,
        split: bool = False,
    ) -> Chunk:
        used = list(blocks) if blocks is not None else list(source.blocks)
        text = self.render(source, body)
        tokens = count_tokens(text)
        if tokens > MAX_INPUT_TOKENS:
            raise ChunkTooLarge(f"{source.source_id}::{suffix}: {tokens} tokens superan la entrada del modelo ({MAX_INPUT_TOKENS})")
        representative = source.header_document_id
        meta, single = source.metadata, used[0] if len(used) == 1 else None
        hours = single.hours if single is not None and single.component else meta.extra.get("total_hours")
        chunk = Chunk(
            chunk_id=f"{source.source_name}:{source.source_id}::{self.key}::{suffix}",
            text=text,
            return_text=self.render(source, return_body) if return_body is not None else None,
            token_count=tokens,
            body_start=len(text) - len(body),
            body_tokens=count_tokens(body),
            metadata=ChunkMetadata(
                source_name=source.source_name,
                source_id=source.source_id,
                document_ids=list(dict.fromkeys([*(block.document_id for block in used), *([representative] if representative else [])])),
                kind=source.kind,
                strategy=self.key,
                level=level,
                part=part,
                parent_chunk_id=parent,
                component=single.label if single is not None else None,
                sector=meta.sector,
                project_type=meta.project_type,
                authority=meta.authority,
                valid_from=meta.valid_from,
                title=meta.title,
                technologies=[t for t in meta.extra.get("technologies", []) if isinstance(t, str)],
                hours=float(hours) if isinstance(hours, int | float) else None,
                budget_ref=meta.extra.get("budget_ref"),
                access_level=meta.access_level,
                catalog_version=meta.catalog_version,
                split=split,
            ),
        )
        draft.chunks.append(chunk)
        return chunk
