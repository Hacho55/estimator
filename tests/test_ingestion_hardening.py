"""Endurecimiento de la ingesta tras la revisión externa: un test por hallazgo."""

from __future__ import annotations

from datetime import UTC, datetime

from app.ingestion.orchestrator import _pseudonymize
from app.ingestion.pii import Pseudonymizer
from app.persistence.repositories import InMemoryMappingStore
from app.schemas.ingestion import Document, DocumentMetadata
from tests.ingestion_helpers import fake_analyzer


def _document(content: str, **meta) -> Document:
    base = {
        "source_name": "s", "source_location": "x", "layer": "rag", "access_level": "internal", "contains_pii": True,
        "catalog_version": "1", "source_id": "ref-abc", "ingested_at": datetime.now(UTC), "parser_name": "p", "parser_version": "1",
    }
    return Document(id="s:ref-abc:p1", content=content, metadata=DocumentMetadata(**{**base, **meta}))


# --------------------------------------------------------------------------- 2: metadatos


def test_metadata_extra_title_and_section_are_pseudonymized_recursively() -> None:
    from collections import Counter

    name = "Laura Fernández"
    pseudo = Pseudonymizer(InMemoryMappingStore(), analyzer=fake_analyzer({name}))
    document = _document(
        f"{name} confirma el alcance.",
        title=f"Acta de {name}",
        section_title=f"Sección de {name}",
        extra={
            "notes": [f"Habló {name}", {"deep": [f"{name} otra vez"]}],
            "who": {"owner": name, "count": 3},
            "format": "tagged",
            "technologies": ["React"],
            "version": 2,
            "timestamp": "00:01:02",
        },
    )
    _pseudonymize(document, pseudo, Counter())
    dumped = document.model_dump_json()
    assert name not in dumped and "Laura" not in dumped
    extra = document.metadata.extra
    assert extra["technologies"] == ["React"] and extra["version"] == 2 and extra["timestamp"] == "00:01:02"
    assert extra["format"] == "tagged" and extra["who"]["count"] == 3


# --------------------------------------------------------------------------- helpers del pipeline

import json  # noqa: E402
from collections.abc import Iterator  # noqa: E402
from io import BytesIO  # noqa: E402

import pytest  # noqa: E402

from app.ingestion.loaders.base import Blob  # noqa: E402
from app.ingestion.orchestrator import IngestionError, run_ingestion  # noqa: E402
from app.ingestion.parsers import default_registry  # noqa: E402
from app.ingestion.references import CorpusReferences  # noqa: E402
from app.persistence.repositories import InMemoryJobsRepository  # noqa: E402
from tests.ingestion_helpers import real_catalog  # noqa: E402


class ListLoader:
    def __init__(self, blobs: list[Blob]) -> None:
        self._blobs = blobs

    def load(self, _source) -> Iterator[Blob]:
        yield from self._blobs


def ingest_blobs(name: str, blobs: list[Blob], tmp_path, **kwargs):
    jobs, store = InMemoryJobsRepository(), InMemoryMappingStore()
    result = run_ingestion(
        name, catalog=real_catalog(), loader=ListLoader(blobs), registry=default_registry(), jobs=jobs, mapping_store=store,
        pseudonymizer=Pseudonymizer(store, analyzer=lambda _t: []), write_dir=tmp_path / "documents",
        quarantine_dir=tmp_path / "quarantine", references=CorpusReferences(), **kwargs,
    )
    return result, jobs


def transcript(header_id: str | None, body: str = "Un párrafo sin etiquetas.") -> bytes:
    head = f"# {header_id} · retail · 2024-03-01\n" if header_id else ""
    return (head + body + "\n").encode()


# --------------------------------------------------------------------------- 6: identidad de fichero


