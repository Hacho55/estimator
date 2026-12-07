"""El olvido contra Postgres real (BBDD de test): borra ``documents``/``chunks`` y espera a las ingestas en curso."""

from __future__ import annotations

import asyncio
import threading
import uuid
from functools import partial

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session

import app.ingestion.pii.forget as forget_module
from app.config import async_database_url, get_settings, sync_database_url
from app.errors import ForgetPendingError, NotInCorpusError
from app.ingestion.corpus import find_corpus_document
from app.ingestion.pii import forget_subject, value_hmac
from app.persistence.repositories import SqlMappingStore
from app.persistence.vector_store import CORPUS_LOCK_KEY, SqlVectorStore
from app.schemas.vector_search import IngestRequest
from app.services.vector_index import VectorIndexer
from tests.test_forget import SALT
from tests.vector_helpers import IDENTITY, FakeEmbedder, make_document

pytestmark = pytest.mark.postgres


@pytest.fixture
async def factory(postgres_test_database):
    engine = create_async_engine(async_database_url(get_settings().DATABASE_URL))
    yield async_sessionmaker(engine, expire_on_commit=False)
    await engine.dispose()


@pytest.fixture
def sync_engine(postgres_test_database):
    engine = create_engine(sync_database_url(get_settings().DATABASE_URL))
    yield engine
    engine.dispose()


@pytest.fixture
async def uid(factory):
    value = f"test-{uuid.uuid4().hex[:12]}"
    yield value
    async with factory() as session:  # Solo lo de este test; los chunks caen en cascada.
        await session.execute(text("DELETE FROM documents WHERE source_path LIKE :p"), {"p": f"%{value}%"})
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


def _lock_is_free(engine) -> bool:
    """Desde otro engine: ¿se puede tomar el bloqueo exclusivo ahora? Si lo toma, lo suelta."""
    with engine.connect() as conn:
        got = conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": CORPUS_LOCK_KEY}).scalar_one()
        if got:
            conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": CORPUS_LOCK_KEY})
        conn.commit()
    return bool(got)


async def _ingest(factory, document, embedder=None, corpus=None):
    reader = (corpus if corpus is not None else {document.id: document}).get
    indexer = VectorIndexer(SqlVectorStore(factory), reader, embedder or FakeEmbedder(), IDENTITY)
    return await indexer.ingest(IngestRequest(source_path=document.id, document_type="historical_budget", content=document))


async def _counts(factory, source_id: str) -> tuple[int, int]:
    async with factory() as session:
        docs = (await session.execute(text("SELECT count(*) FROM documents WHERE metadata->>'source_id' = :s"), {"s": source_id})).scalar_one()
        chunks = (
            await session.execute(
                text("SELECT count(*) FROM chunks WHERE document_id IN (SELECT id FROM documents WHERE metadata->>'source_id' = :s)"),
                {"s": source_id},
            )
        ).scalar_one()
    return docs, chunks


async def test_forget_vector_sources_deletes_only_those_documents_and_is_idempotent(factory, sync_engine, uid):
    mine, other = make_document(f"{uid}a"), make_document(f"{uid}b")
    await _ingest(factory, mine)
    await _ingest(factory, other)
    docs, chunks = await _counts(factory, mine.metadata.source_id)
    assert docs == 1 and chunks >= 2
    with Session(sync_engine) as session:
        store = SqlMappingStore(session)
        assert store.forget_vector_sources([mine.metadata.source_id], dry_run=True) == (1, chunks)
        assert await _counts(factory, mine.metadata.source_id) == (1, chunks)  # La vista previa no borra.
        assert store.forget_vector_sources([mine.metadata.source_id], dry_run=False) == (1, chunks)
        assert store.forget_vector_sources([mine.metadata.source_id], dry_run=False) == (0, 0)
        assert store.forget_vector_sources([], dry_run=False) == (0, 0)
    assert await _counts(factory, mine.metadata.source_id) == (0, 0)
    assert (await _counts(factory, other.metadata.source_id))[0] == 1  # Otro original intacto, con sus chunks.
    assert (await _counts(factory, other.metadata.source_id))[1] >= 2


