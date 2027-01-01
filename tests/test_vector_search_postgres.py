"""Búsqueda contra Postgres real (BBDD de test): orden, distancias, nulos, k y huella que cambia."""

from __future__ import annotations

import asyncio
import math
import struct
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import async_database_url, get_settings
from app.errors import IndexIdentityMismatchError
from app.persistence.models import VectorChunk, VectorDocument
from app.persistence.vector_store import HNSW_INDEX, SqlVectorStore, _SqlSnapshot, ranking_statement
from app.routers import vector_search as router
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


def _half(vector):
    """El vector redondeado a ``halfvec`` (IEEE 754 de 16 bits): la consulta ordena por ``embedding::halfvec(1536)``."""
    return [struct.unpack("e", struct.pack("e", x))[0] for x in vector]


def _cosine(a, b):
    a, b = _half(a), _half(b)  # 0.2 en 16 bits es 0.19995…: sin redondear, la distancia se aleja ~1e-5 de la de Postgres.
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


async def test_ef_search_is_the_setting_inside_the_search_transaction_and_only_there(factory):
    setting = get_settings().HNSW_EF_SEARCH
    async with SqlVectorStore(factory, ef_search=setting).snapshot() as snapshot:
        assert (await snapshot._session.execute(text("SHOW hnsw.ef_search"))).scalar_one() == str(setting)
    async with SqlVectorStore(factory).snapshot() as snapshot:  # Sin pasarlo, el medido.
        assert (await snapshot._session.execute(text("SHOW hnsw.ef_search"))).scalar_one() == "120"
    async with SqlVectorStore(factory, ef_search=77).snapshot() as snapshot:
        assert (await snapshot._session.execute(text("SHOW hnsw.ef_search"))).scalar_one() == "77"
    async with factory() as session:  # Fuera de esa transacción, el valor por defecto de pgvector (40).
        await session.execute(text("SELECT '[1]'::vector"))  # Carga pgvector en la conexión, por si es nueva.
        assert (await session.execute(text("SHOW hnsw.ef_search"))).scalar_one() == "40"


async def test_k_above_ef_search_still_returns_k_rows_through_the_index(factory, doc):
    """HNSW no devuelve más filas que ``ef_search``: con k por encima, la búsqueda lo sube a k en su transacción."""
    from sqlalchemy.dialects import postgresql

    await _add(factory, doc, [("project", f"eje{i}", axis(i)) for i in range(8)])
    async with factory() as session:  # Las filas que borraron otros tests siguen en el grafo y gastan candidatos: fuera.
        connection = await session.connection(execution_options={"isolation_level": "AUTOCOMMIT"})
        await connection.execute(text("VACUUM chunks"))
    statement = ranking_statement(axis(0), 5)
    sql = str(statement.compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True}))
    async with SqlVectorStore(factory, ef_search=1).snapshot() as snapshot:
        session = snapshot._session
        await session.execute(text("SET LOCAL enable_seqscan = off"))  # Que el ranking pase por el índice HNSW.
        plan = "\n".join(row[0] for row in await session.execute(text(f"EXPLAIN {sql}")))
        assert f"Index Scan using {HNSW_INDEX}" in plan
        assert len((await session.execute(statement)).all()) < 5  # Con ef_search = 1 el índice se queda corto.
        results = await snapshot.nearest(axis(0), 5)
        assert (await session.execute(text("SHOW hnsw.ef_search"))).scalar_one() == "5"
    assert len(results) == 5 and results[0].content == "eje0"


async def test_the_router_sets_the_configured_ef_search_inside_the_ranking_transaction(factory, doc, monkeypatch):
    monkeypatch.setenv("HNSW_EF_SEARCH", "77")
    get_settings.cache_clear()
    monkeypatch.setattr(router, "get_async_session_factory", lambda: factory)
    seen = []
    original = _SqlSnapshot.nearest

    async def spy(self, vector, k):
        seen.append((await self._session.execute(text("SHOW hnsw.ef_search"))).scalar_one())
        return await original(self, vector, k)

    monkeypatch.setattr(_SqlSnapshot, "nearest", spy)
    await _add(factory, doc, [("project", "uno", axis(0)), ("project", "dos", axis(1))])
    searcher = router.get_vector_searcher()
    searcher._embed_many = QueryEmbedder(axis(0))
    response = await searcher.search(SearchRequest(query="x", k=2))
    assert seen == ["77"] and [r.content for r in response.results] == ["uno", "dos"]


