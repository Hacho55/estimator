"""Regresiones de privacidad de la ingesta: sal, modo en memoria, cobertura del olvido, solapamientos y etiquetas."""

from __future__ import annotations

import json
import re
import threading
from collections import Counter
from collections.abc import Iterator
from types import SimpleNamespace

import pytest

from app.config import DEMO_PSEUDONYM_SALT, get_settings
from app.ingestion.forget import main as forget_main
from app.ingestion.loaders.base import Blob
from app.ingestion.locking import corpus_lock, corpus_lock_target
from app.ingestion.orchestrator import IngestionError, _pseudonymize, demo_dir, run_ingestion
from app.ingestion.parsers import default_registry
from app.ingestion.pii import ForgetError, Pseudonymizer, forget_subject, value_hmac
from app.ingestion.pii.hashing import InsecureSaltError, legacy_value_hmac, require_private_salt
from app.ingestion.pii.pseudonymizer import Span
from app.persistence.repositories import InMemoryJobsRepository, InMemoryMappingStore
from app.schemas.ingestion import Document, DocumentMetadata
from tests.test_ingestion_pipeline import real_catalog

NAME = "Laura Fernández"
SOURCE = "meeting_transcripts"
TRANSCRIPT = f"# TR-2026-0001 · salud · 2026-01-10\n[00:00:01] {NAME} (cliente): Hola, buenos días.\n"


class PersistentMemoryStore(InMemoryMappingStore):
    persistent = True


HISTORY = b'{"budget_id": "BUDGET-2026-0001", "version": 1, "client": {"name": "Cliente de Prueba, S.L.", "kind": "company"}}'


class OneFileLoader:
    def __init__(self, text: str = TRANSCRIPT) -> None:
        self.text = text

    def load(self, source) -> Iterator[Blob]:
        if source.name == "historical_budgets":
            yield Blob("h.json", HISTORY)
        else:
            yield Blob("a.txt", self.text.encode())


def finder(*needles: str):
    def analyze(text: str):
        return [
            SimpleNamespace(entity_type="PERSON", start=m.start(), end=m.end(), score=0.9)
            for needle in needles
            for m in re.finditer(re.escape(needle), text)
        ]

    return analyze


@pytest.fixture
def canonical(tmp_path, monkeypatch):
    path = tmp_path / "ingestion" / "documents"
    monkeypatch.setenv("INGESTION_DOCUMENTS_DIR", str(path))
    monkeypatch.setenv("INGESTION_QUARANTINE_DIR", str(tmp_path / "ingestion" / "quarantine"))
    get_settings.cache_clear()
    return path


def ingest(store, **overrides):
    args = dict(
        catalog=real_catalog(), loader=OneFileLoader(), registry=default_registry(), jobs=InMemoryJobsRepository(),
        mapping_store=store, pseudonymizer=Pseudonymizer(store, analyzer=finder(NAME)),
    )
    return run_ingestion(SOURCE, **{**args, **overrides})


# ------------------------------------------------------------------ sal


@pytest.mark.parametrize("salt", [DEMO_PSEUDONYM_SALT, "corta", "a" * 40, "", "01234567" * 4])
def test_persistent_ingestion_requires_a_private_salt(canonical, monkeypatch, salt) -> None:
    monkeypatch.setenv("PSEUDONYM_HASH_SALT", salt)
    get_settings.cache_clear()
    with pytest.raises(InsecureSaltError):
        require_private_salt()
    store, jobs = PersistentMemoryStore(), InMemoryJobsRepository()
    with pytest.raises(IngestionError) as exc:
        ingest(store, jobs=jobs)
    assert exc.value.code == "insecure_salt" and not canonical.exists()
    assert [j.error_code for j in jobs._jobs.values()] == ["insecure_salt"]


@pytest.mark.parametrize(("length", "ok"), [(31, False), (32, True)])
def test_salt_length_limit(monkeypatch, length, ok) -> None:
    monkeypatch.setenv("PSEUDONYM_HASH_SALT", "0123456789abcdefghijklmnopqrstuvwxyz"[:length])
    get_settings.cache_clear()
    if ok:
        require_private_salt()
    else:
        with pytest.raises(InsecureSaltError):
            require_private_salt()