async def test_the_exclusive_lock_waits_for_an_ingest_in_flight(factory, sync_engine, uid):
    doc = make_document(uid)
    started, release = asyncio.Event(), asyncio.Event()

    class Gated(FakeEmbedder):
        async def __call__(self, texts):
            started.set()
            await release.wait()
            return await super().__call__(texts)

    acquired, done = threading.Event(), threading.Event()

    def forget_side() -> None:
        with Session(sync_engine) as session, SqlMappingStore(session).exclusive_corpus_lock():
            acquired.set()
        done.set()

    task = asyncio.create_task(_ingest(factory, doc, Gated()))
    await asyncio.wait_for(started.wait(), 5)
    thread = threading.Thread(target=forget_side)
    thread.start()
    assert not await asyncio.to_thread(acquired.wait, 0.7)  # La ingesta tiene el bloqueo compartido.
    release.set()
    await task
    assert await asyncio.to_thread(done.wait, 5)  # En cuanto termina, entra y lo suelta.
    thread.join()
    assert _lock_is_free(sync_engine)  # Tras salir del contexto nadie lo retiene.
    with Session(sync_engine) as session:
        with SqlMappingStore(session).exclusive_corpus_lock():
            assert not _lock_is_free(sync_engine)  # Dentro, sí está tomado.
        assert _lock_is_free(sync_engine)
        with pytest.raises(RuntimeError), SqlMappingStore(session).exclusive_corpus_lock():
            raise RuntimeError("falla dentro")
    assert _lock_is_free(sync_engine)  # Y tras una excepción también se libera.


def _write_corpus(folder, document, pseudonym: str):
    """Un ``historical_budgets.jsonl`` real cuyo documento lleva el seudónimo; devuelve el documento tal como lo lee producción."""
    titled = document.model_copy(update={"metadata": document.metadata.model_copy(update={"title": f"Presupuesto de {pseudonym}"})})
    folder.mkdir(parents=True)
    (folder / "historical_budgets.jsonl").write_text(titled.model_dump_json() + "\n", encoding="utf-8")
    return find_corpus_document(folder, titled.id)


@pytest.fixture
def documents_dir(tmp_path, monkeypatch):
    monkeypatch.setenv("INGESTION_DOCUMENTS_DIR", str(tmp_path / "documents"))
    get_settings.cache_clear()
    yield tmp_path / "documents"
    get_settings.cache_clear()


def _subject(sync_engine, uid, doc, pseudonym):
    name = f"Sujeto {uid}"
    h = value_hmac("PERSON", name, salt=SALT)
    with Session(sync_engine, expire_on_commit=False) as session:
        SqlMappingStore(session).get_or_create(
            "PERSON", h, lambda attempt: pseudonym, {"source_name": "historical_budgets", "source_id": doc.metadata.source_id}
        )
    return name, h


def _last_vacuums(sync_engine) -> dict[str, object]:
    """``last_vacuum`` (VACUUM manual) de ``chunks`` y ``documents``, desde una conexión nueva (las estadísticas son por transacción)."""
    with sync_engine.connect() as conn:
        rows = conn.execute(text("SELECT relname, last_vacuum FROM pg_stat_user_tables WHERE relname IN ('chunks', 'documents')"))
        return dict(rows.all())


def _cleanup(sync_engine, subject_hmac, operator) -> None:
    with Session(sync_engine) as session:
        session.execute(text("DELETE FROM pseudonym_mappings WHERE value_hmac = :h"), {"h": subject_hmac})
        session.execute(text("DELETE FROM forget_audit_log WHERE operator = :o"), {"o": operator})
        session.commit()


async def test_forgetting_a_subject_removes_their_vectors_and_the_real_jsonl_end_to_end(factory, sync_engine, uid, documents_dir):
    doc, bystander = make_document(f"{uid}s"), make_document(f"{uid}t")
    pseudonym, operator = f"Pseudo{uid.replace('-', '')}", f"op-{uid}"
    canonical = _write_corpus(documents_dir, doc, pseudonym)
    reader = partial(find_corpus_document, documents_dir)
    await _ingest(factory, canonical, corpus={canonical.id: canonical})
    await _ingest(factory, bystander)  # Otro original, fuera del corpus en disco: no se toca.
    name, subject_hmac = _subject(sync_engine, uid, doc, pseudonym)
    try:
        before = _last_vacuums(sync_engine)
        with Session(sync_engine, expire_on_commit=False) as session:
            report = forget_subject([name], store=SqlMappingStore(session), operator=operator, salt=SALT)
        assert report.mappings_deleted == 1 and report.vector_documents_removed == 1 and report.vector_chunks_removed >= 2
        assert report.vector_tables_vacuumed is True
        after = _last_vacuums(sync_engine)
        assert all(after[table] is not None and after[table] != before[table] for table in ("chunks", "documents"))
        assert await _counts(factory, doc.metadata.source_id) == (0, 0)
        assert (await _counts(factory, bystander.metadata.source_id))[0] == 1
        assert pseudonym not in (documents_dir / "historical_budgets.jsonl").read_text(encoding="utf-8")
        assert reader(canonical.id) is None
        indexer = VectorIndexer(SqlVectorStore(factory), reader, FakeEmbedder(), IDENTITY)
        with pytest.raises(NotInCorpusError):
            await indexer.ingest(IngestRequest(source_path=canonical.id, document_type="historical_budget", content=canonical))
        assert await _counts(factory, doc.metadata.source_id) == (0, 0)
    finally:
        _cleanup(sync_engine, subject_hmac, operator)


