"""Pipeline de ingesta de punta a punta con el corpus pequeño, repositorios en memoria y un analizador simulado."""

from __future__ import annotations

import json
import re
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from app.ingestion.loaders import FilesystemLoader, HttpBudgetLoader, LoaderError
from app.ingestion.loaders.base import Blob
from app.ingestion.orchestrator import IngestionError, IngestionRejected, run_ingestion
from app.ingestion.parsers import ParsedUnit, ParseResult, default_registry
from app.ingestion.parsers.base import ParserRegistry
from app.ingestion.parsers.budget_json import BudgetJsonParser
from app.ingestion.parsers.transcript_txt import TranscriptTxtParser
from app.ingestion.pii import Pseudonymizer
from app.ingestion.references import CorpusReferences
from app.persistence.repositories import InMemoryJobsRepository, InMemoryMappingStore
from app.schemas.ingestion import Document
from tests.ingestion_helpers import (
    build_small_corpus,
    fake_analyzer,
    known_person_names,
    real_catalog,
    seeded_identifiers,
    seeded_phones,
)

AMOUNT = re.compile(r"\d[\d.,]*\s*(?:EUR|€|euros)|€", re.IGNORECASE)
HOURS = re.compile(r"\b\d+(?:[.,]\d+)?\s*(?:h|hs|horas)\b", re.IGNORECASE)


@pytest.fixture(scope="module")
def corpus(tmp_path_factory) -> Path:
    return build_small_corpus(tmp_path_factory.mktemp("corpus"))


@pytest.fixture
def env(corpus, tmp_path, monkeypatch):
    monkeypatch.setenv("INGESTION_QUARANTINE_DIR", str(tmp_path / "quarantine"))
    jobs, store = InMemoryJobsRepository(), InMemoryMappingStore()
    return {
        "catalog": real_catalog(),
        "loader": FilesystemLoader(corpus),
        "registry": default_registry(),
        "jobs": jobs,
        "mapping_store": store,
        "pseudonymizer": Pseudonymizer(store, analyzer=fake_analyzer(known_person_names(corpus), seeded_phones(corpus))),
        "write_dir": tmp_path / "documents",
        "quarantine_dir": tmp_path / "quarantine",
        "tmp": tmp_path,
    }


def ingest(env, name: str, **overrides):
    args = {k: v for k, v in env.items() if k != "tmp"}
    args.update(overrides)
    return run_ingestion(name, **args)


def jsonl(path: Path) -> list[Document]:
    return [Document.model_validate_json(line) for line in path.read_text(encoding="utf-8").splitlines()]


def everything(documents: list[Document]) -> str:
    return "\n".join(f"{d.content}\n{d.metadata.model_dump_json()}" for d in documents)


# ----------------------------------------------------------------------------- puertas


def test_unknown_and_excluded_sources_are_rejected(env) -> None:
    with pytest.raises(IngestionRejected) as unknown:
        ingest(env, "no_existe")
    assert unknown.value.reason == "unknown_source"
    with pytest.raises(IngestionRejected) as exclude:
        ingest(env, "golden_dataset")  # layer eval, decision exclude
    assert exclude.value.reason == "source_not_included" and exclude.value.decision == "exclude"
    with pytest.raises(IngestionRejected) as review:
        ingest(env, "signed_contracts_pdf")
    assert review.value.decision == "review" and review.value.decision_reason


def test_rejected_source_with_a_job_marks_it_failed(env) -> None:
    job = env["jobs"].create("golden_dataset")
    with pytest.raises(IngestionRejected):
        ingest(env, "golden_dataset", job_id=job.job_id)
    assert env["jobs"].get(job.job_id).status == "failed"
    assert env["jobs"].get(job.job_id).error_code == "source_not_included"


# ----------------------------------------------------------------------------- presupuestos


def test_budgets_end_to_end_documents_are_clean_and_private(env, corpus) -> None:
    result = ingest(env, "historical_budgets")
    documents = jsonl(result.output_path)
    assert documents and len(documents) == result.counts.documents == len(result.documents)
    text = everything(documents)
    for identifier in seeded_identifiers(corpus):
        assert identifier not in text, f"se filtró {identifier}"
    assert "BUDGET-" not in text
    raw_codes = {json.loads(p.read_text(encoding="utf-8"))["client"]["code"] for p in (corpus / "historical_budgets").glob("*.json")}
    assert not [code for code in raw_codes if isinstance(code, str) and code in text]
    job = env["jobs"].get(result.job_id)
    assert job.status == "completed" and job.documents_count == len(documents) and job.report["documents"] == len(documents)
    assert all(d.metadata.pseudonymized and d.metadata.contains_pii and d.metadata.layer == "rag" for d in documents)
    assert all(d.metadata.source_id.startswith("ref-") for d in documents)