def test_files_with_the_same_stem_in_different_folders_get_different_ids(monkeypatch) -> None:
    from app.ingestion.parsers import DocxParser, PdfParser, TranscriptTxtParser

    monkeypatch.setattr("app.ingestion.parsers.pdf.pdf_pages", lambda _data: [(1, "texto")])
    monkeypatch.setattr("app.ingestion.parsers.docx.docx_sections", lambda _data: ("T", [("S", "cuerpo")]))
    for parser, suffix in ((PdfParser(), "pdf"), (DocxParser(), "docx"), (TranscriptTxtParser(), "txt")):
        first = parser.parse(Blob(f"a/acta.{suffix}", transcript(None)))
        second = parser.parse(Blob(f"b/acta.{suffix}", transcript(None)))
        again = parser.parse(Blob(f"./a//acta.{suffix}", transcript(None)))
        assert first.units[0].original_id != second.units[0].original_id, suffix
        assert first.units[0].original_id == again.units[0].original_id == "a/acta"


def test_duplicate_explicit_transcript_ids_are_reported_and_the_second_is_not_ingested(tmp_path) -> None:
    result, jobs = ingest_blobs(
        "meeting_transcripts",
        [Blob("x/uno.txt", transcript("TR-2024-0001", "Primero.")), Blob("y/dos.txt", transcript("TR-2024-0001", "Segundo."))],
        tmp_path,
    )
    assert result.report["duplicate_source_ids"] == 1
    assert [r["code"] for r in result.report["rejected_files"]] == ["duplicate_source_id"]
    assert all("Segundo" not in d.content for d in result.documents) and result.counts.documents == 1
    assert "x/uno" not in json.dumps(result.report)  # Las rutas no salen en el informe (hallazgo 20).


# --------------------------------------------------------------------------- 7: instantánea vacía


def _bad_budget() -> bytes:
    return json.dumps({"budget_id": "BUDGET-2024-0001", "version": 1, "authority": "signed", "status": "completed"}).encode()


def test_authoritative_empty_run_replaces_the_previous_snapshot(tmp_path) -> None:
    first, _ = ingest_blobs("historical_budgets", [Blob("a.json", json.dumps(_valid_budget()).encode())], tmp_path)
    assert first.output_path.read_text(encoding="utf-8").strip()
    # Ahora la fuente solo trae un registro inválido: todo se descarta, pero la ejecución es válida y vacía.
    second, jobs = ingest_blobs("historical_budgets", [Blob("b.json", _bad_budget())], tmp_path)
    assert second.counts.documents == 0 and second.output_path is not None
    assert second.output_path == first.output_path and second.output_path.read_text(encoding="utf-8") == ""
    assert jobs.get(second.job_id).status == "completed"


def test_nothing_parsed_fails_the_job_and_keeps_the_old_snapshot(tmp_path) -> None:
    first, _ = ingest_blobs("historical_budgets", [Blob("a.json", json.dumps(_valid_budget()).encode())], tmp_path)
    before = first.output_path.read_text(encoding="utf-8")
    assert before.strip()
    jobs, store = InMemoryJobsRepository(), InMemoryMappingStore()
    with pytest.raises(IngestionError) as exc:
        run_ingestion(
            "historical_budgets", catalog=real_catalog(), loader=ListLoader([Blob("x.json", b"{no es json")]),
            registry=default_registry(), jobs=jobs, mapping_store=store, pseudonymizer=Pseudonymizer(store, analyzer=lambda _t: []),
            write_dir=tmp_path / "documents", quarantine_dir=tmp_path / "quarantine",
        )
    assert exc.value.code == "nothing_parsed"
    assert [j.error_code for j in jobs._jobs.values()] == ["nothing_parsed"]
    assert first.output_path.read_text(encoding="utf-8") == before


def _valid_budget(**changes) -> dict:
    base = {
        "budget_id": "BUDGET-2024-0007", "version": 1, "authority": "signed", "status": "completed",
        "client": {"name": "Acme Retail SL", "kind": "company"}, "client_profile": "Cadena minorista", "sector": "retail",
        "project_type": "ecommerce", "title": "Tienda online", "summary": "Tienda con catálogo y pagos.", "currency": "EUR",
        "signed_at": "2024-02-01", "technologies": ["React"],
        "phases": [{"name": "Desarrollo", "tasks": [{"name": "Catálogo", "role": "frontend", "quantity": 40, "unit": "hours"}]}],
        "team": [{"role": "frontend", "count": 1, "dedication": 1}], "duration_weeks": {"min": 4, "max": 6}, "total_amount": 4000,
        "assumptions": [], "risks": [], "margin_pct": 0.2, "payment_terms": "30 días", "internal_notes": "x",
    }
    return {**base, **changes}