async def test_a_preview_leaves_no_pending_mark(factory, sync_engine, uid):
    doc = make_document(f"{uid}v")
    await _ingest(factory, doc)
    _, subject_hmac = _subject(sync_engine, uid, doc, f"Pseudo{uid.replace('-', '')}")
    try:
        with Session(sync_engine, expire_on_commit=False) as session:
            store = SqlMappingStore(session)
            (row,) = store.find_by_hmacs([subject_hmac])
            store.forget_vector_sources([doc.metadata.source_id], dry_run=True, pending=[(doc.metadata.source_id, row.id)])
            left = session.execute(
                text("SELECT count(*) FROM vector_forget_pending WHERE source_id = :s"), {"s": doc.metadata.source_id}
            ).scalar_one()
        assert left == 0 and (await _counts(factory, doc.metadata.source_id))[0] == 1
    finally:
        _cleanup(sync_engine, subject_hmac, f"op-{uid}")


async def test_no_documents_leaves_the_corpus_so_a_later_ingest_can_reindex_the_original(factory, sync_engine, uid, documents_dir):
    """Límite aceptado de ``--no-documents``: borra vectores y correspondencias, pero el JSONL conserva el documento."""
    doc = make_document(f"{uid}n")
    pseudonym, operator = f"Pseudo{uid.replace('-', '')}", f"op-{uid}"
    canonical = _write_corpus(documents_dir, doc, pseudonym)
    await _ingest(factory, canonical, corpus={canonical.id: canonical})
    name, subject_hmac = _subject(sync_engine, uid, doc, pseudonym)
    try:
        with Session(sync_engine, expire_on_commit=False) as session:
            report = forget_subject([name], store=SqlMappingStore(session), operator=operator, salt=SALT, skip_documents=True)
        assert report.vector_documents_removed == 1 and await _counts(factory, doc.metadata.source_id) == (0, 0)
        assert pseudonym in (documents_dir / "historical_budgets.jsonl").read_text(encoding="utf-8")
        reader = partial(find_corpus_document, documents_dir)
        indexer = VectorIndexer(SqlVectorStore(factory), reader, FakeEmbedder(), IDENTITY)
        await indexer.ingest(IngestRequest(source_path=canonical.id, document_type="historical_budget", content=canonical))
        assert (await _counts(factory, doc.metadata.source_id))[0] == 1  # Vuelve a entrar.
    finally:
        _cleanup(sync_engine, subject_hmac, operator)


async def test_after_a_forget_that_fails_half_way_the_original_cannot_come_back_until_it_is_repeated(
    factory, sync_engine, uid, documents_dir, monkeypatch
):
    """SQL borrado y confirmado, JSONL sin purgar: la ingesta de en medio se rechaza, y otro olvido del mismo original no la abre."""
    doc = make_document(f"{uid}p")
    pseudonym, operator = f"Pseudo{uid.replace('-', '')}", f"op-{uid}"
    canonical = _write_corpus(documents_dir, doc, pseudonym)
    await _ingest(factory, canonical)
    name, subject_hmac = _subject(sync_engine, uid, doc, pseudonym)
    other_name, other_hmac = _subject(sync_engine, f"{uid}-otro", doc, f"Otro{uid.replace('-', '')}")
    real = forget_module._purge_documents

    def broken(*args, **kwargs):
        raise OSError("disco")

    def forget(subject):
        with Session(sync_engine, expire_on_commit=False) as session:
            return forget_subject([subject], store=SqlMappingStore(session), operator=operator, salt=SALT)

    try:
        monkeypatch.setattr(forget_module, "_purge_documents", broken)
        with pytest.raises(OSError):
            forget(name)
        monkeypatch.setattr(forget_module, "_purge_documents", real)
        assert find_corpus_document(documents_dir, canonical.id) == canonical  # El corpus aún lo tiene.
        embedder = FakeEmbedder()
        with pytest.raises(ForgetPendingError):
            await _ingest(factory, canonical, embedder)
        forget(other_name)  # Otro sujeto del mismo original: su olvido termina, el primero sigue pendiente.
        with pytest.raises(ForgetPendingError):
            await _ingest(factory, canonical, embedder)
        assert embedder.calls == [] and await _counts(factory, doc.metadata.source_id) == (0, 0)
        assert forget(name).mappings_deleted == 1  # El reintento termina la purga y retira la marca.
        assert find_corpus_document(documents_dir, canonical.id) is None
        async with factory() as session:
            left = (
                await session.execute(text("SELECT count(*) FROM vector_forget_pending WHERE source_id = :s"), {"s": doc.metadata.source_id})
            ).scalar_one()
        assert left == 0
    finally:
        _cleanup(sync_engine, subject_hmac, operator)
        _cleanup(sync_engine, other_hmac, operator)