def test_persistent_ingestion_rejects_another_store_salt_or_directory(canonical, tmp_path) -> None:
    store = PersistentMemoryStore()
    cases = [
        ("pseudonymizer_mismatch", {"pseudonymizer": Pseudonymizer(InMemoryMappingStore(), analyzer=finder(NAME))}),
        ("pseudonymizer_mismatch", {"pseudonymizer": Pseudonymizer(store, salt=DEMO_PSEUDONYM_SALT, analyzer=finder(NAME))}),
        ("non_canonical_dir", {"write_dir": tmp_path / "otra"}),
    ]
    for code, overrides in cases:
        with pytest.raises(IngestionError) as exc:
            ingest(store, **overrides)
        assert exc.value.code == code
    assert not canonical.exists() and not (tmp_path / "otra").exists()


# ------------------------------------------------------------------ modo en memoria


def test_in_memory_runs_never_touch_the_canonical_directory(canonical) -> None:
    published = ingest(PersistentMemoryStore())
    before = published.output_path.read_bytes()
    assert published.output_path == canonical / f"{SOURCE}.jsonl"
    demo = ingest(InMemoryMappingStore())
    assert demo.output_path == demo_dir() / "documents" / f"{SOURCE}.jsonl" and demo.output_path.exists()
    assert published.output_path.read_bytes() == before
    with pytest.raises(IngestionError) as exc:
        ingest(InMemoryMappingStore(), write_dir=canonical / ".." / canonical.name)
    assert exc.value.code == "in_memory_canonical_dir"


# ------------------------------------------------------------------ cobertura del olvido


def test_forget_refuses_a_directory_that_does_not_cover_the_sources(canonical, tmp_path) -> None:
    store = PersistentMemoryStore()
    output = ingest(store).output_path
    before = output.read_bytes()
    output.unlink()  # La instantánea canónica no está (movida, borrada a mano…).
    with pytest.raises(ForgetError) as exc:
        forget_subject([NAME], store=store, operator="dpo")
    assert exc.value.code == "documents_not_covered" and store.forget_log == []
    assert store.get("PERSON", value_hmac("PERSON", NAME)) is not None
    assert forget_subject([NAME], store=store, operator="dpo", dry_run=True).missing_sources == [SOURCE]
    output.write_bytes(before)
    # Una carpeta vacía pasada a mano es solo una copia más: se purga la canónica igualmente.
    empty = tmp_path / "vacia"
    empty.mkdir()
    assert forget_subject([NAME], store=store, documents_dir=empty, operator="dpo").documents_removed
    assert output.read_text(encoding="utf-8") == ""


def test_missing_ok_allows_a_source_that_never_published(canonical) -> None:
    store = PersistentMemoryStore()
    Pseudonymizer(store, analyzer=finder(NAME)).apply(NAME, source_name="nunca", source_id="ref-1")
    canonical.mkdir(parents=True)
    Pseudonymizer(store, analyzer=finder(NAME)).apply(NAME, source_name="otra", source_id="ref-2")
    with pytest.raises(ForgetError):
        forget_subject([NAME], store=store, operator="dpo")
    with pytest.raises(ForgetError) as exc:  # Eximir una fuente no exime a las demás.
        forget_subject([NAME], store=store, operator="dpo", missing_ok=["nunca"])
    assert "otra" in str(exc.value) and store.get("PERSON", value_hmac("PERSON", NAME)) and store.forget_log == []
    assert forget_subject([NAME], store=store, operator="dpo", missing_ok=["nunca", "otra"]).mappings_deleted == 1


def test_cli_documents_option_adds_to_the_canonical_directory(canonical, tmp_path, monkeypatch) -> None:
    store = PersistentMemoryStore()
    output = ingest(store).output_path
    copy = tmp_path / "copia.jsonl"
    copy.write_bytes(output.read_bytes())
    monkeypatch.setattr("app.ingestion.forget._store", lambda _in_memory: (store, None))
    assert forget_main(["--name", NAME, "--operator", "dpo", "--documents", str(copy)]) == 0
    assert output.read_text(encoding="utf-8") == "" and copy.read_text(encoding="utf-8") == ""


def test_an_extra_copy_does_not_stand_in_for_the_canonical_snapshot(canonical, tmp_path) -> None:
    store = PersistentMemoryStore()
    output = ingest(store).output_path
    copy = tmp_path / "copia.jsonl"
    output.rename(copy)
    before = copy.read_bytes()
    with pytest.raises(ForgetError) as exc:
        forget_subject([NAME], store=store, documents_dir=[canonical, copy], operator="dpo")
    assert exc.value.code == "documents_not_covered" and copy.read_bytes() == before