async def _add_budget(factory, doc_id, vector, *, sector="retail", **extra):
    """Un presupuesto como lo deja la ingesta: el documento entero, sus fases y una parte de plantilla."""
    base = {"index": FINGERPRINT, "exportable": True, "title": f"p{doc_id}", "sector": sector, "hours": 100.0} | extra
    rows = [
        ("project", {"level": "document"}), ("budget_component", {"level": "component", "component": "Diseño", "hours": 30.0}),
        ("budget_component", {"level": "component", "component": "Backend", "hours": 70.0}),
        ("budget_component", {"level": "part", "component": "Suposiciones"}),
    ]
    async with factory() as session:
        session.add_all(
            [VectorChunk(document_id=doc_id, chunk_type=t, content=t, embedding=vector, metadata_=base | m) for t, m in rows]
        )
        await session.commit()


@pytest.fixture
async def docs(factory, doc):
    """El documento de ``doc`` y dos más, que se borran al terminar."""
    async with factory() as session:
        extra = [VectorDocument(source_path=f"historical_budgets:test-{uuid.uuid4().hex[:12]}", document_type="historical_budget") for _ in "ab"]
        session.add_all(extra)
        await session.commit()
        ids = [row.id for row in extra]
    yield [doc, *ids]
    async with factory() as session:
        await session.execute(text("DELETE FROM documents WHERE id = ANY(:ids)"), {"ids": ids})
        await session.commit()


async def test_budgets_come_once_each_with_their_phase_hours_and_within_the_threshold(factory, docs):
    near = axis(0)
    near[1] = 0.5
    for doc_id, vector in zip(docs, [axis(0), near, axis(2)], strict=True):
        await _add_budget(factory, doc_id, vector)
    found = await _searcher(factory, axis(0)).find_budgets("tienda", k=5, max_distance=0.5)
    assert [b.source_id for b in found.budgets] == docs[:2] and found.candidates == 3 and not found.low_confidence
    assert {p.name: p.hours for p in found.budgets[0].phases} == {"Diseño": 30.0, "Backend": 70.0}
    assert (await _searcher(factory, axis(3)).find_budgets("otra cosa", k=5, max_distance=0.5)).low_confidence
    assert len((await _searcher(factory, axis(3)).find_budgets("otra cosa", k=5, max_distance=1)).budgets) == 3  # Justo en el umbral, entra.


async def test_the_sector_filter_applies_before_the_limit_and_non_exportable_never_appears(factory, docs):
    far = axis(0)
    far[1] = 1.0
    await _add_budget(factory, docs[0], axis(0), sector="medios")
    await _add_budget(factory, docs[1], far)
    await _add_budget(factory, docs[2], axis(0), exportable=False)
    decoy = {"index": FINGERPRINT, "exportable": True, "title": "x", "sector": "retail", "hours": 1.0}
    async with factory() as session:  # Más cercanos, pero no son un presupuesto entero: uno por nivel y otro por tipo.
        session.add_all([
            VectorChunk(document_id=docs[2], chunk_type="project", content="x", embedding=axis(0), metadata_=decoy | {"level": "part"}),
            VectorChunk(document_id=docs[2], chunk_type="budget_component", content="x", embedding=axis(0), metadata_=decoy | {"level": "document"}),
        ])
        await session.commit()
    found = await _searcher(factory, axis(0)).find_budgets("tienda", k=1, max_distance=1, sector="retail")
    assert [b.source_id for b in found.budgets] == [docs[1]] and found.sector == "retail"
