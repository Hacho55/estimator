"""El olvido llega a ``documents``/``chunks``: orden de las operaciones, vista previa y reintento (sin BBDD)."""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

import pytest

import app.ingestion.pii.forget as forget_module
from app.config import get_settings
from app.ingestion.pii import Pseudonymizer, forget_subject, opaque_id, value_hmac
from app.persistence.repositories import InMemoryMappingStore
from app.rag.embedding.cache import VectorCache
from tests.test_forget import NAME, SALT, _analyzer


class RecordingStore(InMemoryMappingStore):
    """Tabla persistente falsa que anota el orden de las operaciones y simula las filas vectoriales por ``source_id``."""

    persistent = True

    def __init__(self) -> None:
        super().__init__()
        self.events: list[str] = []
        self.pending: set[tuple[str, int]] = set()
        self.vector_rows: dict[str, int] = {}  # source_id -> chunks (un documento por fuente)
        self.vacuumed_after: list[list[str]] = []  # Los eventos ya ocurridos en cada VACUUM.

    @contextmanager
    def exclusive_corpus_lock(self) -> Iterator[None]:
        self.events.append("lock")
        try:
            yield
        finally:
            self.events.append("unlock")

    def find_by_hmacs(self, hmacs):
        self.events.append("find")
        return super().find_by_hmacs(hmacs)

    def forget_vector_sources(self, source_ids: Iterable[str], *, dry_run: bool, pending: Iterable[tuple[str, int]] = ()) -> tuple[int, int]:
        if not dry_run:
            self.pending |= set(pending)
        hit = [s for s in set(source_ids) if s in self.vector_rows]
        counts = (len(hit), sum(self.vector_rows[s] for s in hit))
        self.events.append(f"vectors:{'dry' if dry_run else 'delete'}")
        if not dry_run:
            for s in hit:
                del self.vector_rows[s]
        return counts

    def vacuum_vector_tables(self) -> bool:
        self.vacuumed_after.append(list(self.events))
        return True

    def forget(self, ids, **kwargs):
        ids = list(ids)
        self.events.append("mappings")
        self.pending = {(s, m) for s, m in self.pending if m not in ids}  # Como el ON DELETE CASCADE.
        return super().forget(ids, **kwargs)


@pytest.fixture
def world(tmp_path, monkeypatch):
    """Una persona en dos fuentes, instantáneas canónicas por fuente y filas vectoriales de ambos originales."""
    monkeypatch.setenv("INGESTION_DOCUMENTS_DIR", str(tmp_path / "documents"))
    get_settings.cache_clear()
    store = RecordingStore()
    p = Pseudonymizer(store, salt=SALT, analyzer=_analyzer)
    folder = tmp_path / "documents"
    folder.mkdir()
    ids = {}
    for i, source in enumerate(("actas", "presupuestos")):
        sid = opaque_id(source, f"x-{i}", salt=SALT)
        ids[source] = sid
        out = p.apply(f"Contacto {NAME}.", source_name=source, source_id=sid)
        doc = {"id": f"doc-{i}", "content": out.text, "metadata": {"source_id": sid, "source_name": source}}
        (folder / f"{source}.jsonl").write_text(json.dumps(doc, ensure_ascii=False) + "\n", encoding="utf-8")
        store.vector_rows[sid] = 3
    store.vector_rows["otro-original"] = 2
    store.events.clear()
    yield store, folder, ids
    get_settings.cache_clear()


def _jsonl_docs(folder: Path) -> int:
    return sum(len([line for line in f.read_text(encoding="utf-8").splitlines() if line.strip()]) for f in folder.glob("*.jsonl"))


