"""Evaluación de la recuperación (sesión 7, F4), sin red y sin el material local."""

from __future__ import annotations

import asyncio
import zipfile
from dataclasses import replace

import pytest
from pydantic import ValidationError

from app.rag.analysis.bm25 import Bm25, tokenize
from app.rag.analysis.retrieval import Comparison, Incomparable, Question, compare, corpus_digest, evaluate, questions_digest, to_baseline
from app.rag.chunking import registry
from app.rag.chunking.source import build_sources
from app.schemas.ingestion import Document
from evals import retrieval_corpora as corpora
from scripts import eval_retrieval, preflight_s07
from tests.test_chunking import budget


def sources(n: int = 4):
    words = ["citas médicas", "flotas de reparto", "facturación electrónica", "reservas de hotel", "inventario de almacén"]
    docs = [budget(f"s:{i}:signed", source_id=f"ref-{i:012d}", content=f"App {i}.\nSector: salud. Tipo de proyecto: movil.\nTrata de {words[i]}.")
            for i in range(n)]
    return build_sources(docs)


def run(questions, retriever=None, budgets=(40, 4000), **kwargs):
    src = sources()
    chunks = registry.build("whole").chunk(src).chunks
    search = retriever(chunks) if retriever else eval_retrieval.bm25_retriever(chunks)
    return evaluate(search, questions, name="t", corpus_name="t", retriever_name="bm25", strategy="whole", chunks=len(chunks),
                    corpus=corpus_digest(src), budgets=budgets, **kwargs)


# ----------------------------------------------------------------------------- BM25


def test_bm25_prefers_rare_words_and_ignores_what_shares_none() -> None:
    index = Bm25(["el módulo de pagos con Redsys", "el módulo de informes", "otra cosa distinta"])
    assert [i for i, _ in index.rank("módulo de pagos Redsys", 5)] == [0, 1]
    assert index.rank("nada en común aquí", 5) == [] and Bm25([]).rank("x", 5) == []
    assert tokenize("Usa Node.js y C++ en la API.") == ["usa", "node.js", "c++", "api"]


def test_bm25_ties_are_stable() -> None:
    assert [i for i, _ in Bm25(["pagos", "pagos", "pagos"]).rank("pagos", 2)] == [0, 1]


# ----------------------------------------------------------------------------- métricas


def test_hits_mrr_and_the_value_of_a_question() -> None:
    result = run([
        Question("a", "citas médicas", frozenset({"ref-000000000000"})),
        Question("b", "reservas de hotel", frozenset({"s:3:signed"})),  # Por documento también vale.
        Question("c", "flotas de reparto", frozenset({"ref-000000000002"})),  # Se recupera otro.
    ])
    assert [q.first_hit for q in result.questions][:2] == [1, 1] and result.questions[2].first_hit != 1
    ranked = lambda chunks: (lambda q, n: sorted(chunks, key=lambda c: c.metadata.source_id))  # noqa: E731
    order = [Question(str(i), "x", frozenset({r})) for i, r in enumerate(("ref-000000000000", "ref-000000000001", "nadie"))]
    assert run(order, ranked).mrr == pytest.approx((1 + 1 / 2) / 3)
    assert result.point == pytest.approx(100 / 3) and result.hit_rate(4000) >= 2 / 3 and result.precision is None


def test_a_context_budget_limits_what_counts_and_never_skips_ahead() -> None:
    target = Question("a", "x", frozenset({"ref-000000000001"}))
    in_order = lambda chunks: (lambda _q, _n: sorted(chunks, key=lambda c: c.metadata.source_id))  # noqa: E731
    exact = sum(c.token_count for c in registry.build("whole").chunk(sources()).chunks[:2])
    result = run([target], in_order, budgets=(exact - 1, exact))
    assert result.questions[0].hit_at == {exact - 1: False, exact: True}  # Justo el presupuesto cabe.
    first, *rest = sorted(registry.build("whole").chunk(sources()).chunks, key=lambda c: c.metadata.source_id)
    huge, small = rest[0].model_copy(update={"token_count": 5000}), rest[1].model_copy(update={"token_count": 1})
    last = Question("b", "x", frozenset({small.metadata.source_id}))
    skipped = run([last], lambda _chunks: (lambda _q, _n: [first, huge, small]), budgets=(first.token_count + 1,))
    assert skipped.questions[0].first_hit == 3 and not any(skipped.questions[0].hit_at.values())  # No salta al que sí cabría.


