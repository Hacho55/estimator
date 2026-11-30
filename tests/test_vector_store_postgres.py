"""Almacén vectorial contra Postgres real (BBDD de test): cascada, unicidad, dimensión e índices."""

import uuid

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.config import async_database_url, get_settings
from app.persistence.models import VectorChunk, VectorDocument

pytestmark = pytest.mark.postgres


@pytest.fixture
async def factory():
    # Motor propio por test: el cacheado con lru_cache quedaría atado a un event loop ya cerrado.
    engine = create_async_engine(async_database_url(get_settings().DATABASE_URL))
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
async def prefix(factory):
    value = f"test-{uuid.uuid4().hex}/"
    yield value
    async with factory() as session:  # solo las filas de este test; los chunks caen en cascada
        await session.execute(text("DELETE FROM documents WHERE source_path LIKE :p"), {"p": value + "%"})
        await session.commit()


def _vector(value: float = 0.1, dims: int = 1536) -> list[float]:
    return [value] * dims


async def test_deleting_a_document_cascades_to_chunks(factory, prefix):
    async with factory() as session:
        doc = VectorDocument(source_path=prefix + "a", document_type="budget")
        doc.metadata_ = {"k": "v"}
        session.add(doc)
        await session.flush()
        session.add_all(
            [
                VectorChunk(document_id=doc.id, chunk_type="project", content="uno", embedding=_vector(0.1)),
                VectorChunk(document_id=doc.id, chunk_type="budget_component", content="dos", embedding=_vector(0.2)),
            ]
        )
        await session.commit()
        doc_id = doc.id
    async with factory() as session:
        count = len((await session.execute(select(VectorChunk).where(VectorChunk.document_id == doc_id))).all())
        assert count == 2
        await session.delete(await session.get(VectorDocument, doc_id))
        await session.commit()
    async with factory() as session:
        assert (await session.execute(select(VectorChunk).where(VectorChunk.document_id == doc_id))).all() == []


async def test_duplicate_source_path_is_rejected(factory, prefix):
    async with factory() as session:
        session.add(VectorDocument(source_path=prefix + "dup", document_type="budget"))
        await session.commit()
    async with factory() as session:
        session.add(VectorDocument(source_path=prefix + "dup", document_type="budget"))
        with pytest.raises(IntegrityError):
            await session.commit()


async def test_wrong_vector_dimension_is_rejected(factory, prefix):
    async with factory() as session:
        doc = VectorDocument(source_path=prefix + "dim", document_type="budget")
        session.add(doc)
        await session.flush()
        session.add(VectorChunk(document_id=doc.id, chunk_type="project", content="x", embedding=_vector(0.1, 3)))
        with pytest.raises(DBAPIError):
            await session.flush()


async def test_extension_and_indexes_exist(factory):
    async with factory() as session:
        ext = (await session.execute(text("SELECT 1 FROM pg_extension WHERE extname = 'vector'"))).first()
        assert ext is not None
        rows = await session.execute(text("SELECT indexname, indexdef FROM pg_indexes WHERE tablename IN ('documents', 'chunks')"))
        defs = {name: definition.lower() for name, definition in rows}
    assert {"ix_documents_source_path", "ix_chunks_document_id", "ix_chunks_chunk_type", "ix_chunks_metadata_gin"} <= set(defs)
    assert defs["ix_documents_source_path"].startswith("create unique index")
    assert "using gin (metadata)" in defs["ix_chunks_metadata_gin"]
    assert not any("hnsw" in d or "ivfflat" in d for d in defs.values())


async def test_metadata_defaults_to_an_empty_object(factory, prefix):
    async with factory() as session:
        doc = VectorDocument(source_path=prefix + "meta", document_type="budget")
        session.add(doc)
        await session.flush()
        session.add(VectorChunk(document_id=doc.id, chunk_type="project", content="x", embedding=_vector()))
        await session.commit()
        doc_id = doc.id
    async with factory() as session:
        row = (await session.execute(text("SELECT metadata FROM documents WHERE id = :i"), {"i": doc_id})).scalar_one()
        chunk = (await session.execute(text("SELECT metadata FROM chunks WHERE document_id = :i"), {"i": doc_id})).scalar_one()
    assert row == {} and chunk == {}
