"""Catálogo de fuentes, inspector y informe de auditoría (sesión 6)."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from app.ingestion.audit_report import REPORT_PATH, render_audit_report
from app.ingestion.catalog import load_catalog
from app.ingestion.inspect import inspect_source
from app.schemas.ingestion import DataCatalog

ROOT = Path(__file__).resolve().parents[1]
CATALOG = ROOT / "data" / "catalog" / "catalog.yaml"


def _raw() -> dict:
    return yaml.safe_load(CATALOG.read_text(encoding="utf-8"))


def test_real_catalog_validates() -> None:
    catalog = load_catalog(CATALOG)
    assert len(catalog.sources) == 11


def test_review_without_reason_fails() -> None:
    raw = _raw()
    next(s for s in raw["sources"] if s["name"] == "public_tenders")["decision_reason"] = ""
    with pytest.raises(ValidationError):
        DataCatalog.model_validate(raw)


def test_exclude_without_reason_fails() -> None:
    raw = _raw()
    next(s for s in raw["sources"] if s["name"] == "demo_transcripts")["decision_reason"] = " "
    with pytest.raises(ValidationError):
        DataCatalog.model_validate(raw)


def test_eval_source_cannot_be_included() -> None:
    raw = _raw()
    next(s for s in raw["sources"] if s["name"] == "golden_dataset")["decision"] = "include"
    with pytest.raises(ValidationError):
        DataCatalog.model_validate(raw)


def test_duplicate_names_fail() -> None:
    raw = _raw()
    raw["sources"].append(dict(raw["sources"][0]))
    with pytest.raises(ValidationError):
        DataCatalog.model_validate(raw)


def test_non_snake_case_name_fails() -> None:
    raw = _raw()
    raw["sources"][0]["name"] = "HistoricalBudgets"
    with pytest.raises(ValidationError):
        DataCatalog.model_validate(raw)


def test_included_rag_sources_are_the_expected_ones() -> None:
    names = {s.name for s in load_catalog(CATALOG).included_sources(layer="rag")}
    assert names == {"historical_budgets", "meeting_transcripts", "proposals_docx"}


def test_eval_sources_are_never_included() -> None:
    catalog = load_catalog(CATALOG)
    evals = [s for s in catalog.sources if s.layer == "eval"]
    assert evals
    assert not {s.name for s in evals} & {s.name for s in catalog.included_sources()}


def test_audit_report_matches_committed_file() -> None:
    assert REPORT_PATH.read_text(encoding="utf-8") == render_audit_report(load_catalog(CATALOG))


def test_inspector_handles_missing_directory(tmp_path: Path) -> None:
    source = load_catalog(CATALOG).find("historical_budgets")
    assert source is not None
    facts = inspect_source(source, data_root=tmp_path)
    assert facts["estado"] == "no existe todavía"


def test_inspector_counts_files_and_records(tmp_path: Path) -> None:
    catalog = load_catalog(CATALOG)
    (tmp_path / "historical_budgets").mkdir()
    (tmp_path / "historical_budgets" / "a.json").write_text("{}", encoding="utf-8")
    facts = inspect_source(catalog.find("historical_budgets"), data_root=tmp_path)  # type: ignore[arg-type]
    assert facts["file_count"] == 1 and facts["formats_detected"] == ["json"]
    examples = inspect_source(catalog.find("historical_estimates_cag"), data_root=tmp_path)  # type: ignore[arg-type]
    assert examples["file_count"] == 1 and examples["formats_detected"] == ["md"]
    assert inspect_source(catalog.find("session_attachments"), data_root=tmp_path)["estado"] == "no inspeccionable"  # type: ignore[arg-type]
