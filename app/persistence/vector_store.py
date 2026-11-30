"""Repositorio del almacén vectorial (ADR 0010). Async; el servicio lo conoce solo como ``Protocol``."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

from sqlalchemy import Select, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.persistence.models import VECTOR_DIMENSIONS, VectorChunk, VectorDocument
from app.schemas.vector_search import SearchResult

# Bloqueos consultivos de Postgres (a nivel de transacción, entre procesos). Fijos: son parte del protocolo.
# La ingesta toma el primero compartido; el olvido lo toma exclusivo (``SqlMappingStore.exclusive_corpus_lock``) y espera a las ingestas en curso.
CORPUS_LOCK_KEY = 8_100_000_000_000_001
# Serializa la comprobación de la huella y el insert: dos primeras ingestas con huellas distintas no pasan las dos.
INDEX_LOCK_KEY = 8_100_000_000_000_002


_FINGERPRINTS_WITH_VECTOR = "SELECT DISTINCT metadata->'index' FROM chunks WHERE embedding IS NOT NULL"


def ranking_statement(vector: Sequence[float], k: int) -> Select[Any]:
    """Los k más cercanos por coseno (``<=>``). Único filtro: sin vector no hay distancia (los demás son del directo)."""
    distance = VectorChunk.embedding.cosine_distance(list(vector))
    return (
        select(
            VectorChunk.id, VectorChunk.document_id, VectorChunk.chunk_type, VectorChunk.content, VectorChunk.metadata_,
            distance.label("distance"),
        )
        .where(VectorChunk.embedding.is_not(None))
        .order_by(distance)
        .limit(k)
    )


class _SqlSnapshot:
    """Lectura con una sola instantánea (``REPEATABLE READ``): la huella y el ranking ven lo mismo."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def vector_fingerprints(self) -> list[dict[str, Any] | None]:
        return [row[0] for row in await self._session.execute(text(_FINGERPRINTS_WITH_VECTOR))]

    async def nearest(self, vector: Sequence[float], k: int) -> list[SearchResult]:
        rows = await self._session.execute(ranking_statement(vector, k))
        return [
            SearchResult(chunk_id=r[0], document_id=r[1], chunk_type=r[2], content=r[3], metadata=r[4], distance=float(r[5]))
            for r in rows
        ]


class _SqlTransaction:
    dimensions = VECTOR_DIMENSIONS

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def lock_for_ingest(self) -> None:
        # Primero la cola de ingestas: quien espera turno no retiene el bloqueo del corpus ni frena a un olvido.
        await self._session.execute(text("SELECT pg_advisory_xact_lock(:k)"), {"k": INDEX_LOCK_KEY})
        await self._session.execute(text("SELECT pg_advisory_xact_lock_shared(:k)"), {"k": CORPUS_LOCK_KEY})

    async def find_document_id(self, source_path: str) -> int | None:
        return await _find_document_id(self._session, source_path)

    async def forget_pending(self, source_id: str) -> bool:
        statement = text("SELECT EXISTS (SELECT 1 FROM vector_forget_pending WHERE source_id = :s)")
        return bool((await self._session.execute(statement, {"s": source_id})).scalar_one())

    async def corpus_registered(self, source_name: str, ingested_at: datetime) -> bool:
        """¿Salió este registro de una ingesta completada en esta base? Si no, sus correspondencias están en otra y el olvido no
        llegaría aquí. ``ingested_at`` lo pone la ingesta y cae dentro de su job; el margen cubre relojes distintos."""
        statement = text(
            "SELECT EXISTS (SELECT 1 FROM ingestion_jobs WHERE source_name = :s AND status = 'completed' "
            "AND CAST(:at AS timestamptz) BETWEEN started_at - interval '1 minute' AND finished_at + interval '1 minute')"
        )
        return bool((await self._session.execute(statement, {"s": source_name, "at": ingested_at})).scalar_one())

    async def index_fingerprints(self) -> list[dict[str, Any] | None]:
        """Huellas distintas guardadas: ``[]`` con la tabla vacía, una con un índice sano; más de una o un nulo, estado inválido."""
        rows = await self._session.execute(text("SELECT DISTINCT metadata->'index' FROM chunks"))
        return [row[0] for row in rows]

    async def insert_document(self, source_path: str, document_type: str, metadata: dict[str, Any]) -> int | None:
        """Id del documento nuevo, o ``None`` si otra ingesta ganó el ``source_path``. Cualquier otro error se propaga."""
        statement = (
            insert(VectorDocument)
            .values(source_path=source_path, document_type=document_type, metadata_=metadata)
            .on_conflict_do_nothing(index_elements=["source_path"])
            .returning(VectorDocument.id)
        )
        return (await self._session.execute(statement)).scalar_one_or_none()

    async def add_chunks(self, document_id: int, rows: Sequence[dict[str, Any]]) -> None:
        self._session.add_all(
            [
                VectorChunk(
                    document_id=document_id, chunk_type=row["chunk_type"], content=row["content"],
                    embedding=row["embedding"], metadata_=row["metadata"],
                )
                for row in rows
            ]
        )
        await self._session.flush()


async def _find_document_id(session: AsyncSession, source_path: str) -> int | None:
    return (await session.execute(select(VectorDocument.id).where(VectorDocument.source_path == source_path))).scalar_one_or_none()


class SqlVectorStore:
    dimensions = VECTOR_DIMENSIONS

    def __init__(self, session_factory: async_sessionmaker[AsyncSession]) -> None:
        self._factory = session_factory

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[_SqlTransaction]:
        """Commit al salir; cualquier excepción deshace todo."""
        async with self._factory() as session, session.begin():
            yield _SqlTransaction(session)

    @asynccontextmanager
    async def snapshot(self) -> AsyncIterator[_SqlSnapshot]:
        async with self._factory() as session, session.begin():
            await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
            yield _SqlSnapshot(session)

    async def vector_fingerprints(self) -> list[dict[str, Any] | None]:
        async with self._factory() as session:
            return await _SqlSnapshot(session).vector_fingerprints()

    async def find_document_id(self, source_path: str) -> int | None:
        async with self._factory() as session:
            return await _find_document_id(session, source_path)