# --------------------------------------------------------------------------- 25: tarifas XLSX


def _xlsx(rows: list[list], valid_from="2025-01-01") -> bytes:
    from datetime import date

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["role", "rate_eur_hour", "min", "max"])
    for row in rows:
        ws.append(row)
    y, m, d = map(int, valid_from.split("-"))
    ws["F1"], ws["G1"] = "valid_from", date(y, m, d)
    buffer = BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def test_rate_card_rows_need_finite_positive_rates() -> None:
    from app.ingestion.parsers import ParseError
    from app.ingestion.parsers.xlsx_rate_card import XlsxRateCardParser

    parser = XlsxRateCardParser()
    bad = [["backend", 0, 40, 90], ["frontend", -5, 40, 90], ["qa", float("nan"), 30, 60], ["pm", float("inf"), 30, 60], ["devops", None, None, None]]
    with pytest.raises(ParseError) as exc:
        parser.parse(Blob("c.xlsx", _xlsx(bad)))
    assert exc.value.code == "no_usable_rates"
    card = parser.parse(Blob("c.xlsx", _xlsx([*bad, ["ux_ui", 55, 40, 80]]))).reference
    assert list(card["rates"]) == ["ux_ui"] and card["invalid_rows"] == 5


def test_current_rate_card_is_picked_only_among_validated_cards(tmp_path) -> None:
    good = Blob("old.xlsx", _xlsx([["backend", 60, 40, 90]], "2024-01-01"))
    broken_newer = Blob("new.xlsx", _xlsx([["backend", 0, 40, 90]], "2026-01-01"))
    result, _ = ingest_blobs("rate_cards", [good, broken_newer], tmp_path)
    assert result.report["reference"] == {"rate_cards": 1, "expired": 0, "current_valid_from": "2024-01-01"}
    assert [r["code"] for r in result.report["rejected_files"]] == ["no_usable_rates"]


# --------------------------------------------------------------------------- limpieza (16-22)

from app.domain import normalize  # noqa: E402
from app.ingestion.cleaning import policy, write_quarantine  # noqa: E402
from app.schemas.ingestion import BudgetRecord  # noqa: E402
from tests.test_cleaning import make, run  # noqa: E402


def _with_unit(unit) -> dict:
    raw = make(0)
    task = raw["phases"][0]["tasks"][0]
    task.pop("unit", None) if unit == "<ausente>" else task.update(unit=unit)
    return raw


@pytest.mark.parametrize("unit", ["hours", "h", "horas", "<ausente>", None, ""])
def test_hour_units_and_a_missing_unit_mean_hours(unit) -> None:
    outcome = run(_with_unit(unit))
    assert len(outcome.valid) == 1 and outcome.valid[0].total_hours == 100


@pytest.mark.parametrize("unit", ["days", "días", "d"])
def test_day_units_are_converted(unit) -> None:
    assert run(_with_unit(unit)).valid[0].total_hours == 40 * 8 + 60


@pytest.mark.parametrize("unit", ["weeks", "semanas", "mins", 5, "hour s"])
def test_an_explicit_unsupported_unit_is_quarantined_as_invalid_unit(unit) -> None:
    outcome = run(_with_unit(unit))
    assert not outcome.valid and [r.codes for r in outcome.quarantined] == [["invalid_unit"]]
    assert policy.POLICY["invalid_unit"] == "quarantine"
    assert outcome.report["failures_by_code"] == {"invalid_unit": 1}


@pytest.mark.parametrize("quantity", [float("nan"), float("inf"), "nan", "inf", "-inf"])
def test_non_finite_quantities_never_become_hours(quantity) -> None:
    outcome = run(make(0, phases=[{"name": "D", "tasks": [{"name": "A", "role": "backend", "quantity": quantity, "unit": "hours"}]}]))
    assert not outcome.valid and len(outcome.discarded) + len(outcome.quarantined) == 1
    with pytest.raises(ValueError):
        normalize.parse_quantity(quantity)