def test_the_budget_counts_what_is_returned_and_only_the_own_text_answers() -> None:
    (chunk, *_) = registry.build("whole").chunk(sources()).chunks
    long = chunk.model_copy(update={"return_text": "palabra " * 500})
    asked = Question("a", "x", frozenset({chunk.metadata.source_id}))
    assert not run([asked], lambda _c: (lambda _q, _n: [long]), budgets=(chunk.token_count + 1,)).questions[0].hit_at[chunk.token_count + 1]
    meta = chunk.metadata.model_copy(update={"document_ids": [*chunk.metadata.document_ids, "vecino"]})
    assert run([Question("b", "x", frozenset({"vecino"}))], lambda _c: (lambda _q, _n: [chunk.model_copy(update={"metadata": meta})])).mrr == 0


def test_the_own_source_never_counts_and_precision_is_by_label() -> None:
    everything = frozenset(f"ref-{i:012d}" for i in range(4))
    own = frozenset({"ref-000000000000"})
    in_order = lambda chunks: (lambda _q, _n: sorted(chunks, key=lambda c: c.metadata.source_id))  # noqa: E731
    result = run([Question("a", "x", everything - own, own, by_label=True)], in_order, k=5, depth=3)
    assert result.precision == pytest.approx(3 / 5) and result.questions[0].first_hit == 1


def test_without_questions_nothing_divides_by_zero() -> None:
    result = run([])
    assert (result.hit_rate(40), result.mrr, result.point, result.precision) == (0.0, 0.0, 0.0, None)


# ----------------------------------------------------------------------------- línea base

QUESTIONS = [Question(str(i), text, frozenset({f"ref-{i:012d}"})) for i, text in enumerate(["citas médicas", "flotas reparto", "facturación"])]


def test_breaking_the_search_on_purpose_triggers_the_warning() -> None:
    base = to_baseline(run(QUESTIONS), 4000)
    assert base.hit_rate == 1.0 and not compare(run(QUESTIONS), base).regressed
    broken = compare(run(QUESTIONS, lambda chunks: (lambda q, n: chunks[-1:])), base)
    assert broken.regressed and broken.lost == ["0", "1", "2"] and broken.points == -100


def test_a_zero_total_can_hide_a_gain_and_a_loss() -> None:
    first = run(QUESTIONS, lambda chunks: (lambda q, n: [chunks[0]]))
    second = run(QUESTIONS, lambda chunks: (lambda q, n: [chunks[1]]))
    result = compare(second, to_baseline(first, 4000))
    assert (result.points, result.lost, result.gained, result.regressed) == (0.0, ["0"], ["1"], False)
    assert Comparison(-100 * 10 / 499, [], [], 2.0).regressed  # 2,004 puntos: redondear no lo esconde.


def test_runs_that_measure_different_things_are_not_compared() -> None:
    base = to_baseline(run(QUESTIONS), 4000)
    for other in (run(QUESTIONS[:2]), run(QUESTIONS, budgets=(50, 4000)), run(QUESTIONS, k=3), run(QUESTIONS, depth=7)):
        with pytest.raises(Incomparable):
            compare(other, base)
    assert corpus_digest(sources(3)) != corpus_digest(sources(4)) and questions_digest(QUESTIONS) != questions_digest(QUESTIONS[::-1])


def test_the_stored_baselines_carry_no_text() -> None:
    for baseline in eval_retrieval.load_baselines().values():
        assert all(" " not in hit for hit in baseline.hits) and baseline.budget in baseline.fingerprint.budgets


# ----------------------------------------------------------------------------- clases

VTT = "WEBVTT\n\n00:00.000 --> 00:04.000\nHola a todos.\n\n01:30.000 --> 01:40.000 align:start\nEl chunking es la palanca\nde mayor retorno.\n\n" \
      "01:10:00.000 --> 01:10:09.000\nBM25 no cruza idiomas.\n"
NOTES = "# Notas\n- El chunking es la palanca de mayor retorno del sistema completo. `[0:01:35]`\n- Corta. `[0:00:01]`\n" \
        "- BM25 léxico no cruza idiomas en consultas entre lenguas distintas `[1:10:05]`\n" \
        "- ![imagen](x.jpg) `[0:00:01]`\n- Sin minuto pero con muchas palabras útiles aquí\n"


