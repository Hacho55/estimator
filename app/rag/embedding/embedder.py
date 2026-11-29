"""Chunks → vectores: repetidos una sola vez, lo ya calculado desde la caché y el resto por lotes."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence

from app.rag.chunking.source import NotExportable
from app.rag.embedding.cache import StaleCorpus, VectorCache
from app.schemas.chunking import Chunk
from app.schemas.embedding import EmbeddedChunk, EmbeddingBatch, EmbeddingIdentity, EmbeddingRun

EmbedMany = Callable[[list[str]], Awaitable[EmbeddingBatch]]
"""Llamada al modelo ya configurada con la misma identidad (``llm_client.embed_many``). La inyecta quien orquesta."""


class IdentityMismatch(ValueError):
    """El modelo devolvió vectores de otra identidad: no se guardan ni se mezclan."""


class Embedder:
    def __init__(self, embed_many: EmbedMany, identity: EmbeddingIdentity, *, cache: VectorCache | None = None) -> None:
        self._embed_many = embed_many
        self.identity = identity
        self._cache = cache

    async def embed(self, chunks: Sequence[Chunk], *, revision: int | None = None) -> EmbeddingRun:
        """``revision`` es la de la caché **antes de leer los documentos** de los que salen los chunks: leída aquí, un olvido
        entre la lectura y la llamada pasaría inadvertido."""
        if self._cache is not None and revision is None:
            raise ValueError("con caché hace falta la revisión leída antes de cargar los documentos")
        if blocked := next((chunk for chunk in chunks if not chunk.metadata.exportable), None):
            raise NotExportable(f"{blocked.chunk_id} no puede enviarse a un modelo externo")
        if self._cache is not None and self._cache.revision() != revision:
            raise StaleCorpus("el corpus cambió por un olvido: vuelve a leer los documentos y repite")  # Antes de enviar nada.
        texts = list(dict.fromkeys(chunk.text for chunk in chunks))
        vectors = self._cache.get(self.identity, texts) if self._cache is not None else {}
        missing = [text for text in texts if text not in vectors]
        run = EmbeddingRun(chunks=[], cached=len(vectors), embedded=len(missing))
        if missing:
            batch = await self._embed_many(missing)
            if batch.identity != self.identity:
                raise IdentityMismatch(f"se esperaba {self.identity} y llegó {batch.identity}")
            fresh = dict(zip(missing, batch.vectors, strict=True))
            vectors |= fresh
            run.input_tokens, run.cost_usd, run.calls, run.latency_ms = batch.input_tokens, batch.cost_usd, batch.calls, batch.latency_ms
        if self._cache is not None and texts:
            # También si todo estaba en caché: el vector pasa a tener otro dueño al que habría que olvidar.
            self._cache.put(self.identity, {t: vectors[t] for t in missing}, _uses(chunks), revision=revision)
        run.chunks = [EmbeddedChunk(chunk=chunk, identity=self.identity, embedding=vectors[chunk.text]) for chunk in chunks]
        return run


def _uses(chunks: Sequence[Chunk]) -> list[tuple[str, str, str]]:
    return [(chunk.text, chunk.metadata.source_id, document_id) for chunk in chunks for document_id in chunk.metadata.document_ids]