def test_purging_through_a_symlink_rewrites_the_real_file(canonical, tmp_path) -> None:
    store = PersistentMemoryStore()
    output = ingest(store).output_path
    real, link = tmp_path / "real.jsonl", tmp_path / "enlace.jsonl"
    real.write_bytes(output.read_bytes())
    link.symlink_to(real)
    forget_subject([NAME], store=store, documents_dir=[canonical, link], operator="dpo")
    assert real.read_text(encoding="utf-8") == "" and link.is_symlink()


def test_forget_is_retryable_after_the_last_document_is_gone(canonical, monkeypatch) -> None:
    store = PersistentMemoryStore()
    output = ingest(store).output_path
    real = store.forget
    monkeypatch.setattr(store, "forget", lambda *_a, **_k: (_ for _ in ()).throw(RuntimeError("caída")))
    with pytest.raises(RuntimeError):
        forget_subject([NAME], store=store, operator="dpo")
    monkeypatch.setattr(store, "forget", real)
    assert output.read_text(encoding="utf-8") == ""  # Vacía, pero sigue siendo la instantánea de la fuente.
    assert forget_subject([NAME], store=store, operator="dpo").mappings_deleted == 1


def test_dry_run_reads_a_copy_without_creating_a_lock(canonical, tmp_path) -> None:
    store = PersistentMemoryStore()
    output = ingest(store).output_path
    copy = tmp_path / "solo_lectura" / "copia.jsonl"
    copy.parent.mkdir()
    copy.write_bytes(output.read_bytes())
    report = forget_subject([NAME], store=store, documents_dir=copy, operator="dpo", dry_run=True)
    assert report.documents_removed and sorted(p.name for p in copy.parent.iterdir()) == ["copia.jsonl"]


def test_with_a_persistent_store_an_explicit_path_never_replaces_the_canonical_one(canonical, tmp_path) -> None:
    store = PersistentMemoryStore()
    output = ingest(store).output_path
    copy = tmp_path / "copia.jsonl"
    copy.write_bytes(output.read_bytes())
    forget_subject([NAME], store=store, documents_dir=copy, operator="dpo")
    assert output.read_text(encoding="utf-8") == "" and copy.read_text(encoding="utf-8") == ""


def test_an_extract_does_not_prove_the_snapshot_was_reviewed(canonical) -> None:
    store = PersistentMemoryStore()
    output = ingest(store).output_path
    extract = canonical / "extracto.jsonl"
    extract.write_text(output.read_text(encoding="utf-8").replace(NAME, "Otra"), encoding="utf-8")
    output.unlink()
    with pytest.raises(ForgetError) as exc:
        forget_subject([NAME], store=store, operator="dpo")
    assert exc.value.code == "documents_not_covered"


def test_a_symlink_named_differently_does_not_cover_the_source(canonical, tmp_path) -> None:
    store = PersistentMemoryStore()
    output = ingest(store).output_path
    outside = tmp_path / "fuera" / output.name
    outside.parent.mkdir()
    output.rename(outside)
    (canonical / "extracto.jsonl").symlink_to(outside)
    with pytest.raises(ForgetError) as exc:
        forget_subject([NAME], store=store, operator="dpo")
    assert exc.value.code == "documents_not_covered"


