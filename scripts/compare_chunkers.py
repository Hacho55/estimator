"""Estadísticos de las estrategias de troceado sobre el corpus ingerido o la muestra del curso. No escribe nada.

uv run python scripts/compare_chunkers.py --source historical_budgets
uv run python scripts/compare_chunkers.py --source meeting_transcripts --strategies block_window,structural --no-header
uv run python scripts/compare_chunkers.py --source course --strategies structural,semantic,propositional,contextual --max-units 200

Sin ``--strategies`` corren las gratuitas, sin red. Una de pago hay que pedirla por su nombre y llama al modelo.
``course`` es la muestra del curso (copia local).
"""

from __future__ import annotations

import argparse
import asyncio
import sys
import time
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.errors import ServiceError  # noqa: E402
from app.rag.analysis.stats import ChunkingStats, chunking_stats  # noqa: E402
from app.rag.chunking.base import Chunker, ChunkTooLarge  # noqa: E402
from app.rag.chunking.model_strategies import CostExceeded, TooManyUnits  # noqa: E402
from app.rag.chunking.registry import STRATEGIES, UnknownStrategy, build, free_strategies  # noqa: E402
from app.rag.chunking.source import RenderOptions, SourceDocument, build_sources  # noqa: E402
from app.schemas.ingestion import Document  # noqa: E402
from evals.retrieval_corpora import load_course  # noqa: E402

COLUMNS = (
    "strategy", "documents", "chunks", "distinct_texts", "distinct_bodies", "minimum", "p50", "p95", "maximum", "orphans",
    "oversized", "degraded", "tokens", "extra_api_calls", "extra_cost_usd", "seconds",
)


def load_documents(source: str, folder: Path) -> list[Document]:
    path = folder / f"{source}.jsonl"
    return [Document.model_validate_json(line) for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]


def table(rows: list[tuple[ChunkingStats, float]]) -> str:
    lines = ["| " + " | ".join(COLUMNS) + " |", "|" + "---|" * len(COLUMNS)]
    for stats, seconds in rows:
        cells = {**asdict(stats), "seconds": f"{seconds:.2f}"}
        lines.append("| " + " | ".join("?" if cells[c] is None else str(cells[c]) for c in COLUMNS) + " |")
    return "\n".join(lines)


def make(name: str, options: RenderOptions, max_units: int | None, max_cost: float | None) -> Chunker:
    factory = STRATEGIES.get(name)
    if factory is None or not factory.paid:
        return build(name, options)
    from app.services.chunking_model import models_for

    limits = {key: value for key, value in (('max_units', max_units), ('max_cost_usd', max_cost)) if value is not None}
    return build(name, options, **models_for(name), **limits)


async def run_all(chunkers: list[Chunker], sources: list[SourceDocument], *, show: bool) -> list[tuple[ChunkingStats, float]]:
    rows = []
    for chunker in chunkers:  # Un solo bucle: el cliente del modelo queda atado a él.
        started = time.perf_counter()
        try:
            result = await chunker.run(sources)
        except (ChunkTooLarge, CostExceeded, TooManyUnits, ServiceError) as exc:
            print(f"{chunker.key}: no aplicable ({exc})", file=sys.stderr)
            continue
        rows.append((chunking_stats(result), time.perf_counter() - started))
        if show and result.chunks:
            print(f"--- {result.chunks[0].chunk_id}\n{result.chunks[0].text}\n")
    return rows


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compara estrategias de troceado (sin red).")
    parser.add_argument("--source", required=True, help="fuente ingerida (nombre del catálogo)")
    parser.add_argument("--strategies", default="", help="lista separada por comas; vacío = todas las gratuitas")
    parser.add_argument("--documents", default="", help="carpeta de JSONL (por defecto INGESTION_DOCUMENTS_DIR)")
    parser.add_argument("--max-cost", type=float, help="tope de gasto en USD de cada estrategia de pago (0,10 por defecto)")
    parser.add_argument("--max-units", type=int, help="tope de textos o llamadas de cada estrategia de pago")
    parser.add_argument("--no-header", action="store_true")
    parser.add_argument("--figures", action="store_true", help="año y horas dentro del texto")
    parser.add_argument("--show", action="store_true", help="imprime el primer chunk de cada estrategia")
    args = parser.parse_args(argv)
    folder = Path(args.documents or get_settings().INGESTION_DOCUMENTS_DIR)
    options = RenderOptions(header=not args.no_header, figures=args.figures)
    names = [name.strip() for name in args.strategies.split(",") if name.strip()] or free_strategies()
    try:
        chunkers = [make(name, options, args.max_units, args.max_cost) for name in names]
        sources = load_course(options=options) if args.source == "course" else build_sources(load_documents(args.source, folder), options)
    except (UnknownStrategy, FileNotFoundError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    rows = asyncio.run(run_all(chunkers, sources, show=args.show))
    print(table(rows))
    if not rows:
        print("Error: ninguna estrategia se pudo aplicar", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