def test_a_real_forget_takes_the_lock_first_then_deletes_vectors_then_documents_then_mappings(world, monkeypatch) -> None:
    store, folder, _ = world
    purged_after: list[list[str]] = []
    real = forget_module._purge_documents

    def spy(path, subjects, *, dry_run):
        purged_after.append(list(store.events))
        return real(path, subjects, dry_run=dry_run)

    monkeypatch.setattr(forget_module, "_purge_documents", spy)
    report = forget_subject([NAME], store=store, operator="dpo", salt=SALT)
    assert store.events[0] == "lock" and store.events[-1] == "unlock"
    assert store.events.index("find") < store.events.index("vectors:delete") < store.events.index("mappings")
    assert purged_after and all("vectors:delete" in seen and "mappings" not in seen for seen in purged_after)
    assert (report.vector_documents_removed, report.vector_chunks_removed) == (2, 6)
    assert store.vector_rows == {"otro-original": 2} and _jsonl_docs(folder) == 0 and report.mappings_deleted == 1
    assert store.pending == set()


def test_dry_run_counts_vectors_but_neither_locks_nor_deletes(world) -> None:
    store, folder, ids = world
    report = forget_subject([NAME], store=store, operator="dpo", salt=SALT, dry_run=True)
    assert "lock" not in store.events and "vectors:delete" not in store.events and "mappings" not in store.events
    assert (report.vector_documents_removed, report.vector_chunks_removed) == (2, 6)
    assert set(ids.values()) <= set(store.vector_rows) and _jsonl_docs(folder) == 2


def test_no_documents_also_deletes_vectors_under_the_lock(world) -> None:
    store, folder, _ = world
    report = forget_subject([NAME], store=store, operator="dpo", salt=SALT, skip_documents=True)
    assert store.events[0] == "lock" and store.events[-1] == "unlock"
    assert store.events.index("find") < store.events.index("vectors:delete") < store.events.index("mappings")
    assert report.vector_documents_removed == 2 and store.vector_rows == {"otro-original": 2}
    assert _jsonl_docs(folder) == 2 and store.pending == set()  # --no-documents no toca los JSONL ni deja marca.


def test_a_crash_between_the_sql_delete_and_the_jsonl_purge_is_finished_by_repeating(world, monkeypatch) -> None:
    store, folder, ids = world
    real = forget_module._purge_documents
    monkeypatch.setattr(forget_module, "_purge_documents", lambda *a, **k: (_ for _ in ()).throw(RuntimeError("cae el proceso")))
    with pytest.raises(RuntimeError):
        forget_subject([NAME], store=store, operator="dpo", salt=SALT)
    assert store.vector_rows == {"otro-original": 2} and _jsonl_docs(folder) == 2  # SQL hecho, JSONL y correspondencias no.
    assert {source_id for source_id, _ in store.pending} == set(ids.values())  # Nadie puede reindexarlos mientras tanto.
    assert store.events[-1] == "unlock"  # El bloqueo se suelta aunque el proceso falle.
    assert store.find_by_hmacs([value_hmac("PERSON", NAME, salt=SALT)])
    monkeypatch.setattr(forget_module, "_purge_documents", real)
    report = forget_subject([NAME], store=store, operator="dpo", salt=SALT)
    assert report.vector_documents_removed == 0 and report.vector_chunks_removed == 0  # Idempotente.
    assert _jsonl_docs(folder) == 0 and report.mappings_deleted == 1
    assert store.find_by_hmacs([value_hmac("PERSON", NAME, salt=SALT)]) == [] and store.pending == set()


def test_the_first_cache_sweep_happens_after_the_sql_delete(world, monkeypatch) -> None:
    store, _, _ = world
    real = VectorCache.forget_sources

    def spy(self, source_ids, *, dry_run=False):
        store.events.append("cache")
        return real(self, source_ids, dry_run=dry_run)

    monkeypatch.setattr(VectorCache, "forget_sources", spy)
    forget_subject([NAME], store=store, operator="dpo", salt=SALT)
    assert "cache" in store.events and store.events.index("vectors:delete") < store.events.index("cache") < store.events.index("mappings")


