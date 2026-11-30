"""Ingesta vectorial contra Postgres real (BBDD de test): rollback, carreras y huella."""

from __future__ import annotations

import asyncio
import json
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import async_database_url, get_settings
from app.errors import CorpusNotRegisteredError, DocumentAlreadyIngested, IndexIdentityMismatchError
from app.persistence.vector_store import CORPUS_LOCK_KEY, SqlVectorStore
from app.schemas.embedding import EmbeddingIdentity
from app.schemas.vector_search import IngestRequest
from app.services.vector_index import VectorIndexer
from tests.vector_helpers import IDENTITY, FakeEmbedder, make_document

pytestmark = pytest.mark.postgres


@pytest.fixture
async def factory(postgres_test_database):
    # Motor propio por test: el cacheado con lru_cache quedaría atado a un event loop ya cerrado.
    engine = create_async_engine(async_database_url(get_settings().DATABASE_URL))
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
async def uid(factory):
    value = uuid.uuid4().hex[:12]
    yield value
    async with factory() as session:  # Solo las filas de este test; los chunks caen en cascada.
        await session.execute(text("DELETE FROM documents WHERE source_path LIKE :p"), {"p": f"%test-{value}%"})
        await session.commit()


@pytest.fixture(autouse=True)
async def _registered_corpus(factory):
    """La ingesta vectorial exige un job completado del histórico en esta base; solo se borra el de este test."""
    job_id = uuid.uuid4()
    async with factory() as session:
        await session.execute(
            text(
                "INSERT INTO ingestion_jobs (job_id, source_name, status, started_at, finished_at) "
                "VALUES (:i, 'historical_budgets', 'completed', '2026-11-28 23:59:59+00', '2026-11-29 00:00:05+00')"
            ),
            {"i": job_id},
        )
        await session.commit()
    yield job_id
    async with factory() as session:
        await session.execute(text("DELETE FROM ingestion_jobs WHERE job_id = :i"), {"i": job_id})
        await session.commit()


def _request(document) -> IngestRequest:
    return IngestRequest(source_path=document.id, document_type="historical_budget", content=document)


def _indexer(factory, corpus: dict, embedder, identity=IDENTITY) -> VectorIndexer:
    return VectorIndexer(SqlVectorStore(factory), corpus.get, embedder, identity)


async def _count(factory, source_path: str) -> int:
    async with factory() as session:
        return (await session.execute(text("SELECT count(*) FROM documents WHERE source_path = :p"), {"p": source_path})).scalar_one()


async def test_a_failing_embedder_leaves_no_document(factory, uid):
    doc = make_document(f"test-{uid}")
    with pytest.raises(RuntimeError):
        await _indexer(factory, {doc.id: doc}, FakeEmbedder(fail=True)).ingest(_request(doc))
    assert await _count(factory, doc.id) == 0


async def test_two_equal_ingests_at_once_return_the_same_document_id(factory, uid):
    doc = make_document(f"test-{uid}")
    embedder = FakeEmbedder(delay=0.2)
    indexer = _indexer(factory, {doc.id: doc}, embedder)
    results = await asyncio.gather(indexer.ingest(_request(doc)), indexer.ingest(_request(doc)), return_exceptions=True)
    wins = [r for r in results if not isinstance(r, BaseException)]
    losses = [r for r in results if isinstance(r, DocumentAlreadyIngested)]
    assert len(wins) == 1 and len(losses) == 1
    assert losses[0].document_id == wins[0].document_id
    assert await _count(factory, doc.id) == 1 and len(embedder.calls) == 1


async def test_insert_document_returns_none_on_a_repeated_source_path_and_the_transaction_stays_usable(factory, uid):
    store, path = SqlVectorStore(factory), f"historical_budgets:test-{uid}:signed"
    async with store.transaction() as tx:
        assert await tx.insert_document(path, "historical_budget", {}) is not None
    async with store.transaction() as tx:
        assert await tx.insert_document(path, "historical_budget", {}) is None
        assert await tx.find_document_id(path) is not None  # Sigue usable tras el savepoint.


async def test_two_first_ingests_with_different_fingerprints_let_only_one_in(factory, uid):
    first, second = make_document(f"test-{uid}a"), make_document(f"test-{uid}b")
    corpus = {first.id: first, second.id: second}
    other = EmbeddingIdentity(model="otro-modelo", dimensions=1536)
    one = _indexer(factory, corpus, FakeEmbedder(delay=0.2))
    two = _indexer(factory, corpus, FakeEmbedder(delay=0.2, identity=other), other)
    results = await asyncio.gather(one.ingest(_request(first)), two.ingest(_request(second)), return_exceptions=True)
    assert sum(isinstance(r, IndexIdentityMismatchError) for r in results) + sum(not isinstance(r, BaseException) for r in results) == 2
    assert sum(isinstance(r, IndexIdentityMismatchError) for r in results) == 1
    async with factory() as session:
        count = (
            await session.execute(
                text("SELECT count(DISTINCT c.metadata->'index') FROM chunks c JOIN documents d ON d.id = c.document_id WHERE d.source_path LIKE :p"),
                {"p": f"%test-{uid}%"},
            )
        ).scalar_one()
    assert count == 1


