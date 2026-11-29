"""Derecho al olvido de punta a punta con la tabla en memoria (y Postgres, marcado `postgres`)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.config import get_settings
from app.ingestion.forget import main
from app.ingestion.pii import ForgetError, Pseudonymizer, forget_subject, opaque_id, value_hmac
from app.persistence.repositories import InMemoryMappingStore, MappingStore
from tests.conftest import truncate_test_tables

SALT = "sal-de-test-0123456789"
AUDIT_SQL = "SELECT operator, mappings_deleted, subject_hmac, documents_affected FROM forget_audit_log"
NAME = "Laura Fernández"
OTHER = "Pedro Gil"


def _analyzer(text: str):
    found = []
    for needle in (NAME, OTHER):
        for m in re.finditer(re.escape(needle), text):
            found.append(SimpleNamespace(entity_type="PERSON", start=m.start(), end=m.end(), score=0.9))
    return found


def _seed(store: MappingStore, tmp_path: Path):
    """3 textos de 2 fuentes; devuelve el volcado JSONL y el seudónimo de Laura."""
    p = Pseudonymizer(store, salt=SALT, analyzer=_analyzer)
    texts = [
        ("actas", opaque_id("actas", "acta-1", salt=SALT), f"{NAME} pidió un portal de clientes."),
        ("actas", opaque_id("actas", "acta-2", salt=SALT), f"{OTHER} revisó el alcance."),
        ("presupuestos", opaque_id("presupuestos", "BUDGET-2024-0001", salt=SALT), f"Contacto {NAME} y {OTHER}."),
    ]
    docs = []
    for i, (source, sid, text) in enumerate(texts):
        out = p.apply(text, source_name=source, source_id=sid)
        docs.append({"id": f"doc-{i}", "content": out.text, "metadata": {"source_id": sid, "source_name": source}})
    dump = tmp_path / "documents.jsonl"
    dump.write_text("".join(json.dumps(d, ensure_ascii=False) + "\n" for d in docs), encoding="utf-8")
    pseudonym = store.find_by_hmacs([value_hmac("PERSON", NAME, salt=SALT)])[0].pseudonym
    return dump, pseudonym, p


def check_forget_end_to_end(store: MappingStore, tmp_path: Path, audit) -> None:
    dump, pseudonym, p = _seed(store, tmp_path)
    assert NAME not in dump.read_text(encoding="utf-8")
    if store.persistent:  # Con tabla persistente el olvido revisa la carpeta canónica, una instantánea por fuente.
        folder = Path(get_settings().INGESTION_DOCUMENTS_DIR)
        folder.mkdir(parents=True)
        for line in dump.read_text(encoding="utf-8").splitlines():
            with (folder / f"{json.loads(line)['metadata']['source_name']}.jsonl").open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        dump.unlink()
        report = forget_subject([NAME], store=store, operator="dpo", salt=SALT, pseudonymizer=p)
        dump.write_text("".join(f.read_text(encoding="utf-8") for f in sorted(folder.glob("*.jsonl"))), encoding="utf-8")
    else:
        report = forget_subject([NAME], store=store, documents_dir=dump, operator="dpo", salt=SALT, pseudonymizer=p)

    assert report.mappings_deleted == 1 and store.find_by_hmacs([value_hmac("PERSON", NAME, salt=SALT)]) == []
    assert {s["source_name"] for s in report.sources} == {"actas", "presupuestos"} and len(report.sources) == 2
    remaining = [json.loads(line) for line in dump.read_text(encoding="utf-8").splitlines()]
    assert [d["id"] for d in remaining] == ["doc-1"] and sorted(report.documents_removed) == ["doc-0", "doc-2"]
    assert pseudonym not in dump.read_text(encoding="utf-8")
    entries = audit()
    assert len(entries) == 1 and entries[0]["operator"] == "dpo" and entries[0]["mappings_deleted"] == 1
    assert NAME not in json.dumps(entries, default=str) and NAME not in repr(report) and "Laura" not in repr(report)
    # El otro sujeto sigue intacto y, si Laura reaparece, recibe un seudónimo nuevo y sin relación.
    assert store.find_by_hmacs([value_hmac("PERSON", OTHER, salt=SALT)])
    new = p.apply(NAME, source_name="actas", source_id="ref-nuevo").text
    assert new != pseudonym and not set(new.split()) & set(pseudonym.split())


def test_forget_end_to_end_in_memory(tmp_path) -> None:
    store = InMemoryMappingStore()
    check_forget_end_to_end(store, tmp_path, lambda: store.forget_log)


def test_reappearance_gets_a_different_pseudonym(tmp_path) -> None:
    store = InMemoryMappingStore()
    dump, pseudonym, p = _seed(store, tmp_path)
    forget_subject([NAME], store=store, documents_dir=dump, operator="dpo", salt=SALT, pseudonymizer=p)
    assert store.get("PERSON", value_hmac("PERSON", NAME, salt=SALT)) is None
    p.apply(NAME, source_name="actas", source_id="ref-nuevo")
    row = store.get("PERSON", value_hmac("PERSON", NAME, salt=SALT))
    assert row is not None and row.pseudonym != pseudonym
    assert row.sources[0]["source_id"] == "ref-nuevo" and len(row.sources) == 1


def test_without_retiring_a_fresh_process_would_rederive_the_same_pseudonym(tmp_path) -> None:
    """Límite documentado: el seudónimo sale del HMAC; sin retirarlo en el proceso, solo rotar la sal lo cambia."""
    store = InMemoryMappingStore()
    dump, pseudonym, _ = _seed(store, tmp_path)
    forget_subject([NAME], store=store, documents_dir=dump, operator="dpo", salt=SALT)
    again = Pseudonymizer(store, salt=SALT, analyzer=_analyzer).apply(NAME, source_name="s", source_id="x").text
    assert again == pseudonym


def test_dry_run_changes_nothing(tmp_path) -> None:
    store = InMemoryMappingStore()
    dump, _, _ = _seed(store, tmp_path)
    before = dump.read_text(encoding="utf-8")
    report = forget_subject([NAME], store=store, documents_dir=dump, operator="dpo", dry_run=True, salt=SALT)
    assert report.mappings_deleted == 1 and len(report.documents_removed) == 2
    assert dump.read_text(encoding="utf-8") == before and store.forget_log == []
    assert store.find_by_hmacs([value_hmac("PERSON", NAME, salt=SALT)])


def test_unknown_subject_is_a_noop(tmp_path) -> None:
    store = InMemoryMappingStore()
    report = forget_subject(["Nadie Conocido"], store=store, operator="dpo", salt=SALT, skip_documents=True)
    assert report.mappings_deleted == 0 and report.sources == [] and report.documents_removed == []


def test_forget_by_email_variant() -> None:
    store = InMemoryMappingStore()
    Pseudonymizer(store, salt=SALT, analyzer=lambda t: []).apply("Escribir a laura@acme.es", source_name="s", source_id="1")
    report = forget_subject(["Laura@Acme.es"], store=store, operator="dpo", salt=SALT, skip_documents=True)
    assert report.mappings_deleted == 1


def test_cli_in_memory_prints_report_without_names(capsys) -> None:
    assert main(["--name", NAME, "--operator", "dpo", "--in-memory", "--no-documents"]) == 0
    out = capsys.readouterr().out
    assert '"mappings_deleted": 0' in out and NAME not in out


def test_real_forget_without_the_documents_directory_is_refused(tmp_path) -> None:
    store = InMemoryMappingStore()
    _seed(store, tmp_path)
    missing = tmp_path / "no_existe"
    with pytest.raises(ForgetError) as exc:
        forget_subject([NAME], store=store, documents_dir=missing, operator="dpo", salt=SALT)
    assert exc.value.code == "documents_dir_missing"
    assert store.find_by_hmacs([value_hmac("PERSON", NAME, salt=SALT)]) and store.forget_log == []  # Nada cambió.
    # Con --no-documents explícito (o en dry-run) sí se permite.
    assert forget_subject([NAME], store=store, documents_dir=missing, operator="dpo", salt=SALT, dry_run=True).mappings_deleted == 1
    assert forget_subject([NAME], store=store, documents_dir=missing, skip_documents=True, operator="dpo", salt=SALT).mappings_deleted == 1


def test_cli_refuses_without_documents_and_accepts_no_documents(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setenv("INGESTION_DOCUMENTS_DIR", str(tmp_path / "no_existe"))
    get_settings.cache_clear()
    assert main(["--name", NAME, "--operator", "dpo", "--in-memory"]) == 2
    assert "documents_dir_missing" in capsys.readouterr().err
    assert main(["--name", NAME, "--operator", "dpo", "--in-memory", "--no-documents"]) == 0


def test_default_documents_directory_comes_from_the_setting_and_the_orchestrator_writes_there(tmp_path, monkeypatch) -> None:
    from app.ingestion.orchestrator import default_documents_dir

    monkeypatch.setenv("INGESTION_DOCUMENTS_DIR", str(tmp_path / "docs"))
    get_settings.cache_clear()
    assert default_documents_dir() == tmp_path / "docs"
    store = InMemoryMappingStore()
    dump, pseudonym, _ = _seed(store, tmp_path)
    target = tmp_path / "docs"
    target.mkdir()
    dump.rename(target / "x.jsonl")
    report = forget_subject([NAME], store=store, operator="dpo", salt=SALT)  # Sin documents_dir: usa el ajuste.
    assert sorted(report.documents_removed) == ["doc-0", "doc-2"] and pseudonym not in (target / "x.jsonl").read_text(encoding="utf-8")


def test_pseudonym_is_found_anywhere_in_the_serialized_document(tmp_path) -> None:
    """Título y ``extra`` también cuentan, no solo ``content``; y un documento de otra fuente no se toca."""
    store = InMemoryMappingStore()
    dump, pseudonym, _ = _seed(store, tmp_path)
    sid = json.loads(dump.read_text(encoding="utf-8").splitlines()[0])["metadata"]["source_id"]
    extra = {"id": "doc-meta", "content": "sin nombre", "metadata": {"source_id": sid, "title": f"Acta de {pseudonym}", "extra": {"n": [pseudonym]}}}
    other_source = {"id": "doc-otra", "content": pseudonym, "metadata": {"source_id": "ref-ajena"}}
    with dump.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(extra, ensure_ascii=False) + "\n" + json.dumps(other_source, ensure_ascii=False) + "\n")
    report = forget_subject([NAME], store=store, documents_dir=dump, operator="dpo", salt=SALT)
    assert "doc-meta" in report.documents_removed and "doc-otra" not in report.documents_removed
    assert "doc-meta" not in dump.read_text(encoding="utf-8") and "doc-otra" in dump.read_text(encoding="utf-8")


def test_forget_and_ingestion_writer_are_serialized_by_a_file_lock(tmp_path) -> None:
    import threading
    import time

    from app.ingestion.locking import file_lock, lock_path
    from app.ingestion.orchestrator import write_documents

    target = tmp_path / "docs.jsonl"
    started, finished = threading.Event(), threading.Event()
    with file_lock(target):
        assert lock_path(target).name == "docs.jsonl.lock"

        def writer():
            started.set()
            write_documents([], target)
            finished.set()

        thread = threading.Thread(target=writer)
        thread.start()
        started.wait(2)
        time.sleep(0.3)
        assert not finished.is_set()  # El escritor espera mientras el olvido tiene el bloqueo.
    thread.join(5)
    assert finished.is_set() and target.exists()


def test_forget_in_a_real_corpus_dump_if_present() -> None:
    root = Path(__file__).resolve().parents[1] / "data" / "corpus"
    if not (root / "seeded_people.yaml").is_file():
        pytest.skip("el corpus sembrado aún no existe")
    assert forget_subject(["Nadie Sembrado Inexistente"], store=InMemoryMappingStore(), operator="dpo", skip_documents=True).mappings_deleted == 0


@pytest.mark.postgres
def test_forget_end_to_end_postgres(tmp_path, monkeypatch) -> None:
    from sqlalchemy import text
    from sqlalchemy.orm import Session

    from app.persistence.database import get_engine
    from app.persistence.repositories import SqlMappingStore

    monkeypatch.setenv("INGESTION_DOCUMENTS_DIR", str(tmp_path / "documents"))
    get_settings.cache_clear()
    engine = get_engine()
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Postgres no disponible: {exc}")
    with Session(engine, expire_on_commit=False) as s:
        try:
            truncate_test_tables(s)
        except Exception as exc:  # noqa: BLE001
            s.rollback()
            pytest.skip(f"Faltan las migraciones: {exc}")
        try:
            check_forget_end_to_end(
                SqlMappingStore(s),
                tmp_path,
                lambda: [dict(r._mapping) for r in s.execute(text(AUDIT_SQL))],
            )
        finally:
            s.rollback()
            truncate_test_tables(s)