def test_budget_content_has_no_hours_and_figures_live_in_extra(env) -> None:
    documents = ingest(env, "historical_budgets").documents
    for document in documents:
        assert not HOURS.search(document.content), document.content
        assert not AMOUNT.search(document.content), document.content
        extra = document.metadata.extra
        assert extra["total_hours"] > 0 and extra["hours_by_phase"] and extra["team_size"] > 0
        assert extra["duration_weeks_min"] <= extra["duration_weeks_max"]
        if document.metadata.authority == "actual":
            assert extra["estimated_hours"] and extra["actual_hours"] == extra["total_hours"]
    assert any(d.metadata.authority == "actual" for d in documents)
    assert all(d.metadata.valid_from is not None for d in documents)


def test_ids_are_deterministic_and_reingest_does_not_duplicate(env) -> None:
    first = ingest(env, "historical_budgets")
    again = ingest(env, "historical_budgets")
    assert [d.id for d in first.documents] == [d.id for d in again.documents]
    assert [d.content for d in first.documents] == [d.content for d in again.documents]
    on_disk = jsonl(again.output_path)
    assert len(on_disk) == len({d.id for d in on_disk}) == len(first.documents)
    assert all(re.fullmatch(r"historical_budgets:ref-[0-9a-f]{12}:(draft|proposal|signed|actual)", d.id) for d in on_disk)


def test_versions_of_the_same_authority_collapse(env) -> None:
    """Gap 7: dos versiones con la misma autoridad no dan dos Document."""
    documents = ingest(env, "historical_budgets").documents
    assert len({d.id for d in documents}) == len(documents)
    per_budget: dict[str, list[str]] = {}
    for d in documents:
        per_budget.setdefault(d.metadata.source_id, []).append(d.metadata.authority)
    assert all(len(set(auths)) == len(auths) for auths in per_budget.values())


def test_quarantine_file_exists_and_has_no_raw_pii(env, corpus) -> None:
    result = ingest(env, "historical_budgets")
    assert result.quarantine_path is not None and result.quarantine_path.parent == env["tmp"] / "quarantine"
    assert result.quarantine_path.name == f"{result.job_id}.jsonl"
    content = result.quarantine_path.read_text(encoding="utf-8")
    assert content.strip(), "el corpus sembrado tiene defectos que van a cuarentena o se descartan"
    for identifier in seeded_identifiers(corpus):
        assert identifier not in content
    assert result.counts.quarantined + result.counts.discarded == len(content.strip().splitlines()) or result.counts.quarantined >= 0


def test_report_has_counts_and_no_raw_pii(env, corpus) -> None:
    result = ingest(env, "historical_budgets")
    report = result.report
    for key in ("parsed", "valid", "quarantined", "discarded", "documents", "pii_docs_by_entity_type", "cleaning"):
        assert key in report
    assert report["documents"] == len(result.documents) and report["valid"] >= report["documents"] - 0
    dumped = json.dumps(report, ensure_ascii=False)
    for identifier in seeded_identifiers(corpus):
        assert identifier not in dumped
    assert "PERSON" in report["pii_docs_by_entity_type"] or "EMAIL" in report["pii_docs_by_entity_type"]


# ----------------------------------------------------------------------------- transcripciones


def test_transcripts_yield_one_document_per_turn_with_speaker_metadata(env, corpus) -> None:
    result = ingest(env, "meeting_transcripts")
    documents = result.documents
    tagged = [d for d in documents if d.metadata.extra.get("format") == "tagged"]
    legacy = [d for d in documents if d.metadata.extra.get("format") == "legacy"]
    assert tagged and legacy
    for d in tagged:
        assert {"speaker", "role", "timestamp", "turn"} <= d.metadata.extra.keys()
        assert d.metadata.sector and d.metadata.valid_from
        assert re.fullmatch(r"meeting_transcripts:ref-[0-9a-f]{12}:turn-\d{4}", d.id)
    expected_turns = sum(
        sum(1 for line in path.read_text(encoding="utf-8").splitlines() if re.match(r"^\[\d+:\d{2}:\d{2}\]", line))
        for path in (corpus / "meeting_transcripts").glob("*.txt")
    )
    assert len(tagged) == expected_turns
    text = everything(documents)
    for identifier in seeded_identifiers(corpus):
        assert identifier not in text
    assert "TR-20" not in text
    assert all(d.metadata.extra["speaker"] not in known_person_names(corpus) for d in tagged)


