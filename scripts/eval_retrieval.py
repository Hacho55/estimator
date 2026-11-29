"""Evalúa una recuperación sobre los corpus locales y la compara con su línea base.

    uv run python scripts/eval_retrieval.py --corpus classes --strategy recursive --size 512
    uv run python scripts/eval_retrieval.py --corpus tenders --strategy whole --retriever vector   # llama al modelo (céntimos)
    uv run python scripts/eval_retrieval.py --corpus classes --strategy recursive --save-baseline

Las clases no salen del equipo: con ``--retriever vector`` se rechazan siempre (D-7.14).
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import sys
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.domain.similarity import normalize  # noqa: E402
from app.errors import ServiceError  # noqa: E402
from app.rag.analysis.bm25 import Bm25  # noqa: E402
from app.rag.analysis.retrieval import Incomparable, Retriever, compare, corpus_digest, evaluate, to_baseline  # noqa: E402
from app.rag.chunking.base import ChunkTooLarge  # noqa: E402
from app.rag.chunking.model_strategies import CostExceeded, TooManyUnits  # noqa: E402
from app.rag.chunking.registry import STRATEGIES, build  # noqa: E402
from app.rag.embedding.cache import VectorCache  # noqa: E402
from app.rag.embedding.embedder import Embedder, IdentityMismatch  # noqa: E402
from app.schemas.chunking import Chunk  # noqa: E402
from app.schemas.embedding import EmbeddingIdentity, EmbeddingRun  # noqa: E402
from app.schemas.retrieval_eval import Baseline, RetrievalRun  # noqa: E402
from evals.retrieval_corpora import LOADERS, CorpusMissing, EvalCorpus  # noqa: E402

BASELINES = ROOT / "evals" / "retrieval_baselines.json"
EVAL_CACHE = ROOT / "data" / "ingestion" / "embeddings" / "eval"
BUDGETS = (640, 1280, 2560, 5120)
MAIN_BUDGET = 2560
run_degraded: dict[str, int] = {}  # Unidades degradadas de la última ejecución de cada corpus.


class LocalOnly(PermissionError):
    """El corpus no puede salir del equipo."""


def bm25_retriever(chunks: list[Chunk]) -> Retriever:
    index = Bm25([chunk.text for chunk in chunks])
    return lambda query, limit: [chunks[i] for i, _ in index.rank(query, limit)]


_asked: dict[tuple[str, int, str], list[float]] = {}  # Vectores de las preguntas de esta ejecución: se pagan una vez.


def corpus_revision() -> int:
    """De la caché de eval. Se lee antes de cargar documentos del producto (``vector_retriever(revision=…)``)."""
    return VectorCache(EVAL_CACHE).revision()


async def vector_retriever(
    corpus: EvalCorpus, chunks: list[Chunk], dimensions: int | None, *, identity: EmbeddingIdentity | None = None, revision: int | None = None,
) -> tuple[Retriever, EmbeddingRun]:
    """Búsqueda exacta por coseno. La caché de eval es aparte de la del producto. ``revision`` solo se omite con corpus públicos,
    que el derecho al olvido no toca."""
    if corpus.local_only:
        raise LocalOnly(f"el corpus «{corpus.name}» no puede enviarse al proveedor de embeddings (D-7.14)")
    from app.services import llm_client

    settings = get_settings()
    identity = identity or EmbeddingIdentity(model=settings.EMBEDDING_MODEL, dimensions=dimensions or settings.EMBEDDING_DIMS)

    async def embed_many(texts: list[str]):
        return await llm_client.embed_many(texts, model=identity.model, dimensions=dimensions)

    embedder = Embedder(embed_many, identity, cache=VectorCache(EVAL_CACHE))
    run = await embedder.embed(chunks, revision=corpus_revision() if revision is None else revision)
    if not run.chunks:
        return (lambda query, limit: []), run
    # Norma 1 exacta: el producto escalar es el coseno. numpy, solo en este script de evaluación.
    matrix = np.array([normalize(e.embedding) for e in run.chunks], dtype=np.float64)
    texts = sorted({q.text for q in corpus.questions})
    if new := [text for text in texts if (identity.model, identity.dimensions, text) not in _asked]:
        asked = await embed_many(new)
        if asked.identity != identity:
            raise IdentityMismatch(f"se esperaba {identity} y llegó {asked.identity}")
        _asked.update({(identity.model, identity.dimensions, text): v for text, v in zip(new, asked.vectors, strict=True)})
        run.input_tokens += asked.input_tokens
        run.calls += asked.calls
    query_vectors = {text: np.array(normalize(_asked[identity.model, identity.dimensions, text])) for text in texts}

    def retrieve(query: str, limit: int) -> list[Chunk]:
        order = np.argsort(-(matrix @ query_vectors[query]), kind="stable")[:limit]
        return [run.chunks[int(i)].chunk for i in order]

    return retrieve, run


def summary(run: RetrievalRun) -> str:
    cells = [f"{run.strategy}", run.retriever, str(run.chunks), str(run.answered)]
    cells += [f"{run.hit_rate(b):.3f}" for b in run.fingerprint.budgets] + [f"{run.mrr:.3f}"]
    cells.append("" if run.precision is None else f"{run.precision:.3f}")
    return "| " + " | ".join(cells) + " |"


def header(run: RetrievalRun) -> str:
    budgets = (f"hit@{b}tok" for b in run.fingerprint.budgets)
    names = ["estrategia", "buscador", "chunks", "preguntas", *budgets, "MRR", f"precisión@{run.fingerprint.k}"]
    return "| " + " | ".join(names) + " |\n|" + "---|" * len(names)


def load_baselines() -> dict[str, Baseline]:
    if not BASELINES.exists():
        return {}
    return {name: Baseline.model_validate(data) for name, data in json.loads(BASELINES.read_text(encoding="utf-8")).items()}


def save_baseline(run: RetrievalRun) -> None:
    stored = {name: b.model_dump() for name, b in load_baselines().items()}
    stored[run.name] = to_baseline(run, MAIN_BUDGET).model_dump()
    BASELINES.write_text(json.dumps(stored, ensure_ascii=False, indent=1, sort_keys=True) + "\n", encoding="utf-8")


def run_eval(*args, **kwargs) -> tuple[RetrievalRun, EmbeddingRun | None]:
    return asyncio.run(run_eval_async(*args, **kwargs))


async def run_eval_async(
    corpus: EvalCorpus, strategy: str, retriever: str, params: dict, dimensions: int | None = None
) -> tuple[RetrievalRun, EmbeddingRun | None]:
    if not corpus.questions:
        raise CorpusMissing(f"el corpus «{corpus.name}» no tiene preguntas evaluables")
    paid = STRATEGIES[strategy].paid
    if paid and corpus.local_only:
        raise LocalOnly(f"«{strategy}» llama a un modelo y el corpus «{corpus.name}» no puede salir del equipo (D-7.14)")
    if paid:
        from app.services.chunking_model import models_for

        params = {**params, **models_for(strategy)}
    result = await build(strategy, **params).run(corpus.sources)
    if result.degraded or result.extra_api_calls:
        print(f"Troceado: {result.extra_api_calls} llamadas, coste {result.extra_cost_usd}, {result.degraded} unidades degradadas.")
    spent = None
    if retriever == "vector":
        search, spent = await vector_retriever(corpus, result.chunks, dimensions)
    else:
        search = bm25_retriever(result.chunks)
    settings = get_settings()
    label = retriever if retriever == "bm25" else f"vector-{settings.EMBEDDING_MODEL}-{dimensions or settings.EMBEDDING_DIMS}"
    run = evaluate(
        search, corpus.questions, name=corpus.name, corpus_name=corpus.name, retriever_name=label, strategy=result.strategy,
        chunks=len(result.chunks), corpus=corpus_digest(corpus.sources), budgets=BUDGETS,
    )
    run_degraded[run.name] = result.degraded
    return run, spent


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Evalúa una recuperación sobre los corpus locales.")
    parser.add_argument("--corpus", choices=sorted(LOADERS), required=True)
    parser.add_argument("--strategy", choices=sorted(STRATEGIES), required=True)
    parser.add_argument("--retriever", choices=["bm25", "vector"], default="bm25")
    parser.add_argument("--size", type=int, help="tokens por chunk, en las estrategias que lo admiten")
    parser.add_argument("--dimensions", type=int, help="con vector: recorte Matryoshka en origen")
    parser.add_argument("--save-baseline", action="store_true")
    parser.add_argument("--margin", type=float, default=2.0, help="puntos de caída que se toleran")
    args = parser.parse_args(argv)
    if not (math.isfinite(args.margin) and args.margin >= 0):
        parser.error("--margin tiene que ser un número finito y no negativo")
    if args.dimensions is not None and (args.retriever != "vector" or args.dimensions < 1):
        parser.error("--dimensions va con --retriever vector y es un número positivo")
    params = {"size": args.size} if args.size else {}
    try:
        corpus = LOADERS[args.corpus]()
        run, spent = run_eval(corpus, args.strategy, args.retriever, params, args.dimensions)
    except (CorpusMissing, LocalOnly, ChunkTooLarge, CostExceeded, TooManyUnits, ServiceError, TypeError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    print(header(run))
    print(summary(run))
    print(f"Una pregunta vale {run.point:.2f} puntos.")
    if spent is not None:
        print(f"Embeddings: {spent.embedded} textos nuevos, {spent.cached} de caché, {spent.input_tokens} tokens, coste {spent.cost_usd}.")
    if args.save_baseline:
        if run_degraded.get(run.name):
            print("Error: no se guarda como línea base un troceado con unidades degradadas", file=sys.stderr)
            return 1
        save_baseline(run)
        print(f"Línea base guardada en {BASELINES.relative_to(ROOT)}.")
        return 0
    baseline = load_baselines().get(run.name)
    if baseline is None:
        return 0
    try:
        result = compare(run, baseline, margin=args.margin)
    except Incomparable as exc:
        print(f"No comparable con la línea base: {exc}", file=sys.stderr)
        return 1
    print(f"Frente a {baseline.strategy} ({baseline.retriever}): {result.points:+.2f} puntos; {len(result.lost)} pierde, {len(result.gained)} gana.")
    if result.regressed:
        print(f"RETROCESO de más de {args.margin} puntos. Pierde: {', '.join(result.lost[:10])}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