@pytest.fixture
def classes(tmp_path):
    (tmp_path / "videos" / "s1").mkdir(parents=True)
    (tmp_path / "notes").mkdir()
    (tmp_path / "videos" / "s1" / "audio.vtt").write_text(VTT, encoding="utf-8")
    (tmp_path / "notes" / "s1.md").write_text(NOTES, encoding="utf-8")
    return corpora.load_classes(tmp_path / "videos", tmp_path / "notes")


def test_notes_with_a_minute_become_questions_about_that_moment(classes) -> None:
    assert [(q.id, sorted(q.relevant)) for q in classes.questions] == [
        ("c1-000", ["class-1:00001"]), ("c1-001", ["class-1:00002"]),
    ]
    assert "0:01:35" not in classes.questions[0].text
    (source,) = classes.sources
    assert [b.text for b in source.blocks] == ["Hola a todos.", "El chunking es la palanca de mayor retorno.", "BM25 no cruza idiomas."]


def test_a_class_is_evaluated_locally_by_the_minute(classes) -> None:
    result, spent = eval_retrieval.run_eval(classes, "structural", "bm25", {})
    assert spent is None and result.hit_rate(640) == 1.0 and result.chunks == 3


def test_class_transcripts_never_reach_the_embedding_provider(classes, monkeypatch) -> None:
    """D-7.14: son grabaciones de terceros. Ni chunks ni preguntas."""
    from app.services import llm_client

    async def forbidden(*_args, **_kwargs):
        raise AssertionError("se ha llamado al proveedor")

    monkeypatch.setattr(llm_client, "embed_many", forbidden)
    with pytest.raises(eval_retrieval.LocalOnly):
        eval_retrieval.run_eval(classes, "structural", "vector", {})
    with pytest.raises(eval_retrieval.LocalOnly):
        asyncio.run(eval_retrieval.vector_retriever(classes, [], None))


# ----------------------------------------------------------------------------- licitaciones


def entry(uid: str, title: str, *codes: str, lots: tuple[str, ...] = (), updated: str = "2026-10-01") -> str:
    cpv = "".join(f"<c><ItemClassificationCode>{c}</ItemClassificationCode></c>" for c in codes)
    lot = "".join(f"<ProcurementProjectLot><ProcurementProject><Name>{n}</Name></ProcurementProject></ProcurementProjectLot>" for n in lots)
    return f"<entry><id>{uid}</id><updated>{updated}</updated><ProcurementProject><Name>{title}</Name>{cpv}</ProcurementProject>{lot}</entry>"


@pytest.fixture
def archive(tmp_path):
    entries = [
        entry("t1", "Portal web municipal", "72413000", lots=("Lote de mantenimiento evolutivo", "Corto")),
        entry("t2", "Portal de turismo", "72413000", "72000000"),
        entry("t3", "Portal web municipal", "72413000"),  # Mismo título: no cuenta para t1.
        entry("t4", "Licencias de software", "48000000"),
        entry("t5", "Obras de asfaltado", "45233220"),
        entry("t1", "Portal web municipal", "72413000", lots=("Lote de mantenimiento correctivo",), updated="2026-10-09"),
        entry("t1", "Versión vieja que llega tarde", "72413000", updated="2026-09-01"),
        entry("t6", "Portal que era TIC", "72413000"), entry("t6", "Corregida a obras", "45233220", updated="2026-10-05"),
    ]
    with zipfile.ZipFile(tmp_path / "placsp.zip", "w") as bundle:
        bundle.writestr("a.atom", f"<feed>{''.join(entries)}</feed>")
    return tmp_path


def test_tenders_are_the_last_version_of_it_ones(archive) -> None:
    tenders = list(corpora.iter_tenders(archive / "placsp.zip"))
    assert [t.uid for t in tenders] == ["t1", "t2", "t3", "t4"]
    assert tenders[0].lots == ("Lote de mantenimiento correctivo",) and tenders[1].specific == {"72413000"} and not tenders[3].specific