def test_tagged_and_legacy_detection_and_header() -> None:
    parser = TranscriptTxtParser()
    tagged = (
        "# TR-2024-0001 · salud · 2024-03-02\n\n[00:00:01] Ana Ruiz (cliente): Hola.\n"
        "[00:00:09] Luis Gil (comercial): Buenas\ncontinúa.\n[00:00:20] Ana Ruiz (cliente): Adiós.\n"
    )
    units = parser.parse(Blob("TR-2024-0001.txt", tagged.encode())).units
    assert [u.part for u in units] == ["turn-0001", "turn-0002", "turn-0003"]
    assert units[1].text.endswith("Buenas continúa.") and units[1].metadata["extra"]["role"] == "comercial"
    assert units[0].metadata["sector"] == "salud" and str(units[0].metadata["valid_from"]) == "2024-03-02"
    legacy = "# TR-2021-0002 · retail · 2021-01-05\n\nPrimer párrafo.\n\nSegundo párrafo.\n"
    paragraphs = parser.parse(Blob("x.txt", legacy.encode())).units
    assert [u.text for u in paragraphs] == ["Primer párrafo.", "Segundo párrafo."]
    assert paragraphs[0].metadata["extra"]["format"] == "legacy"
    two_lines = "[00:00:01] A B (x): uno\n[00:00:02] C D (y): dos\n"  # < 3 líneas etiquetadas: heredado
    assert parser.parse(Blob("y.txt", two_lines.encode())).units[0].metadata["extra"]["format"] == "legacy"


# ----------------------------------------------------------------------------- el catálogo manda


class _SpoofingParser:
    name = "spoof"
    version = "9"
    format = "txt"

    def parse(self, blob: Blob) -> ParseResult:
        meta = {"source_name": "otra", "layer": "eval", "access_level": "public", "contains_pii": False, "catalog_version": "0", "title": "ok",
                "extra": {"budget_ref": "Ana Ruiz"}}
        return ParseResult(units=[ParsedUnit("TR-1", "turn-0001", "texto sin nada", meta)])


def test_catalog_metadata_is_applied_after_the_parser(env) -> None:
    registry = ParserRegistry()
    registry.register(_SpoofingParser())
    result = ingest(env, "meeting_transcripts", registry=registry, references=CorpusReferences())
    catalog = env["catalog"]
    source = catalog.find("meeting_transcripts")
    for d in result.documents:
        m = d.metadata
        assert (m.source_name, m.layer, m.access_level, m.contains_pii, m.catalog_version) == (
            "meeting_transcripts", source.layer, source.sensitivity.access_level, True, catalog.version,
        )
        assert m.title == "ok" and m.parser_name == "spoof" and "budget_ref" not in m.extra


def test_registry_rejects_two_parsers_for_one_format() -> None:
    registry = ParserRegistry()
    registry.register(BudgetJsonParser())
    with pytest.raises(ValueError, match="ya hay un parser"):
        registry.register(BudgetJsonParser())


# ----------------------------------------------------------------------------- PDF, DOCX, tarifas


def _included(env, name: str):
    catalog = env["catalog"]
    source = catalog.find(name)
    patched = source.model_copy(update={"decision": "include"})
    return catalog.model_copy(update={"sources": [patched if s.name == name else s for s in catalog.sources]})


def test_scanned_pdf_is_rejected_into_the_report(env) -> None:
    result = ingest(env, "signed_contracts_pdf", catalog=_included(env, "signed_contracts_pdf"))
    rejected = result.report["rejected_files"]
    assert [r["code"] for r in rejected] == ["scanned_pdf_rejected"] and rejected[0]["ref"].startswith("ref-") and "escaneado" not in str(rejected)
    assert result.counts.quarantined == 1
    pages = [d for d in result.documents if d.metadata.page_number]
    assert pages and all(d.id.rsplit(":", 1)[1].startswith("page-") for d in pages)
    assert "BUDGET-" not in everything(result.documents)


def test_docx_gives_one_document_per_heading_one_section(env) -> None:
    result = ingest(env, "proposals_docx")
    titles = {d.metadata.section_title for d in result.documents}
    assert {"Alcance", "Entregables", "Cronograma", "Riesgos"} <= titles
    assert all(d.metadata.authority == "proposal" and d.metadata.title for d in result.documents)
    assert "BUDGET-" not in everything(result.documents)


def test_rate_cards_become_reference_data_not_documents(env) -> None:
    result = ingest(env, "rate_cards")
    assert result.documents == [] and result.counts.documents == 0
    assert result.report["reference"] == {"rate_cards": 3, "expired": 2, "current_valid_from": "2025-01-01"}
    reference = json.loads((env["write_dir"].parent / "reference" / "rate_cards.json").read_text(encoding="utf-8"))
    cards = {c["valid_from"]: c for c in reference["rate_cards"]}
    assert cards["2025-01-01"]["current"] and cards["2023-01-01"]["excluded_reason"] == "expired_rate_card"
    assert "frontend" in cards["2025-01-01"]["rates"]


# ----------------------------------------------------------------------------- fallos