def test_a_failing_cache_sweep_leaves_the_sql_deleted_and_the_mappings_to_retry(world, monkeypatch) -> None:
    store, folder, _ = world
    real = VectorCache.forget_sources
    monkeypatch.setattr(VectorCache, "forget_sources", lambda *a, **k: (_ for _ in ()).throw(OSError("disco")))
    with pytest.raises(OSError):
        forget_subject([NAME], store=store, operator="dpo", salt=SALT)
    assert store.vector_rows == {"otro-original": 2} and store.events[-1] == "unlock" and "mappings" not in store.events
    assert store.find_by_hmacs([value_hmac("PERSON", NAME, salt=SALT)]) and _jsonl_docs(folder) == 2
    monkeypatch.setattr(VectorCache, "forget_sources", real)
    report = forget_subject([NAME], store=store, operator="dpo", salt=SALT)
    assert report.mappings_deleted == 1 and _jsonl_docs(folder) == 0


def test_a_real_forget_vacuums_the_vector_tables_once_after_releasing_the_lock(world) -> None:
    store, _, _ = world
    report = forget_subject([NAME], store=store, operator="dpo", salt=SALT)
    assert report.vector_tables_vacuumed is True
    assert len(store.vacuumed_after) == 1 and store.vacuumed_after[0][-1] == "unlock"  # Fuera del bloqueo, al final.
    assert "mappings" in store.vacuumed_after[0]


def test_no_vacuum_on_a_preview_or_when_no_vector_row_was_deleted(world) -> None:
    store, _, _ = world
    assert forget_subject([NAME], store=store, operator="dpo", salt=SALT, dry_run=True).vector_tables_vacuumed is False
    store.vector_rows.clear()  # Como un reintento: las filas ya no están.
    assert forget_subject([NAME], store=store, operator="dpo", salt=SALT).vector_tables_vacuumed is False
    assert store.vacuumed_after == []


def test_a_failed_vacuum_does_not_undo_a_finished_forget(world, monkeypatch) -> None:
    store, folder, _ = world
    monkeypatch.setattr(store, "vacuum_vector_tables", lambda: (_ for _ in ()).throw(RuntimeError("sin conexión")))
    report = forget_subject([NAME], store=store, operator="dpo", salt=SALT)
    assert report.vector_tables_vacuumed is False and report.mappings_deleted == 1 and _jsonl_docs(folder) == 0


def test_the_in_memory_store_has_no_vector_tables_to_vacuum() -> None:
    assert InMemoryMappingStore().vacuum_vector_tables() is False


class _Diagnostic:
    def __init__(self, message: str) -> None:
        self.message_primary = message


class _RawConnection:
    """Conexión psycopg falsa: el VACUUM de ``notice_on`` emite un aviso, como Postgres cuando no se es dueño de la tabla."""

    def __init__(self, notice_on: str | None) -> None:
        self.handlers, self.notice_on = [], notice_on

    def add_notice_handler(self, handler) -> None:
        self.handlers.append(handler)

    def remove_notice_handler(self, handler) -> None:
        self.handlers.remove(handler)


class _Connection:
    def __init__(self, raw: _RawConnection) -> None:
        self.connection = type("Pooled", (), {"driver_connection": raw})()
        self.raw, self.statements = raw, []

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def execution_options(self, **_):
        return self

    def execute(self, statement):
        self.statements.append(str(statement))
        if self.raw.notice_on and self.raw.notice_on in str(statement):
            for handler in list(self.raw.handlers):
                handler(_Diagnostic(f'skipping "{self.raw.notice_on}" --- only table or database owner can vacuum it'))


class _Session:
    def __init__(self, conn: _Connection) -> None:
        engine = type("Engine", (), {"connect": lambda _self: conn})()
        self._bind = type("Bind", (), {"engine": engine})()

    def get_bind(self):
        return self._bind


@pytest.mark.parametrize("notice_on, expected", [(None, True), ("documents", False), ("chunks", False)])
def test_a_vacuum_skipped_by_postgres_is_not_reported_as_done(notice_on, expected) -> None:
    from app.persistence.repositories import SqlMappingStore

    raw = _RawConnection(notice_on)
    conn = _Connection(raw)
    assert SqlMappingStore(_Session(conn)).vacuum_vector_tables() is expected
    assert conn.statements == ["VACUUM (ANALYZE) chunks", "VACUUM (ANALYZE) documents"] and raw.handlers == []