def test_tender_questions_share_a_specific_code_and_skip_duplicates(archive) -> None:
    tenders = list(corpora.iter_tenders(archive / "placsp.zip"))
    questions = {q.id: q for q in corpora.tender_questions(tenders, minimum=2)}
    assert questions["t1"].relevant == {"t2"} and questions["t1"].exclude == {"t1", "t3"} and questions["t1"].by_label
    assert questions["t2"].relevant == {"t1", "t3"} and "t4" not in questions
    assert corpora.tender_questions(tenders, minimum=2) == corpora.tender_questions(tenders, minimum=2)


def test_a_doctype_in_the_feed_is_rejected(tmp_path) -> None:
    with zipfile.ZipFile(tmp_path / "x.zip", "w") as bundle:
        bundle.writestr("a.atom", '<!DOCTYPE feed [<!ENTITY a "b">]><feed></feed>')
    with pytest.raises(Exception, match="(?i)doctype"):
        list(corpora.iter_tenders(tmp_path / "x.zip"))


def test_missing_local_material_is_a_clear_error(tmp_path, monkeypatch, capsys) -> None:
    for load in (lambda: corpora.load_classes(tmp_path, tmp_path), lambda: corpora.load_tenders(tmp_path)):
        with pytest.raises(corpora.CorpusMissing):
            load()
    monkeypatch.setitem(eval_retrieval.LOADERS, "classes", lambda: corpora.load_classes(tmp_path, tmp_path))
    assert eval_retrieval.main(["--corpus", "classes", "--strategy", "whole"]) == 1 and "transcripciones" in capsys.readouterr().err
    empty = corpora.EvalCorpus("classes", sources(), [], local_only=True)
    monkeypatch.setattr(eval_retrieval, "BASELINES", tmp_path / "b.json")
    monkeypatch.setitem(eval_retrieval.LOADERS, "classes", lambda: empty)
    assert eval_retrieval.main(["--corpus", "classes", "--strategy", "whole", "--save-baseline"]) == 1
    assert not (tmp_path / "b.json").exists()


@pytest.mark.parametrize("bad", [["--margin", "nan"], ["--margin", "-1"], ["--dimensions", "256"], ["--retriever", "vector", "--dimensions", "0"]])
def test_the_cli_rejects_values_that_would_disable_the_check(bad) -> None:
    with pytest.raises(SystemExit):
        eval_retrieval.main(["--corpus", "classes", "--strategy", "whole", *bad])


def test_overlapping_cues_are_found_even_if_their_ends_are_not_sorted() -> None:
    cues = [(0.0, 900.0, "habla largo"), (10.0, 12.0, "sí"), (500.0, 505.0, "palanca")]
    assert corpora.relevant_cues(cues, [400.0], "c") == {"c:00000"}


def test_the_latest_version_is_an_instant_and_not_a_text() -> None:
    assert corpora._instant("2026-01-01T00:30:00+02:00") < corpora._instant("2025-12-31T23:00:00Z")
    assert corpora._instant("ayer") < corpora._instant("1990-01-01T00:00:00")


def test_the_corpus_digest_depends_on_the_documents_of_each_block() -> None:
    (source, *_) = sources()
    moved = replace(source, blocks=tuple(replace(b, document_id="otro") for b in source.blocks))
    assert corpus_digest([source]) != corpus_digest([moved])


def test_the_preflight_never_prints_the_value_that_failed() -> None:
    with pytest.raises(ValidationError) as error:
        Document.model_validate({"id": 1, "content": {"nombre": "Ana Ruiz"}, "metadata": "Ana Ruiz"})
    assert "Ana" not in preflight_s07.explain(error.value) and "metadata" in preflight_s07.explain(error.value)


def test_the_cli_saves_compares_and_fails_on_a_regression(classes, tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.setitem(eval_retrieval.LOADERS, "classes", lambda: classes)
    monkeypatch.setattr(eval_retrieval, "BASELINES", tmp_path / "b.json")
    monkeypatch.setattr(eval_retrieval, "ROOT", tmp_path)
    argv = ["--corpus", "classes", "--strategy", "structural"]
    assert eval_retrieval.main([*argv, "--save-baseline"]) == 0 and eval_retrieval.main(argv) == 0
    assert "palanca" not in (tmp_path / "b.json").read_text(encoding="utf-8")
    monkeypatch.setattr(eval_retrieval, "bm25_retriever", lambda chunks: (lambda q, n: []))
    assert eval_retrieval.main(argv) == 2 and "RETROCESO" in capsys.readouterr().err