def test_dry_run_creates_nothing(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv("INGESTION_DOCUMENTS_DIR", str(tmp_path / "no" / "existe"))
    get_settings.cache_clear()
    forget_subject(["Nadie"], store=PersistentMemoryStore(), operator="dpo", dry_run=True)
    assert list(tmp_path.iterdir()) == []


def test_no_documents_still_waits_for_a_running_ingestion(canonical) -> None:
    import time

    store = PersistentMemoryStore()
    canonical.mkdir(parents=True)
    done = threading.Event()
    with corpus_lock(canonical):
        worker = threading.Thread(target=lambda: (forget_subject([NAME], store=store, operator="dpo", skip_documents=True), done.set()))
        worker.start()
        time.sleep(0.3)
        assert not done.is_set()
    worker.join(5)
    assert done.is_set()


def test_cli_warns_when_nothing_matches(canonical, capsys) -> None:
    canonical.mkdir(parents=True)
    assert forget_main(["--name", "Nadie", "--operator", "dpo", "--in-memory"]) == 0
    assert "ninguna correspondencia coincide" in capsys.readouterr().err


# ------------------------------------------------------------------ bloqueo de corpus


def test_forget_waits_for_a_running_ingestion_and_then_finds_its_documents(canonical) -> None:
    """La ingesta ya registró la correspondencia pero no ha publicado: el olvido espera y borra lo publicado."""
    store = PersistentMemoryStore()
    mapped, resume = threading.Event(), threading.Event()
    results: dict[str, object] = {}

    def analyze(text: str):
        if store.find_by_hmacs([value_hmac("PERSON", NAME)]) and not mapped.is_set():
            mapped.set()
            assert resume.wait(10)
        return finder(NAME)(text)

    loader = OneFileLoader(TRANSCRIPT + "".join(f"[00:00:0{n}] {NAME} (cliente): Frase {n}.\n" for n in range(2, 6)))
    ingestion = threading.Thread(target=lambda: ingest(store, loader=loader, pseudonymizer=Pseudonymizer(store, analyzer=analyze)))
    # El contenido (primer análisis) registra; el siguiente análisis del documento se detiene antes de publicar.
    forget = threading.Thread(target=lambda: results.update(report=forget_subject([NAME], store=store, operator="dpo")))
    try:  # Primera publicación: la carpeta canónica aún no existe.
        ingestion.start()
        assert mapped.wait(10)
        forget.start()
        forget.join(0.4)
        assert forget.is_alive()
        resume.set()
        ingestion.join(10)
        forget.join(10)
    finally:
        resume.set()
    report = results["report"]
    assert report.mappings_deleted == 1 and len(report.documents_removed) == 5
    assert (canonical / f"{SOURCE}.jsonl").read_text(encoding="utf-8") == ""


def test_corpus_lock_does_not_create_the_documents_directory(tmp_path) -> None:
    target = tmp_path / "documents"
    with corpus_lock(target, target):
        assert not target.exists() and corpus_lock_target(target).parent == tmp_path.resolve()


# ------------------------------------------------------------------ JSONL y teléfonos


def test_unicode_line_separator_does_not_break_the_purge(tmp_path) -> None:
    store = InMemoryMappingStore()
    text = Pseudonymizer(store, analyzer=finder(NAME)).apply(f"uno dos {NAME}", source_name="s", source_id="r").text
    path = tmp_path / "s.jsonl"
    document = {"id": "d", "content": text, "metadata": {"source_name": "s", "source_id": "r"}}
    path.write_text(json.dumps(document, ensure_ascii=False) + "\n", encoding="utf-8")
    assert forget_subject([NAME], store=store, documents_dir=tmp_path, operator="dpo").documents_removed == ["d"]


@pytest.mark.parametrize("variant", ["612345678", "+34 612 345 678", "0034612345678", "612-34-56-78", "(+34) 612.345.678"])
def test_phone_variants_share_the_mapping(variant) -> None:
    store = InMemoryMappingStore()
    Pseudonymizer(store, analyzer=finder()).apply("Llama al 612 345 678", source_name="s", source_id="r")
    assert forget_subject([variant], store=store, operator="dpo", skip_documents=True).mappings_deleted == 1


@pytest.mark.parametrize("written", ["12345678Z", "12.345.678-Z", "12345678-Z", "X-1234567-L", "X-1.234.567-L"])
def test_formatted_identifiers_are_detected_at_ingestion(written) -> None:
    store = InMemoryMappingStore()
    out = Pseudonymizer(store, analyzer=finder()).apply(f"DNI: {written}.", source_name="s", source_id="r").text
    assert written not in out and out.endswith(".") and store.find_by_hmacs([value_hmac("DNI", written)])


@pytest.mark.parametrize("variant", ["12345678z", "12345678-Z", "12.345.678-Z"])
def test_dni_variants_share_the_mapping(variant) -> None:
    store = InMemoryMappingStore()
    Pseudonymizer(store, analyzer=finder()).apply("DNI 12345678Z", source_name="s", source_id="r")
    assert forget_subject([variant], store=store, operator="dpo", skip_documents=True).mappings_deleted == 1


@pytest.mark.parametrize("stored", ["612 345 678", "+34 612 345 678", "612345678", "612-34-56-78", "612 345-678", "612.345.678"])
def test_mappings_stored_before_the_canonical_form_are_still_found(stored) -> None:
    store = InMemoryMappingStore()
    old = legacy_value_hmac("PHONE", stored)
    store.get_or_create("PHONE", old, lambda _n: "+34 600000001", {"source_name": "s", "source_id": "r"})
    assert forget_subject(["612 345 678"], store=store, operator="dpo", skip_documents=True).mappings_deleted == 1


# ------------------------------------------------------------------ solapamientos


def test_partial_overlap_leaves_nothing_detected_in_clear() -> None:
    text = f"Contacto {NAME} laura@acme.es mañana"
    cut = text.index("@")

    def analyze(_text):  # PERSON más largo que el email y que se come solo su principio.
        return [Span("PERSON", text.index("Laura"), cut, 0.9)]

    out = Pseudonymizer(InMemoryMappingStore(), analyzer=analyze).apply(text, source_name="s", source_id="r").text
    assert not any(part in out for part in ("Laura", "Fernández", "laura", "acme")) and "@example.test" in out
    assert "<PERSON>" in out  # El email desborda al nombre: se tacha sin correspondencia dudosa.
    assert out.startswith("Contacto ") and out.endswith(" mañana")


def test_the_whole_name_left_by_an_overlap_keeps_its_mapping() -> None:
    text = f"{NAME} laura@acme.es"
    store = InMemoryMappingStore()
    Pseudonymizer(store, analyzer=lambda _t: [Span("PERSON", 0, len(text), 0.9)]).apply(text, source_name="s", source_id="r")
    assert store.get("PERSON", value_hmac("PERSON", NAME)) and store.get("EMAIL", value_hmac("EMAIL", "laura@acme.es"))


def test_structured_leftover_is_redacted_generically() -> None:
    text = "ref ABCDEFGHIJ fin"

    def analyze(_text):
        return [Span("PHONE_NUMBER", 4, 11, 0.9), Span("IBAN_CODE", 9, 14, 0.9)]

    out = Pseudonymizer(InMemoryMappingStore(), analyzer=analyze).apply(text, source_name="s", source_id="r").text
    assert "<IBAN>" in out and not any(c in out for c in "CDFGJ") and out.endswith(" fin")


# ------------------------------------------------------------------ etiquetas y claves


def test_a_role_dropped_for_pii_is_also_removed_from_the_turn_header() -> None:
    role = f"{NAME} (externa)"  # Un rol con paréntesis no rompe la reconstrucción de la cabecera.
    document = _document(extra={"format": "tagged", "role": role, "speaker": "Ana"})
    document.content = f"Ana ({role}): hola"

    def only_alone(text: str):  # Aislado detecta el nombre entero; dentro del turno, solo «Laura».
        return finder(NAME)(text) if text == role else finder("Laura")(text)

    _pseudonymize(document, Pseudonymizer(InMemoryMappingStore(), analyzer=only_alone), Counter())
    assert "Laura" not in document.content and "Fernández" not in document.content
    assert "(participante): hola" in document.content and document.metadata.extra["role"] == "participante"


def _document(**meta) -> Document:
    base = dict(
        source_name="s", source_location="x", layer="rag", access_level="internal", contains_pii=True, catalog_version="1",
        source_id="ref-1", ingested_at="2026-01-01T00:00:00Z", parser_name="p", parser_version="1",
    )
    return Document(id="d", content="Texto", metadata=DocumentMetadata(**{**base, **meta}))


def test_labels_and_derived_keys_never_carry_pii() -> None:
    email = "laura@acme.es"
    document = _document(
        sector=f"salud {NAME}", project_type="mvp",
        extra={
            "hours_by_phase": {f"Fase {email}": 10.0, "Análisis": 5.0}, "role": NAME,
            "technologies": ["React", "MuleSoft", email, NAME, "React@Node.js"], "version": 1, email: 10,
        },
    )
    _pseudonymize(document, Pseudonymizer(InMemoryMappingStore(), analyzer=finder(NAME, "mvp")), Counter())
    dumped = document.model_dump_json()
    assert not any(x in dumped for x in (email, "Laura", "Fernández", "React@Node"))
    meta = document.metadata
    assert meta.sector is None and meta.project_type == "mvp"  # Vocabulario cerrado: aunque el detector lo confunda.
    assert meta.extra["technologies"] == ["React", "MuleSoft"] and meta.extra["role"] == "participante"
    assert sorted(meta.extra["hours_by_phase"].values()) == [5.0, 10.0] and "Análisis" in meta.extra["hours_by_phase"]
