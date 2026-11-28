"""Árbol de decisión CAG / HYBRID / RAG con los números medidos (docs/CAG_LIMITS.md)."""

from __future__ import annotations

from dataclasses import replace

from app.ingestion.architecture import (
    ESTIMADOR_MEDIDO,
    assess_cag_viability,
    recommend_architecture,
)


def test_measured_preset_is_not_viable() -> None:
    corpus, model = ESTIMADOR_MEDIDO
    viability = assess_cag_viability(corpus, model)
    assert viability.viable is False
    assert viability.failing_constraints() == ["coste", "latencia", "selección"]


def test_measured_preset_recommends_hybrid() -> None:
    assert recommend_architecture(*ESTIMADOR_MEDIDO) == "HYBRID"


def test_without_static_core_the_answer_is_rag() -> None:
    corpus, model = ESTIMADOR_MEDIDO
    assert recommend_architecture(replace(corpus, has_static_core=False), model) == "RAG"


def test_small_stable_corpus_is_cag() -> None:
    corpus, model = ESTIMADOR_MEDIDO
    small = replace(
        corpus,
        tokens=5_000,
        refresh_days=180,
        usage_ratio=0.1,
        traceability_required=False,
        per_user_access=False,
        selection_ok=True,
    )
    cheap = replace(model, cost_per_turn_usd=0.01, latency_s=5.0)
    assert recommend_architecture(small, cheap) == "CAG"


def test_stable_low_usage_corpus_still_needs_a_viable_cag() -> None:
    """El atajo «corpus estable y poco usado» ya no salta la viabilidad: coste, latencia y selección mandan."""
    corpus, model = ESTIMADOR_MEDIDO
    stable = replace(corpus, refresh_days=180, usage_ratio=0.1, traceability_required=False, per_user_access=False)
    assert recommend_architecture(replace(stable, tokens=5_000, selection_ok=True), model) == "HYBRID"  # Coste y latencia fallan.
    assert recommend_architecture(replace(stable, tokens=5_000, selection_ok=True, has_static_core=False), model) == "RAG"
    ok_model = replace(model, cost_per_turn_usd=0.01, latency_s=5.0)
    assert recommend_architecture(replace(stable, selection_ok=False), ok_model) == "HYBRID"
    assert recommend_architecture(replace(stable, tokens=500_000, selection_ok=True), ok_model) == "HYBRID"  # No cabe en la ventana.
    assert recommend_architecture(replace(stable, tokens=5_000, selection_ok=True), ok_model) == "CAG"
