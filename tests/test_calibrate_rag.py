"""Piezas puras de ``scripts/calibrate_rag.py``: sin modelo ni base de datos."""

from __future__ import annotations

import json

from app.config import Settings
from scripts import calibrate_rag as cal


def _hit(distance: float, relevant: bool = False) -> dict:
    return {"distance": distance, "relevant": relevant}


def test_the_sweep_separates_what_should_be_answered_from_what_should_be_refused():
    rows = [
        {"id": "a", "relevant": 1, "all": [_hit(0.25, True), _hit(0.45)]},
        {"id": "b", "relevant": 1, "all": [_hit(0.40), _hit(0.50, True)]},
        {"id": "x", "relevant": 0, "all": [_hit(0.42)]},
    ]
    by_threshold = {line["threshold"]: line for line in cal.sweep(rows, "all", 5)}
    assert by_threshold[0.3] == {
        "threshold": 0.3, "covered_with_a_relevant": 0.5, "covered_refused": 0.5, "sources_per_covered": 0.5, "uncovered_refused": 1.0
    }
    assert by_threshold[0.5]["covered_with_a_relevant"] == 1.0 and by_threshold[0.5]["uncovered_refused"] == 0.0
    assert {line["threshold"]: line for line in cal.sweep(rows, "all", 1)}[0.6]["covered_with_a_relevant"] == 0.5  # Solo cuenta el top-k.


def test_the_sample_is_spread_and_always_the_same():
    cases = [{"n": i} for i in range(10)]
    assert [c["n"] for c in cal.pick(cases, 5)] == [0, 2, 4, 6, 8] and cal.pick(cases, 20) == cases


def test_budgets_are_linked_by_title_type_and_date():
    stored = [(7, {"title": "App móvil de gestión de citas", "project_type": "movil", "valid_from": "2021-08-22"})]
    assert cal.link_budgets(stored) == {"BUDGET-2021-0002": 7}


def test_the_threshold_sits_between_the_useful_sources_and_the_foreign_projects():
    """``RAG_MAX_DISTANCE`` es el de la evidencia guardada: cambiarlo obliga a medir otra vez."""
    folder = cal.ROOT / "experiments" / "s09-rag"
    useful = [s["distance"] for r in json.loads((folder / "transcripts.json").read_text()).values() for s in r["retrieved"]]
    calibration = json.loads((folder / "calibration.json").read_text())
    foreign = [item["nearest"] for item in calibration["out_of_domain"]]
    threshold = Settings.model_fields["RAG_MAX_DISTANCE"].default
    assert threshold == 0.48 and max(useful) < threshold < min(foreign)
    assert all(any(h["relevant"] and h["distance"] <= threshold for h in r["by_sector"][:5]) for r in calibration["rows"] if r["relevant"])
