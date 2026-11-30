"""Búsqueda contra Postgres real (BBDD de test): orden, distancias, nulos, k y huella que cambia."""

from __future__ import annotations

import asyncio
import math
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import async_database_url, get_settings
from app.errors import IndexIdentityMismatchError
from app.persistence.models import VectorChunk, VectorDocument
from app.persistence.vector_store import SqlVectorStore
from app.schemas.embedding import EmbeddingBatch
from app.schemas.vector_search import SearchRequest
from app.services.vector_index import index_fingerprint
from app.services.vector_search import VectorSearcher
from tests.vector_helpers import IDENTITY, axis

pytestmark = [pytest.mark.postgres, pytest.mark.usefixtures("presidio_ready")]

FINGERPRINT = index_fingerprint(IDENTITY)


@pytest.fixture
async def factory(postgres_test_database):
    # Motor propio por test: el cacheado con lru_cache quedaría atado a un event loop ya cerrado.
    engine = create_async_engine(async_database_url(get_settings().DATABASE_URL))
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
async def doc(factory):
    """Un documento propio. La búsqueda mira toda la tabla: cada test borra sus filas, así que debe llegar vacía."""
    path = f"historical_budgets:test-{uuid.uuid4().hex[:12]}:signed"
    async with factory() as session:
        assert (await session.execute(text("SELECT current_database()"))).scalar_one().endswith("_test")
        leftovers = (await session.execute(text("SELECT count(*) FROM chunks"))).scalar_one()
        assert leftovers == 0, f"hay {leftovers} chunks ajenos en la BBDD de test; la búsqueda los vería"
        row = VectorDocument(source_path=path, document_type="historical_budget")
        session.add(row)
        await session.commit()
        doc_id = row.id
    yield doc_id
    async with factory() as session:
        await session.execute(text("DELETE FROM documents WHERE id = :i"), {"i": doc_id})
        await session.commit()


async def _add(factory, doc_id, rows):
    async with factory() as session:
        assert (await session.execute(text("SELECT current_database()"))).scalar_one().endswith("_test")
        session.add_all(
            [VectorChunk(document_id=doc_id, chunk_type=t, content=c, embedding=e, metadata_={"index": FINGERPRINT}) for t, c, e in rows]
        )
        await session.commit()


class QueryEmbedder:
    def __init__(self, vector, gate: asyncio.Event | None = None, started: asyncio.Event | None = None):
        self.vector, self.gate, self.started = vector, gate, started

    async def __call__(self, texts):
        if self.started:
            self.started.set()
        if self.gate:
            await self.gate.wait()
        return EmbeddingBatch(identity=IDENTITY, vectors=[self.vector], input_tokens=1, cost_usd=0.0, calls=1, latency_ms=1.0)


def _searcher(factory, vector, **kw) -> VectorSearcher:
    return VectorSearcher(SqlVectorStore(factory), QueryEmbedder(vector, **kw), IDENTITY)


def _cosine(a, b):
    return 1 - sum(x * y for x, y in zip(a, b, strict=True)) / (math.hypot(*a) * math.hypot(*b))


@pytest.mark.parametrize("k", [1, 2, 4])
async def test_results_come_in_distance_order_and_match_the_hand_computed_cosine(factory, doc, k):
    mix = [0.0] * 1536
    mix[0], mix[1] = 1.0, 1.0
    rows = [("project", "eje2", axis(2)), ("budget_component", "mezcla", mix), ("project", "eje0", axis(0)), ("project", "eje1", axis(1))]
    await _add(factory, doc, rows)
    query = [0.0] * 1536
    query[0], query[1] = 1.0, 0.2
    response = await _searcher(factory, query).search(SearchRequest(query="x", k=k))
    assert [r.content for r in response.results] == ["eje0", "mezcla", "eje1", "eje2"][:k]  # LIMIT real: exactamente los k primeros.
    expected = {"eje0": axis(0), "mezcla": mix, "eje1": axis(1), "eje2": axis(2)}
    for result in response.results:
        assert result.distance == pytest.approx(_cosine(query, expected[result.content]), abs=1e-6)
        assert result.metadata["index"] == FINGERPRINT
    assert [r.distance for r in response.results] == sorted(r.distance for r in response.results)


async def test_a_null_embedding_never_appears_and_a_large_k_returns_everything(factory, doc):
    await _add(factory, doc, [("project", "uno", axis(0)), ("project", "sin vector", None), ("budget_component", "dos", axis(1))])
    response = await _searcher(factory, axis(0)).search(SearchRequest(query="x", k=50))
    assert [r.content for r in response.results] == ["uno", "dos"]
    assert all(r.chunk_id and r.document_id == doc for r in response.results)


async def test_an_empty_store_never_reaches_the_model(factory, doc):
    class Boom:
        async def __call__(self, texts):
            raise AssertionError("no se debía llamar al modelo")

    response = await VectorSearcher(SqlVectorStore(factory), Boom(), IDENTITY).search(SearchRequest(query="x"))
    assert response.results == []


async def test_a_fingerprint_that_changes_while_the_query_is_embedded_gives_409_not_distances(factory, doc):
    await _add(factory, doc, [("project", "uno", axis(0))])
    started, gate = asyncio.Event(), asyncio.Event()
    task = asyncio.create_task(_searcher(factory, axis(0), gate=gate, started=started).search(SearchRequest(query="x")))
    await asyncio.wait_for(started.wait(), 5)
    async with factory() as session:  # Otra sesión cambia la huella mientras el embedder está en pausa.
        await session.execute(
            text("UPDATE chunks SET metadata = jsonb_set(metadata, '{index,model}', '\"otro-modelo\"') WHERE document_id = :i"), {"i": doc}
        )
        await session.commit()
    gate.set()
    with pytest.raises(IndexIdentityMismatchError):
        await task


async def test_the_ranking_runs_in_a_repeatable_read_snapshot(factory):
    async with SqlVectorStore(factory).snapshot() as snapshot:
        level = (await snapshot._session.execute(text("SHOW transaction_isolation"))).scalar_one()
    assert level == "repeatable read"
