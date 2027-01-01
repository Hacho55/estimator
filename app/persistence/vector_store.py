"""Repositorio del almacén vectorial (ADR 0010). Async; el servicio lo conoce solo como ``Protocol``."""

from __future__ import annotations

from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import datetime
from typing import Any

from pgvector.sqlalchemy import HALFVEC
from sqlalchemy import Select, cast, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import DEFAULT_HNSW_EF_SEARCH
from app.persistence.models import VECTOR_DIMENSIONS, VectorChunk, VectorDocument
from app.schemas.vector_search import SearchResult

# Bloqueos consultivos de Postgres (a nivel de transacción, entre procesos). Fijos: son parte del protocolo.
# La ingesta toma el primero compartido; el olvido lo toma exclusivo (``SqlMappingStore.exclusive_corpus_lock``) y espera a las ingestas en curso.
CORPUS_LOCK_KEY = 8_100_000_000_000_001
# Serializa la comprobación de la huella y el insert: dos primeras ingestas con huellas distintas no pasan las dos.
INDEX_LOCK_KEY = 8_100_000_000_000_002


_FINGERPRINTS_WITH_VECTOR = "SELECT DISTINCT metadata->'index' FROM chunks WHERE embedding IS NOT NULL"

# Índice HNSW de la migración 0005 (``docs/tuning-pgvector.md``).
HNSW_INDEX = "chunks_embedding_halfvec_idx"


def ranking_statement(vector: Sequence[float], k: int) -> Select[Any]:
    """Los k más cercanos por coseno (``<=>``) sobre ``embedding::halfvec(1536)``, como en el directo.

    El índice ``chunks_embedding_halfvec_idx`` es de expresión: solo se usa si la consulta repite el mismo cast, y la
    distancia devuelta es la de ``halfvec`` (16 bits; difiere de la de ``vector`` en torno a 1e-4). Único filtro: sin vector
    no hay distancia (los demás son del directo). Postgres decide si usa el índice; con el corpus pequeño prefiere el
    sequential scan.
    """
    distance = cast(VectorChunk.embedding, HALFVEC(VECTOR_DIMENSIONS)).cosine_distance(list(vector))
    return (
        select(
            VectorChunk.id, VectorChunk.document_id, VectorChunk.chunk_type, VectorChunk.content, VectorChunk.metadata_,
            distance.label("distance"),
        )
        .where(VectorChunk.embedding.is_not(None))
        .order_by(distance)
        .limit(k)
    )


def budget_ranking_statement(vector: Sequence[float], k: int, *, sector: str | None = None) -> Select[Any]:
    """Como ``ranking_statement``, pero solo presupuestos enteros (uno por documento) que pueden ir a un modelo externo.

    Los filtros van en el SQL, antes del límite: aplicados después, un presupuesto del sector en el puesto k+1 se perdería."""
    metadata = VectorChunk.metadata_
    statement = ranking_statement(vector, k).where(
        VectorChunk.chunk_type == "project", metadata["level"].astext == "document", metadata["exportable"].astext == "true"
    )
    return statement if sector is None else statement.where(metadata["sector"].astext == sector)


_SET_EF_SEARCH = "SELECT set_config('hnsw.ef_search', :value, true)"
# Con filtros, HNSW puede quedarse corto: sigue recorriendo hasta reunir k filas. En pgvector 0.8 viene apagado.
_SET_ITERATIVE_SCAN = "SELECT set_config('hnsw.iterative_scan', 'strict_order', true)"
_PHASE_HOURS = """
    SELECT document_id, metadata->>'component', (metadata->>'hours')::float
    FROM chunks WHERE document_id = ANY(:ids) AND metadata->>'level' = 'component' ORDER BY id
"""


class _SqlSnapshot:
    """Lectura con una sola instantánea (``REPEATABLE READ``): la huella y el ranking ven lo mismo.

    ``hnsw.ef_search`` se fija al abrirla, solo para esa transacción (``SqlVectorStore.snapshot``). HNSW no devuelve más filas
    que ``ef_search``: si ``k`` lo supera, ``nearest`` lo sube a ``k`` en la misma transacción antes del ranking."""

    def __init__(self, session: AsyncSession, ef_search: int = DEFAULT_HNSW_EF_SEARCH) -> None:
        self._session = session
        self._ef_search = ef_search

    async def vector_fingerprints(self) -> list[dict[str, Any] | None]:
        return [row[0] for row in await self._session.execute(text(_FINGERPRINTS_WITH_VECTOR))]

    async def nearest(self, vector: Sequence[float], k: int) -> list[SearchResult]:
        return await self._rank(ranking_statement(vector, k), k)

    async def nearest_budgets(self, vector: Sequence[float], k: int, *, sector: str | None = None) -> list[SearchResult]:
        await self._session.execute(text(_SET_ITERATIVE_SCAN))
        return await self._rank(budget_ranking_statement(vector, k, sector=sector), k)

    async def phase_hours(self, document_ids: Sequence[int]) -> dict[int, dict[str, float]]:
        """Horas de cada fase por documento. Una fase troceada repite sus horas en cada trozo: cuenta una vez."""
        phases: dict[int, dict[str, float]] = {i: {} for i in document_ids}
        for document_id, name, hours in await self._session.execute(text(_PHASE_HOURS), {"ids": list(document_ids)}):
            phases[document_id].setdefault(name, hours)
        return phases

    async def _rank(self, statement: Select[Any], k: int) -> list[SearchResult]:
        if k > self._ef_search:
            await self._session.execute(text(_SET_EF_SEARCH), {"value": str(k)})
        rows = await self._session.execute(statement)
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
    """``ef_search``: candidatos que recorre el índice HNSW por consulta (``HNSW_EF_SEARCH``; ``docs/tuning-pgvector.md``)."""

    dimensions = VECTOR_DIMENSIONS

    def __init__(self, session_factory: async_sessionmaker[AsyncSession], *, ef_search: int = DEFAULT_HNSW_EF_SEARCH) -> None:
        self._factory = session_factory
        self._ef_search = ef_search

    @asynccontextmanager
    async def transaction(self) -> AsyncIterator[_SqlTransaction]:
        """Commit al salir; cualquier excepción deshace todo."""
        async with self._factory() as session, session.begin():
            yield _SqlTransaction(session)

    @asynccontextmanager
    async def snapshot(self) -> AsyncIterator[_SqlSnapshot]:
        async with self._factory() as session, session.begin():
            await session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
            # Como SET LOCAL, pero con parámetro: vale solo dentro de esta transacción, antes del ranking.
            await session.execute(text(_SET_EF_SEARCH), {"value": str(self._ef_search)})
            yield _SqlSnapshot(session, self._ef_search)

    async def vector_fingerprints(self) -> list[dict[str, Any] | None]:
        async with self._factory() as session:
            return await _SqlSnapshot(session).vector_fingerprints()

    async def find_document_id(self, source_path: str) -> int | None:
        async with self._factory() as session:
            return await _find_document_id(session, source_path)
