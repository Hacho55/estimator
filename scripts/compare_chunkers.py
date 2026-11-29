"""Estadísticos de las estrategias de troceado sobre el corpus ingerido. Sin red y sin escribir nada.

uv run python scripts/compare_chunkers.py --source historical_budgets
uv run python scripts/compare_chunkers.py --source meeting_transcripts --strategies block_window,structural --no-header

Sin ``--strategies`` corren las gratuitas; una de pago hay que pedirla por su nombre.
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import asdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.rag.analysis.stats import ChunkingStats, chunking_stats  # noqa: E402
from app.rag.chunking.base import ChunkTooLarge  # noqa: E402
from app.rag.chunking.registry import UnknownStrategy, build, free_strategies  # noqa: E402
from app.rag.chunking.source import RenderOptions, build_sources  # noqa: E402
from app.schemas.ingestion import Document  # noqa: E402

COLUMNS = (
    "strategy", "documents", "chunks", "distinct_texts", "distinct_bodies", "minimum", "p50", "p95", "maximum", "orphans",
    "oversized", "tokens",
)


def load_documents(source: str, folder: Path) -> list[Document]:
    path = folder / f"{source}.jsonl"
    return [Document.model_validate_json(line) for line in path.read_text(encoding="utf-8").split("\n") if line.strip()]


def table(rows: list[ChunkingStats]) -> str:
    lines = ["| " + " | ".join(COLUMNS) + " |", "|" + "---|" * len(COLUMNS)]
    return "\n".join(lines + ["| " + " | ".join(str(asdict(row)[c]) for c in COLUMNS) + " |" for row in rows])


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Compara estrategias de troceado (sin red).")
    parser.add_argument("--source", required=True, help="fuente ingerida (nombre del catálogo)")
    parser.add_argument("--strategies", default="", help="lista separada por comas; vacío = todas las gratuitas")
    parser.add_argument("--documents", default="", help="carpeta de JSONL (por defecto INGESTION_DOCUMENTS_DIR)")
    parser.add_argument("--no-header", action="store_true")
    parser.add_argument("--figures", action="store_true", help="año y horas dentro del texto")
    parser.add_argument("--show", action="store_true", help="imprime el primer chunk de cada estrategia")
    args = parser.parse_args(argv)
    folder = Path(args.documents or get_settings().INGESTION_DOCUMENTS_DIR)
    options = RenderOptions(header=not args.no_header, figures=args.figures)
    names = [name.strip() for name in args.strategies.split(",") if name.strip()] or free_strategies()
    try:
        chunkers = [build(name, options) for name in names]
        sources = build_sources(load_documents(args.source, folder), options)
    except (UnknownStrategy, FileNotFoundError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    rows = []
    for chunker in chunkers:
        try:
            result = chunker.chunk(sources)
        except ChunkTooLarge as exc:
            print(f"{chunker.key}: no aplicable ({exc})", file=sys.stderr)
            continue
        rows.append(chunking_stats(result))
        if args.show and result.chunks:
            print(f"--- {result.chunks[0].chunk_id}\n{result.chunks[0].text}\n")
    print(table(rows))
    if not rows:
        print("Error: ninguna estrategia se pudo aplicar", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