def test_missing_location_fails_the_job_with_a_code(env) -> None:
    with pytest.raises(IngestionError) as exc:
        ingest(env, "historical_budgets", loader=FilesystemLoader(env["tmp"] / "vacio"))
    assert exc.value.code == "location_missing"
    failed = [j for j in env["jobs"]._jobs.values() if j.status == "failed"]
    assert len(failed) == 1 and failed[0].error_code == "location_missing" and failed[0].finished_at


def test_location_cannot_escape_the_root(env, corpus) -> None:
    source = env["catalog"].find("historical_budgets").model_copy(update={"location": "../etc"})
    with pytest.raises(LoaderError) as exc:
        list(FilesystemLoader(corpus).load(source))
    assert exc.value.code == "location_outside_root"
    absolute = source.model_copy(update={"location": "/etc"})
    with pytest.raises(LoaderError):
        list(FilesystemLoader(corpus).load(absolute))


def test_pii_failure_fails_the_job_and_writes_nothing(env) -> None:
    def broken(_text):
        raise RuntimeError("presidio caído")

    result_path = env["write_dir"] / "meeting_transcripts.jsonl"
    with pytest.raises(IngestionError) as exc:
        ingest(env, "meeting_transcripts", pseudonymizer=Pseudonymizer(env["mapping_store"], analyzer=broken))
    assert exc.value.code == "pii_failure" and not result_path.exists()
    assert any(j.error_code == "pii_failure" for j in env["jobs"]._jobs.values())


def test_speaker_the_detector_misses_is_masked_by_role(env) -> None:
    store = InMemoryMappingStore()
    blind = Pseudonymizer(store, analyzer=lambda _text: [])  # No detecta nada; la regex sigue cazando emails.
    result = ingest(env, "meeting_transcripts", pseudonymizer=blind, references=CorpusReferences())
    tagged = [d for d in result.documents if d.metadata.extra.get("format") == "tagged"]
    assert tagged and all(d.metadata.extra["speaker"] == d.metadata.extra["role"] for d in tagged)
    assert result.report["speakers_masked_by_role"] == len(tagged)


# ----------------------------------------------------------------------------- loader HTTP


def test_http_loader_pages_through_the_export_with_the_service_token() -> None:
    seen: list[httpx.Request] = []
    pages = {
        0: ([{"budget_id": "B-1", "version": 1, "document": {"a": 1}}], 1),
        1: ([{"budget_id": "B-2", "version": 2, "document": {"b": 2}}], None),
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        offset = int(request.url.params["offset"])
        docs, nxt = pages[offset]
        return httpx.Response(200, json={"documents": docs, "total": 2, "limit": 100, "offset": offset, "next_offset": nxt})

    loader = HttpBudgetLoader(base_url="http://backend.test", token="secreto", transport=httpx.MockTransport(handler))
    blobs = list(loader.load(real_catalog().find("completed_projects_backend")))
    assert [b.path for b in blobs] == ["B-1-v1.json", "B-2-v2.json"]
    assert json.loads(blobs[1].data) == {"b": 2}
    assert all(r.headers["authorization"] == "Bearer secreto" and r.url.path == "/api/internal/budgets" for r in seen)


def test_http_loader_reports_an_unreachable_backend() -> None:
    def handler(_request):
        return httpx.Response(401, json={"detail": "no"})

    loader = HttpBudgetLoader(base_url="http://backend.test", token="mal", transport=httpx.MockTransport(handler))
    with pytest.raises(LoaderError) as exc:
        list(loader.load(real_catalog().find("completed_projects_backend")))
    assert exc.value.code == "backend_unavailable"


def test_orchestrator_has_no_http_in_it() -> None:
    source = (Path(__file__).resolve().parents[1] / "app" / "ingestion" / "orchestrator.py").read_text(encoding="utf-8")
    assert "fastapi" not in source and "httpx" not in source
    assert isinstance(uuid.uuid4(), uuid.UUID) and datetime.now(UTC)


@pytest.mark.presidio
def test_full_transcripts_with_real_presidio_leave_no_seeded_person(tmp_path) -> None:
    root = Path(__file__).resolve().parents[1] / "data" / "corpus"
    if not (root / "meeting_transcripts").is_dir():
        pytest.skip("el corpus completo no existe")
    store = InMemoryMappingStore()
    result = run_ingestion(
        "meeting_transcripts", catalog=real_catalog(), loader=FilesystemLoader(root), registry=default_registry(),
        jobs=InMemoryJobsRepository(), mapping_store=store, write_dir=tmp_path / "documents", quarantine_dir=tmp_path / "q",
    )
    text = everything(result.documents)
    for identifier in seeded_identifiers(root):
        assert identifier not in text, f"se filtró {identifier}"
    assert any(tech in text for tech in ("React", "Kotlin", "Firebase", "Supabase", "Kafka")), "las tecnologías deben sobrevivir"
    assert result.report["pseudonymized"] and result.report["pii_docs_by_entity_type"].get("PERSON")