async def test_stored_chunks_carry_the_fingerprint_and_1536_dimensions(factory, uid):
    doc = make_document(f"test-{uid}")
    response = await _indexer(factory, {doc.id: doc}, FakeEmbedder()).ingest(_request(doc))
    async with factory() as session:
        rows = (
            await session.execute(
                text("SELECT chunk_type, vector_dims(embedding), metadata->'index'->>'model' FROM chunks WHERE document_id = :i"),
                {"i": response.document_id},
            )
        ).all()
    assert len(rows) == response.chunks_created >= 2
    assert {r[0] for r in rows} == {"project", "budget_component"}
    assert {r[1] for r in rows} == {1536} and {r[2] for r in rows} == {IDENTITY.model}


async def test_another_integrity_error_is_not_swallowed_as_a_lost_race(factory, uid):
    store = SqlVectorStore(factory)
    with pytest.raises(IntegrityError):
        async with store.transaction() as tx:
            await tx.insert_document(None, "historical_budget", {})  # NOT NULL, no unicidad.


async def test_an_index_without_a_fingerprint_is_reported_as_invalid(factory, uid):
    store, path = SqlVectorStore(factory), f"historical_budgets:test-{uid}:signed"
    async with store.transaction() as tx:
        document_id = await tx.insert_document(path, "historical_budget", {})
        await tx.add_chunks(document_id, [{"chunk_type": "project", "content": "x", "embedding": [0.1] * 1536, "metadata": {}}])
        assert None in await tx.index_fingerprints()


async def test_the_shared_corpus_lock_is_held_while_embedding_and_released_after(factory, uid):
    doc = make_document(f"test-{uid}")
    started, release = asyncio.Event(), asyncio.Event()

    class Gated(FakeEmbedder):
        async def __call__(self, texts):
            started.set()
            await release.wait()
            return await super().__call__(texts)

    async def exclusive_available() -> bool:
        async with factory() as session, session.begin():
            return (await session.execute(text("SELECT pg_try_advisory_xact_lock(:k)"), {"k": CORPUS_LOCK_KEY})).scalar_one()

    task = asyncio.create_task(_indexer(factory, {doc.id: doc}, Gated()).ingest(_request(doc)))
    await asyncio.wait_for(started.wait(), 5)
    assert await exclusive_available() is False
    release.set()
    await task
    assert await exclusive_available() is True


@pytest.mark.parametrize(
    "change",
    [
        "DELETE FROM ingestion_jobs WHERE job_id = :i",
        "UPDATE ingestion_jobs SET status = 'failed' WHERE job_id = :i",
        "UPDATE ingestion_jobs SET source_name = 'rate_cards' WHERE job_id = :i",
        # Un job completado del histórico, pero de otra publicación: no acredita este registro.
        "UPDATE ingestion_jobs SET started_at = '2026-11-01 00:00:00+00', finished_at = '2026-11-01 00:00:05+00' WHERE job_id = :i",
    ],
    ids=["sin job", "fallido", "otra fuente", "otra publicación"],
)
async def test_a_record_not_produced_by_this_database_is_rejected_before_the_model(factory, uid, _registered_corpus, change):
    async with factory() as session:
        await session.execute(text(change), {"i": _registered_corpus})
        await session.commit()
    doc, embedder = make_document(f"test-{uid}"), FakeEmbedder()
    with pytest.raises(CorpusNotRegisteredError):
        await _indexer(factory, {doc.id: doc}, embedder).ingest(_request(doc))
    assert embedder.calls == [] and await _count(factory, doc.id) == 0


async def test_each_chunk_keeps_the_vector_of_its_own_text(factory, uid):
    sent: dict[str, int] = {}

    class ByText(FakeEmbedder):
        async def __call__(self, texts):
            batch = await super().__call__(texts)
            vectors = []
            for position, value in enumerate(texts):
                sent[value] = position
                vectors.append([1.0 if i == position else 0.0 for i in range(1536)])
            return batch.model_copy(update={"vectors": vectors})

    doc = make_document(f"test-{uid}")
    await _indexer(factory, {doc.id: doc}, ByText()).ingest(_request(doc))
    async with factory() as session:
        rows = (
            await session.execute(
                text("SELECT c.content, c.embedding::text FROM chunks c JOIN documents d ON d.id = c.document_id WHERE d.source_path = :p"),
                {"p": doc.id},
            )
        ).all()
    assert len(rows) > 2 and len(sent) > 2
    assert all(json.loads(vector).index(1) == sent[content] for content, vector in rows)
