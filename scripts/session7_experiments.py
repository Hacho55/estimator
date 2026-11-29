"""Experimentos E1–E7 de la sesión 7 (docs/plan-session-7.md, §6). Escribe ``experiments/results/session7.json``: solo agregados.

    uv run python scripts/session7_experiments.py               # todos; llama al modelo de embeddings (céntimos)
    uv run python scripts/session7_experiments.py --only e2,e7  # sin red

Las clases solo se usan con BM25 y estrategias gratuitas: nada suyo sale del equipo (D-7.14).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
import random
import sys
from collections.abc import Sequence
from datetime import date
from pathlib import Path

import numpy as np
import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.domain.similarity import normalize  # noqa: E402
from app.ingestion.pii.hashing import budget_ref, opaque_id  # noqa: E402
from app.rag.analysis.retrieval import Question, Retriever, corpus_digest, evaluate  # noqa: E402
from app.rag.chunking.registry import build  # noqa: E402
from app.rag.chunking.source import NotExportable, RenderOptions, SourceDocument, build_sources  # noqa: E402
from app.schemas.chunking import Chunk  # noqa: E402
from app.schemas.embedding import EmbeddingIdentity  # noqa: E402
from app.schemas.retrieval_eval import RetrievalRun  # noqa: E402
from evals.retrieval_corpora import TENDERS as TENDER_FOLDER  # noqa: E402
from evals.retrieval_corpora import CorpusMissing, EvalCorpus, Tender, iter_tenders, load_classes, load_tenders  # noqa: E402
from scripts.compare_chunkers import load_documents  # noqa: E402
from scripts.eval_retrieval import BUDGETS, bm25_retriever, corpus_revision, vector_retriever  # noqa: E402

OUTPUT = ROOT / "experiments" / "results" / "session7.json"
SMALL = "openrouter/openai/text-embedding-3-small"
MODELS = {
    "small-1536": (EmbeddingIdentity(model=SMALL, dimensions=1536), None),
    "small-256": (EmbeddingIdentity(model=SMALL, dimensions=256), 256),
    "large-3072": (EmbeddingIdentity(model="openrouter/openai/text-embedding-3-large", dimensions=3072), None),
    "large-1536": (EmbeddingIdentity(model="openrouter/openai/text-embedding-3-large", dimensions=1536), 1536),
    "bge-m3": (EmbeddingIdentity(model="openrouter/baai/bge-m3", dimensions=1024), None),
}


def row(run: RetrievalRun) -> dict:
    cells = {"strategy": run.strategy, "retriever": run.retriever, "chunks": run.chunks, "questions": run.answered, "mrr": round(run.mrr, 4)}
    cells |= {f"hit@{b}": round(run.hit_rate(b), 4) for b in run.fingerprint.budgets}
    if run.precision is not None:
        cells["precision@5"] = round(run.precision, 4)
    return cells


def score(search: Retriever, corpus: EvalCorpus, chunks: list[Chunk], strategy: str, retriever: str) -> RetrievalRun:
    return evaluate(search, corpus.questions, name=corpus.name, corpus_name=corpus.name, retriever_name=retriever, strategy=strategy,
                    chunks=len(chunks), corpus=corpus_digest(corpus.sources), budgets=BUDGETS)


async def vector(
    corpus: EvalCorpus, chunks: list[Chunk], strategy: str, model: str = "small-1536", *, revision: int | None = None,
) -> tuple[RetrievalRun, int]:
    identity, dimensions = MODELS[model]
    search, spent = await vector_retriever(corpus, chunks, dimensions, identity=identity, revision=revision)
    return score(search, corpus, chunks, strategy, model), spent.input_tokens


# ----------------------------------------------------------------------------- D · licitaciones


async def e1_e6(corpus: EvalCorpus, models: Sequence[str] = tuple(MODELS)) -> dict:
    """E1: ¿aporta la vectorial sobre BM25? E6: ¿qué modelo y dimensión? Solo E1 no paga los demás modelos."""
    if not corpus.questions:
        raise CorpusMissing(f"el corpus «{corpus.name}» no tiene preguntas evaluables")
    result = build("whole").chunk(corpus.sources)
    bm25 = score(bm25_retriever(result.chunks), corpus, result.chunks, result.strategy, "bm25")
    rows, tokens, runs = [row(bm25)], 0, {}
    for name in models:
        run, used = await vector(corpus, result.chunks, result.strategy, name)
        rows.append(row(run))
        runs[name] = run
        tokens += used
    small = {q.id: q for q in runs["small-1536"].questions}
    lexical = {q.id: q for q in bm25.questions}
    better = sum((small[i].precision or 0) > (lexical[i].precision or 0) for i in small)
    worse = sum((small[i].precision or 0) < (lexical[i].precision or 0) for i in small)
    either = sum(max(small[i].precision or 0, lexical[i].precision or 0) for i in small) / len(small)
    # Diferencia de precisión entre modelos con un intervalo: sin él, dos décimas parecen una mejora.
    return {
        "rows": rows, "tokens": tokens, "vector_better": better, "bm25_better": worse, "equal": len(small) - better - worse,
        "oracle_precision@5": round(either, 4),
        "bootstrap_vs_small": {n: bootstrap(runs[n], runs["small-1536"]) for n in models if n != "small-1536"},
        "bootstrap_small_vs_bm25": bootstrap(runs["small-1536"], bm25),
    }


def bootstrap(run: RetrievalRun, base: RetrievalRun, rounds: int = 2000) -> dict:
    paired = np.array([(a.precision or 0) - (b.precision or 0) for a, b in zip(run.questions, base.questions, strict=True)])
    rng = np.random.default_rng(7)
    means = [float(rng.choice(paired, len(paired)).mean()) for _ in range(rounds)]
    return {"diff": round(float(paired.mean()), 4), "ci95": [round(float(np.percentile(means, p)), 4) for p in (2.5, 97.5)]}


async def e5(tenders: list[Tender], pairs: int = 600) -> dict:
    """¿Hay un umbral de «suficientemente parecido»? Pares que comparten CPV específico frente a pares de CPV ajeno."""
    from app.services import llm_client

    eligible = [t for t in tenders if t.specific]
    near, far = sample_pairs(eligible, pairs)
    titles = sorted({eligible[i].title for pair in (*near, *far) for i in pair})
    batch = await llm_client.embed_many(titles)
    vectors = {t: np.array(normalize(v)) for t, v in zip(titles, batch.vectors, strict=True)}
    sims = {name: np.array([float(vectors[eligible[a].title] @ vectors[eligible[b].title]) for a, b in group])
            for name, group in (("near", near), ("far", far))}
    # El corte se elige con la mitad de los pares y se informa con la otra: en los mismos pares parecería mejor de lo que es.
    half = {name: (values[::2], values[1::2]) for name, values in sims.items()}
    at = best_cut(half["near"][0], half["far"][0])
    return {
        "pairs": {name: len(values) for name, values in sims.items()}, "tokens": batch.input_tokens, "auc": round(auc(sims["near"], sims["far"]), 4),
        "near": {f"p{p}": round(float(np.percentile(sims["near"], p)), 3) for p in (5, 50, 95)},
        "far": {f"p{p}": round(float(np.percentile(sims["far"], p)), 3) for p in (5, 50, 95)},
        "threshold": round(at, 2), "kept_near": round(float((half["near"][1] >= at).mean()), 3),
        "kept_far": round(float((half["far"][1] >= at).mean()), 3),
        "at_0.92": {name: round(float((values >= 0.92).mean()), 4) for name, values in sims.items()},
    }


def sample_pairs(tenders: list[Tender], quota: int, *, attempts: int = 400_000, seed: int = 7) -> tuple[list[tuple[int, int]], list[tuple[int, int]]]:
    """Primeros pares distintos que salen al azar de cada clase, hasta la cuota o hasta agotar los intentos."""
    rng, seen = random.Random(seed), set()
    near: list[tuple[int, int]] = []
    far: list[tuple[int, int]] = []
    for _ in range(attempts):
        if (len(near) >= quota and len(far) >= quota) or len(tenders) < 2:
            break
        a, b = sorted(rng.sample(range(len(tenders)), 2))
        texts = frozenset((tenders[a].title.casefold(), tenders[b].title.casefold()))
        if len(texts) < 2 or texts in seen:  # Por textos: el mismo par no puede calibrar y validar a la vez.
            continue
        seen.add(texts)
        group = near if tenders[a].specific & tenders[b].specific else far
        if len(group) < quota:
            group.append((a, b))
    if min(len(near), len(far)) < 2:
        raise CorpusMissing("hacen falta dos pares de cada clase: uno calibra y otro valida")
    return near, far


def auc(near: np.ndarray, far: np.ndarray) -> float:
    """Probabilidad de que un par cercano supere a uno ajeno; un empate vale la mitad."""
    return float((near[:, None] > far[None, :]).mean() + 0.5 * (near[:, None] == far[None, :]).mean())


def best_cut(near: np.ndarray, far: np.ndarray) -> float:
    return max(np.linspace(0, 1, 101), key=lambda c: float((near >= c).mean() - (far >= c).mean()))


# ----------------------------------------------------------------------------- A · histórico


def history(options: RenderOptions) -> tuple[list[SourceDocument], list[Question], list[Question]]:
    """Presupuestos e histórico de reuniones ya seudonimizado como consulta. Dos golden: el propio proyecto y los otros relacionados."""
    folder = Path(get_settings().INGESTION_DOCUMENTS_DIR)
    sources = build_sources(load_documents("historical_budgets", folder), options)
    indexed = {s.source_id for s in sources}
    heard = build_sources(load_documents("meeting_transcripts", folder))
    if not all(s.exportable for s in heard):  # Las consultas también salen hacia el modelo.
        raise NotExportable("hay reuniones sin seudonimizar: reingiere")
    meetings = {s.source_id: s.body for s in heard}
    golden = yaml.safe_load((ROOT / "data" / "corpus" / "retrieval_golden.yaml").read_text(encoding="utf-8"))["queries"]
    own, others = [], []
    for case in golden:
        text = meetings.get(opaque_id("meeting_transcripts", case["transcript_id"]))
        refs = [budget_ref(b) for b in case["relevant_budget_ids"]]
        if text is None:
            continue
        if refs[0] in indexed:
            own.append(Question(case["transcript_id"], text, frozenset({refs[0]})))
        if rest := frozenset(refs[1:]) & indexed:
            others.append(Question(case["transcript_id"], text, rest, frozenset({refs[0]})))
    if not own or not others:
        raise CorpusMissing("el golden no tiene consultas evaluables sobre lo ingerido")
    return sources, own, others


async def e3_e4() -> dict:
    """¿Cifras en el texto? ¿Cabecera? Sobre el histórico, con BM25 y con vectores."""
    rows, tokens = [], 0
    for label, options in (("base", RenderOptions()), ("con cifras", RenderOptions(figures=True)), ("sin cabecera", RenderOptions(header=False))):
        revision = corpus_revision()  # Antes de leer el histórico: un olvido a partir de aquí se nota.
        sources, own, others = history(options)
        for name in ("whole", "structural"):
            result = build(name, options).chunk(sources)
            for kind, questions in (("propio", own), ("otros", others)):
                corpus = EvalCorpus("history", sources, questions, local_only=False)
                run = score(bm25_retriever(result.chunks), corpus, result.chunks, result.strategy, "bm25")
                rows.append({"render": label, "golden": kind, **row(run)})
                run, used = await vector(corpus, result.chunks, result.strategy, revision=revision)
                rows.append({"render": label, "golden": kind, **row(run)})
                tokens += used
    return {"rows": rows, "tokens": tokens}


# ----------------------------------------------------------------------------- C · clases (solo local)


def e2_e7() -> dict:
    """¿Qué estrategia y qué tamaño? ¿Segmentar por temas mejora al corte fijo? Solo BM25: las clases no salen del equipo."""
    corpus = load_classes()
    if not corpus.questions:
        raise CorpusMissing(f"el corpus «{corpus.name}» no tiene preguntas evaluables")
    rows = []
    for name, params in [
        *(("fixed", {"size": s}) for s in (128, 256, 512)), *(("recursive", {"size": s}) for s in (64, 128, 256, 512, 1024)),
        *(("block_window", {"size": s}) for s in (128, 256, 512)), *(("topic_tiling", {"size": s}) for s in (256, 512)),
    ]:
        result = build(name, **params).chunk(corpus.sources)
        rows.append(row(score(bm25_retriever(result.chunks), corpus, result.chunks, result.strategy, "bm25")))
    return {"rows": rows}


async def run(only: set[str]) -> dict:
    out: dict = {}
    if not only or only & {"e2", "e7"}:
        out["e2_e7"] = e2_e7()
    if not only or only & {"e1", "e6"}:
        both = not only or "e6" in only
        out["e1_e6" if both else "e1"] = await e1_e6(load_tenders(), tuple(MODELS) if both else ("small-1536",))
    if not only or "e5" in only:
        archives = sorted(TENDER_FOLDER.glob("*.zip"))
        if not archives:
            raise CorpusMissing(f"no hay ZIP de la PLACSP en {TENDER_FOLDER}")
        out["e5"] = await e5(list(iter_tenders(archives[-1])))
    if not only or only & {"e3", "e4"}:
        out["e3_e4"] = await e3_e4()
    return {name: {"date": date.today().isoformat(), **section} for name, section in out.items()}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Experimentos E1–E7 de la sesión 7.")
    parser.add_argument("--only", default="", help="lista separada por comas: e1…e7")
    args = parser.parse_args(argv)
    only = {name.strip() for name in args.only.split(",") if name.strip()}
    if unknown := only - {f"e{n}" for n in range(1, 8)}:
        parser.error(f"experimentos desconocidos: {', '.join(sorted(unknown))}")
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)  # Antes de pagar nada.
    results = asyncio.run(run(only))
    stored = json.loads(OUTPUT.read_text(encoding="utf-8")) if OUTPUT.exists() else {}
    stored.pop("date", None)
    draft = OUTPUT.with_suffix(".tmp")
    draft.write_text(json.dumps({**stored, **results}, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    os.replace(draft, OUTPUT)
    print(json.dumps(results, ensure_ascii=False, indent=1))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
