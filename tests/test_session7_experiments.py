"""Piezas estadísticas de los experimentos de la sesión 7, sin red."""

from __future__ import annotations

import numpy as np
import pytest

from app.rag.chunking.source import NotExportable
from app.schemas.retrieval_eval import EvalFingerprint, QuestionResult, RetrievalRun
from evals.retrieval_corpora import CorpusMissing, Tender
from scripts import preflight_s07
from scripts import session7_experiments as experiments
from tests.test_chunking import budget, turn


def run(values: list[float]) -> RetrievalRun:
    questions = [QuestionResult(id=str(i), first_hit=None, hit_at={1: False}, precision=v) for i, v in enumerate(values)]
    fingerprint = EvalFingerprint(corpus="c", questions="q", budgets=[1], k=5, depth=1)
    return RetrievalRun(name="r", corpus_name="r", retriever="x", strategy="s", fingerprint=fingerprint, chunks=1, questions=questions)


def test_the_bootstrap_is_paired_and_gives_an_interval() -> None:
    better, base = run([1.0, 0.8, 0.6, 0.2] * 10), run([0.8, 0.8, 0.2, 0.4] * 10)
    result = experiments.bootstrap(better, base)
    low, high = result["ci95"]
    assert result["diff"] == pytest.approx(0.1) and low < result["diff"] < high
    assert experiments.bootstrap(base, better)["diff"] == pytest.approx(-0.1)
    assert experiments.bootstrap(base, base) == {"diff": 0.0, "ci95": [0.0, 0.0]}


def test_auc_gives_half_credit_to_ties_and_the_cut_separates() -> None:
    assert experiments.auc(np.array([0.5, 0.5]), np.array([0.5])) == 0.5
    assert experiments.auc(np.array([0.9]), np.array([0.1])) == 1.0
    assert 0.3 < experiments.best_cut(np.array([0.8, 0.9]), np.array([0.2, 0.3])) <= 0.8


def test_pairs_are_random_distinct_bounded_and_reproducible() -> None:
    tenders = [Tender(f"t{i}", f"Título {i}", (), frozenset({"72413000" if i % 2 else "48100000"})) for i in range(30)]
    near, far = experiments.sample_pairs(tenders, 50)
    assert len(near) == len(far) == 50 == len(set(near)) and (near, far) == experiments.sample_pairs(tenders, 50)
    assert near != sorted(near) and max(a for a, _ in far) > 15  # No son los primeros del archivo.
    few, _ = experiments.sample_pairs(tenders, 10_000, attempts=5_000)  # No hay tantos: termina igual.
    assert len(few) <= 210
    with pytest.raises(CorpusMissing):
        experiments.sample_pairs(tenders[:1], 5)


def test_unpseudonymized_meetings_stop_the_history_before_any_call(monkeypatch) -> None:
    heard = turn(1, "Hola.")
    heard.metadata.pseudonymized = False
    monkeypatch.setattr(experiments, "load_documents", lambda name, folder: [budget()] if name == "historical_budgets" else [heard])
    with pytest.raises(NotExportable):
        experiments.history(experiments.RenderOptions())


def test_an_unknown_experiment_is_a_usage_error(monkeypatch, tmp_path) -> None:
    monkeypatch.setattr(experiments, "OUTPUT", tmp_path / "o.json")
    with pytest.raises(SystemExit):
        experiments.main(["--only", "e8"])
    assert not (tmp_path / "o.json").exists()


def test_preflight_fails_without_baselines_or_corpus(monkeypatch, tmp_path, capsys) -> None:
    monkeypatch.setattr(preflight_s07, "load_baselines", dict)
    monkeypatch.setattr(preflight_s07, "load_documents", lambda name, folder: (_ for _ in ()).throw(FileNotFoundError(name)))
    assert preflight_s07.main() == 1
    err = capsys.readouterr().err
    assert "Líneas base" in err and "Corpus ingerido" in err
