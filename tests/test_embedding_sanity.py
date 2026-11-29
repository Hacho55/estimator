"""Prueba de cordura y CLI de similitud (sesión 7, F3), sin red."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.domain.similarity import normalize
from app.rag.analysis.sanity import check
from app.schemas.embedding import EmbeddingBatch, EmbeddingIdentity
from app.schemas.sanity import PairSet
from scripts import compare


def pair(id_: str, group: str, expect: str, a: str, b: str) -> dict:
    return {"id": id_, "group": group, "expect": expect, "a": a, "b": b}


def test_margins_compare_each_group_with_its_own_near_pair() -> None:
    pairs = PairSet(pairs=[pair("n", "g", "near", "x", "y"), pair("h", "g", "hard", "x", "z"), pair("o", "o", "open", "y", "z")]).pairs
    vectors = {"x": normalize([1, 0, 0]), "y": normalize([1, 0.2, 0]), "z": normalize([0, 1, 0])}
    report = check(pairs, vectors)
    (margin,) = report.margins
    assert margin.value == pytest.approx(report.similarities["n"] - report.similarities["h"]) and margin.value > 0
    assert report.failures == [] and set(report.similarities) == {"n", "h", "o"}
    worse = check(pairs, {**vectors, "z": vectors["x"]})
    assert [m.group for m in worse.failures] == ["g"]
    same = check(pairs, {**vectors, "z": vectors["y"]})
    assert same.margins[0].value == 0 and [m.group for m in same.failures] == ["g"]  # Empatar no es separar.


def test_far_negatives_also_count() -> None:
    pairs = PairSet(pairs=[pair("n", "g", "near", "x", "y"), pair("f", "g", "far", "x", "z")]).pairs
    (margin,) = check(pairs, {"x": [1.0, 0.0], "y": normalize([1, 1]), "z": [1.0, 0.0]}).margins
    assert margin.against == "far" and margin.value == pytest.approx(2**-0.5 - 1)


@pytest.mark.parametrize(
    "pairs",
    [
        [pair("a", "g", "hard", "x", "y")],  # Sin cercana con la que comparar.
        [pair("a", "g", "near", "x", "y"), pair("b", "g", "near", "x", "z"), pair("c", "g", "far", "x", "w")],
        [pair("a", "g", "near", "x", "y"), pair("a", "h", "open", "x", "y")],
        [],
    ],
)
def test_an_incoherent_pair_set_is_rejected(pairs) -> None:
    with pytest.raises(ValidationError):
        PairSet(pairs=pairs)


def test_the_versioned_pairs_cover_both_languages_and_the_domain_with_hard_negatives() -> None:
    pairs = compare.load_pairs().pairs
    hard = {p.group.split("-")[0] for p in pairs if p.expect == "hard"}
    assert hard == {"en", "es"} and sum(p.group.startswith("es-dom") and p.expect == "hard" for p in pairs) >= 3
    assert any(p.group.startswith("x-") for p in pairs) and any(p.group == "num" for p in pairs)


@pytest.fixture
def fake(monkeypatch):
    async def embed(texts, model, dimensions):
        size = dimensions or 4
        vectors = [normalize([1.0 + len(t) % 7, float(i), *([0.5] * (size - 2))]) for i, t in enumerate(texts)]
        identity = EmbeddingIdentity(model=model or "m", dimensions=size)
        return EmbeddingBatch(identity=identity, vectors=vectors, input_tokens=1, cost_usd=None, calls=1, latency_ms=1)

    monkeypatch.setattr(compare, "_embed", embed)


def test_the_cli_compares_two_texts(fake, capsys) -> None:
    assert compare.main(["--text-a", "hola", "--text-b", "adiós", "--dimensions", "8"]) == 0
    out = capsys.readouterr().out
    assert "Similitud coseno: " in out and "(8)" in out


def test_the_report_keeps_the_handwritten_comment(fake, tmp_path, monkeypatch, capsys) -> None:
    report = tmp_path / "r.md"
    report.write_text(f"viejo\n{compare.COMMENT_MARK}\n\nA mano.\n", encoding="utf-8")
    monkeypatch.setattr(compare, "REPORT", report)
    monkeypatch.setattr(compare, "ROOT", tmp_path)
    monkeypatch.setattr(compare, "check", lambda pairs, vectors: check(pairs, {t: [1.0, 0.0] for t in vectors}))
    assert compare.main(["--pairs", "--models", "small,small-256", "--write"]) == 2  # Sin margen: no es un éxito.
    assert "es-dom1" in capsys.readouterr().err
    text = report.read_text(encoding="utf-8")
    assert "viejo" not in text and text.endswith("A mano.\n") and "| small | small-256 |" in text and text.count(compare.COMMENT_MARK) == 1
    report.write_text("## Conclusiones\n\nMías.\n", encoding="utf-8")
    assert compare.main(["--pairs", "--write"]) == 1 and "Mías." in report.read_text(encoding="utf-8")


def test_without_models_the_configured_one_is_checked(fake, monkeypatch, capsys) -> None:
    good = {"near": [1.0, 0.0], "other": [0.0, 1.0]}
    pairs = compare.load_pairs().pairs
    close = {p.a for p in pairs} | {p.b for p in pairs if p.expect == "near"}
    monkeypatch.setattr(compare, "check", lambda _, vectors: check(pairs, {t: good["near" if t in close else "other"] for t in vectors}))
    assert compare.main(["--pairs"]) == 0
    assert "| configurado | `m` | 4 |" in capsys.readouterr().out


@pytest.mark.parametrize("argv", [
    [], ["--text-a", "x"],
    ["--pairs", "--text-a", "x", "--text-b", "y"], ["--pairs", "--models", "otro"],
    ["--pairs", "--dimensions", "8"], ["--pairs", "--text-a", "x"],
    ["--text-a", "x", "--text-b", "y", "--write"],
])
def test_the_cli_rejects_incomplete_or_unknown_arguments(argv) -> None:
    with pytest.raises(SystemExit):
        compare.main(argv)
