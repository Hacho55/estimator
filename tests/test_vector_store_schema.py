"""Esquema del almacén vectorial (ADR 0010) sin BBDD: ORM, migración y URLs."""

from pathlib import Path

import pytest
from pgvector.sqlalchemy import Vector
from pydantic import ValidationError
from sqlalchemy import BigInteger, DateTime, String, Text
from sqlalchemy.dialects.postgresql import JSONB

from app.config import Settings, async_database_url, sync_database_url
from app.persistence.models import VECTOR_DIMENSIONS, Base

ROOT = Path(__file__).resolve().parents[1]


def _columns(table):
    return {c.name: c for c in Base.metadata.tables[table].columns}


def _indexes(table):
    return {
        i.name: (tuple(c.name for c in i.columns), bool(i.unique), i.dialect_options["postgresql"]["using"] or None)
        for i in Base.metadata.tables[table].indexes
    }


def test_documents_columns():
    cols = _columns("documents")
    assert list(cols) == ["id", "source_path", "document_type", "ingested_at", "metadata"]
    assert isinstance(cols["id"].type, BigInteger) and cols["id"].primary_key
    assert isinstance(cols["source_path"].type, Text) and not cols["source_path"].nullable
    assert isinstance(cols["document_type"].type, String) and cols["document_type"].type.length == 50
    assert not cols["document_type"].nullable
    assert isinstance(cols["ingested_at"].type, DateTime) and cols["ingested_at"].type.timezone
    assert not cols["ingested_at"].nullable and cols["ingested_at"].server_default is not None
    assert isinstance(cols["metadata"].type, JSONB) and not cols["metadata"].nullable
    assert cols["metadata"].server_default is not None


def test_chunks_columns():
    cols = _columns("chunks")
    assert list(cols) == ["id", "document_id", "chunk_type", "content", "embedding", "metadata", "created_at"]
    assert isinstance(cols["id"].type, BigInteger) and cols["id"].primary_key
    (fk,) = cols["document_id"].foreign_keys
    assert fk.target_fullname == "documents.id" and fk.ondelete == "CASCADE"
    assert not cols["document_id"].nullable
    assert cols["chunk_type"].type.length == 50 and not cols["chunk_type"].nullable
    assert isinstance(cols["content"].type, Text) and not cols["content"].nullable
    assert isinstance(cols["embedding"].type, Vector) and cols["embedding"].type.dim == VECTOR_DIMENSIONS == 1536
    assert cols["embedding"].nullable
    assert isinstance(cols["metadata"].type, JSONB) and not cols["metadata"].nullable
    assert isinstance(cols["created_at"].type, DateTime) and cols["created_at"].type.timezone
    assert not cols["created_at"].nullable and cols["created_at"].server_default is not None


def test_indexes_are_exactly_the_expected():
    assert _indexes("documents") == {"ix_documents_source_path": (("source_path",), True, None)}
    assert _indexes("chunks") == {
        "ix_chunks_document_id": (("document_id",), False, None),
        "ix_chunks_chunk_type": (("chunk_type",), False, None),
        "ix_chunks_metadata_gin": (("metadata",), False, "gin"),
    }


@pytest.mark.parametrize("path", ["alembic/versions/0003_vector_store.py", "app/persistence/models.py"])
def test_no_vector_index(path):
    text = (ROOT / path).read_text().lower()
    assert "hnsw" not in text and "ivfflat" not in text


@pytest.mark.parametrize("source", ["postgresql", "postgresql+psycopg", "postgresql+asyncpg"])
def test_url_derivation_changes_only_the_driver(source):
    url = f"{source}://usr:p%40ss%3Aw@db.example:5433/mibase"
    assert sync_database_url(url) == "postgresql+psycopg://usr:p%40ss%3Aw@db.example:5433/mibase"
    assert async_database_url(url) == "postgresql+asyncpg://usr:p%40ss%3Aw@db.example:5433/mibase"


@pytest.mark.parametrize(
    "url",
    [
        "postgresql+psycopg://u:p@h:5432/db?sslmode=require",
        "postgresql+asyncpg://u:p@h:5432/db?ssl=true",
        "mysql://u:p@h:3306/db",
        "sqlite:///x.db",
    ],
)
def test_settings_reject_bad_database_url(url):
    with pytest.raises(ValidationError):
        Settings(DATABASE_URL=url)


def test_a_rejected_url_does_not_leak_its_password():
    with pytest.raises(ValidationError) as error:
        Settings(DATABASE_URL="postgresql+psycopg://u:secreto-muy-largo@h:5432/db?sslmode=require")
    assert "secreto-muy-largo" not in str(error.value)
    with pytest.raises(ValidationError) as unparseable:
        Settings(DATABASE_URL="postgresql://u:secreto-muy-largo@h:no-es-puerto/db")
    assert "secreto-muy-largo" not in str(unparseable.value) and "no es una URL válida" in str(unparseable.value)


def test_database_engines_hide_sql_parameters(monkeypatch):
    from app.config import get_settings
    from app.persistence import database

    monkeypatch.setenv("DATABASE_URL", "postgresql+asyncpg://u:p@h:5432/db")
    get_settings.cache_clear()
    database.get_async_engine.cache_clear()
    database.get_engine.cache_clear()
    try:
        assert database.get_async_engine().sync_engine.hide_parameters is True
        assert database.get_engine().hide_parameters is True
    finally:
        database.get_async_engine.cache_clear()
        database.get_engine.cache_clear()
        get_settings.cache_clear()


def test_settings_accept_asyncpg_url():
    assert Settings(DATABASE_URL="postgresql+asyncpg://u:p@h:5432/db").DATABASE_URL.endswith("/db")


def test_database_settings_load_without_the_model_key(monkeypatch):
    from app.config import DatabaseSettings

    with monkeypatch.context() as patch:  # Se deshace antes del cierre de la fixture global, que carga Settings.
        patch.delenv("LITELLM_API_KEY")
        assert DatabaseSettings(_env_file=None).DATABASE_URL.startswith("postgresql")


def test_hnsw_ef_search_defaults_to_the_measured_value_and_stays_in_pgvector_range():
    assert Settings(_env_file=None).HNSW_EF_SEARCH == 120  # docs/tuning-pgvector.md
    for wrong in (0, 1001):
        with pytest.raises(ValidationError):
            Settings(_env_file=None, HNSW_EF_SEARCH=wrong)


def test_migration_0005_builds_the_measured_hnsw_index_concurrently_outside_a_transaction():
    source = (ROOT / "alembic/versions/0005_chunks_hnsw_halfvec.py").read_text()
    assert "autocommit_block()" in source and "CREATE INDEX CONCURRENTLY IF NOT EXISTS" in source
    assert "halfvec_cosine_ops) WITH (m = 16, ef_construction = 200)" in source and "ANALYZE chunks" in source
