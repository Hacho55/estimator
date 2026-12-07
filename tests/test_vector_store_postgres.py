"""Almacén vectorial contra Postgres real (BBDD de test): cascada, unicidad, dimensión e índices."""

import uuid

import pytest
from alembic.config import Config
from sqlalchemy import create_engine, select, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from alembic import command
from app.config import async_database_url, get_settings, sync_database_url
from app.persistence.models import VECTOR_DIMENSIONS, VectorChunk, VectorDocument
from app.persistence.vector_store import HNSW_INDEX, ranking_statement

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
    # Un solo índice vectorial: el HNSW halfvec de la migración 0005.
    assert [name for name, d in defs.items() if "hnsw" in d or "ivfflat" in d] == [HNSW_INDEX]


INDEX_DEFINITION = text(
    "SELECT o.opcname, c.reloptions, i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
    "JOIN pg_opclass o ON o.oid = i.indclass[0] WHERE c.relname = :name"
)


def _sync_engine():
    url = sync_database_url(get_settings().DATABASE_URL)
    assert url.rsplit("/", 1)[-1].endswith("_test")
    return create_engine(url)


def _index_definition():
    engine = _sync_engine()
    try:
        with engine.connect() as conn:
            return conn.execute(INDEX_DEFINITION, {"name": HNSW_INDEX}).first()
    finally:
        engine.dispose()


def test_the_hnsw_index_is_halfvec_cosine_with_the_measured_parameters():
    row = _index_definition()
    assert row is not None
    opclass, options, valid = row
    assert opclass == "halfvec_cosine_ops" and sorted(options) == ["ef_construction=200", "m=16"] and valid


def test_the_ranking_query_uses_the_index_when_the_sequential_scan_is_off():
    statement = ranking_statement([0.01] * VECTOR_DIMENSIONS, 5).compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    engine = _sync_engine()
    try:
        with engine.connect() as conn, conn.begin() as transaction:
            conn.execute(text("SET LOCAL enable_seqscan = off"))
            plan = "\n".join(row[0] for row in conn.execute(text(f"EXPLAIN {statement}")))
            transaction.rollback()
    finally:
        engine.dispose()
    assert f"Index Scan using {HNSW_INDEX}" in plan


def test_migration_0005_goes_down_and_up_again():
    config = Config("alembic.ini")
    try:
        command.downgrade(config, "0004")
        assert _index_definition() is None
    finally:
        command.upgrade(config, "head")
    assert _index_definition() is not None


def test_migration_0005_rebuilds_an_index_left_invalid_by_an_interrupted_build():
    """Un ``CONCURRENTLY`` interrumpido deja el índice inválido y Alembic en 0004: repetir ``upgrade`` lo rehace."""
    config = Config("alembic.ini")
    engine = _sync_engine()
    try:
        with engine.begin() as conn:  # El usuario del compose es superusuario: se simula la interrupción en el catálogo.
            conn.execute(text("UPDATE pg_index SET indisvalid = false WHERE indexrelid = CAST(:n AS regclass)"), {"n": HNSW_INDEX})
        assert _index_definition()[2] is False
        command.stamp(config, "0004")
        command.upgrade(config, "head")
    finally:
        engine.dispose()
    opclass, options, valid = _index_definition()
    assert valid is True and opclass == "halfvec_cosine_ops" and sorted(options) == ["ef_construction=200", "m=16"]


def test_migration_0005_refuses_a_valid_index_with_another_definition():
    config = Config("alembic.ini")
    engine = _sync_engine()
    try:
        command.downgrade(config, "0004")
        with engine.connect() as conn:
            conn.execute(text(f"CREATE INDEX {HNSW_INDEX} ON chunks USING hnsw ((embedding::halfvec(1536)) halfvec_cosine_ops) WITH (m = 8)"))
            conn.commit()
        with pytest.raises(RuntimeError, match="otra definición"):
            command.upgrade(config, "head")
    finally:
        with engine.connect() as conn:
            conn.execute(text(f"DROP INDEX IF EXISTS {HNSW_INDEX}"))
            conn.commit()
        engine.dispose()
        command.upgrade(config, "head")
    opclass, options, valid = _index_definition()
    assert valid is True and sorted(options) == ["ef_construction=200", "m=16"]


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