def test_the_strict_schema_refuses_non_finite_numbers() -> None:
    from pydantic import ValidationError

    from app.schemas.ingestion import BudgetTask

    for bad in (float("nan"), float("inf")):
        with pytest.raises(ValidationError):
            BudgetTask(name="a", role="backend", hours=bad)
    assert BudgetRecord.model_config["allow_inf_nan"] is False


@pytest.mark.parametrize("version", ["²", "v²", "9" * 5000, "٣", "1e3", "", "dos", -1, 0, True, 2**70, float("nan"), 2.5, []])
def test_an_invalid_version_is_discarded_as_invalid_version(version) -> None:
    outcome = run(make(0, version=version))
    assert not outcome.valid
    assert [r.codes for r in outcome.discarded] == [["invalid_version"]]


@pytest.mark.parametrize("version", [3, "3", "v3", " 3 ", 3.0])
def test_valid_versions_are_parsed(version) -> None:
    assert run(make(0, version=version)).valid[0].version == 3
    assert normalize.parse_version(version) == 3


def test_unknown_field_names_never_reach_rejections_or_the_quarantine_file(tmp_path) -> None:
    raw = make(0, **{"campo_secreto_laura": 1, "otro_dato_personal": "x"})
    outcome = run(raw)
    rejected = outcome.discarded[0]
    assert rejected.reasons == ["unknown_field:1", "unknown_field:2"] and rejected.codes == ["unknown_field"]
    text = json.dumps(outcome.report) + write_quarantine(outcome, "run-1", tmp_path).read_text(encoding="utf-8")
    assert "laura" not in text and "otro_dato" not in text


def test_per_record_lookups_use_the_budget_authority_version_key() -> None:
    from app.ingestion.normalizer import to_documents

    signed = make(0, authority="signed")
    actual = make(0, authority="actual", estimated_hours=100, client_profile="TBD")
    outcome = run(signed, actual)
    # ``materialized_risks`` desconocido y ``client_profile`` desconocido, a la vez y sin duplicados.
    assert outcome.unknown_fields == {("BUDGET-2024-0001", "actual", 1): ["client_profile", "materialized_risks"]}
    source = real_catalog().find("historical_budgets")
    built = to_documents(
        outcome.valid, source, catalog_version="1", parser_name="p", parser_version="1", unknown_fields=outcome.unknown_fields
    )
    documents = {d.metadata.authority: d for d in built}
    assert documents["actual"].metadata.extra["field_unknown"] == ["client_profile", "materialized_risks"]
    assert "field_unknown" not in documents["signed"].metadata.extra  # Misma id y versión, otra autoridad.


def test_total_hours_is_always_derived_from_the_tasks() -> None:
    """El formato crudo no trae horas totales (solo ``total_amount``): un ``total_hours`` suelto se ignora."""
    outcome = run(make(0, total_hours=5))
    assert outcome.valid[0].total_hours == 100


# --------------------------------------------------------------------------- 14: paginación HTTP


def _http_loader(pages: dict[int, dict]):
    import httpx

    from app.ingestion.loaders import HttpBudgetLoader

    def handler(request):
        return httpx.Response(200, json=pages[int(request.url.params["offset"])])

    return HttpBudgetLoader(base_url="http://backend.test", token="t", transport=httpx.MockTransport(handler))


def _page(items, next_offset):
    return {"documents": items, "total": 9, "limit": 100, "offset": 0, "next_offset": next_offset}


@pytest.mark.parametrize("next_offset", [0, -1, "1", 1.5, True])
def test_http_loader_requires_forward_progress(next_offset) -> None:
    from app.ingestion.loaders import LoaderError

    loader = _http_loader({0: _page([{"budget_id": "B", "version": 1, "document": {"a": 1}}], next_offset)})
    with pytest.raises(LoaderError) as exc:
        list(loader.load(real_catalog().find("completed_projects_backend")))
    assert exc.value.code == "pagination_stalled"


@pytest.mark.parametrize("item", ["texto", {"budget_id": "B"}, {"document": [1]}, None])
def test_http_loader_rejects_a_malformed_item(item) -> None:
    from app.ingestion.loaders import LoaderError

    loader = _http_loader({0: _page([item], None)})
    with pytest.raises(LoaderError) as exc:
        list(loader.load(real_catalog().find("completed_projects_backend")))
    assert exc.value.code == "backend_bad_shape"
