"""Comprueba que lo de la sesión 7 está en pie. Sin red y sin escribir."""

from __future__ import annotations

import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pydantic import ValidationError  # noqa: E402

from app.config import get_settings  # noqa: E402
from app.rag import tokens  # noqa: E402
from app.rag.chunking.registry import chunk_by_kind, free_strategies  # noqa: E402
from app.rag.chunking.source import build_sources  # noqa: E402
from scripts.compare import load_pairs  # noqa: E402
from scripts.compare_chunkers import load_documents  # noqa: E402
from scripts.eval_retrieval import load_baselines  # noqa: E402

SOURCES = ("historical_budgets", "meeting_transcripts", "proposals_docx")


def corpus() -> str:
    folder = Path(get_settings().INGESTION_DOCUMENTS_DIR)
    documents = [d for name in SOURCES for d in load_documents(name, folder)]
    sources = build_sources(documents)
    if blocked := [s.source_id for s in sources if not s.exportable]:
        raise ValueError(f"{len(blocked)} documentos sin seudonimizar: reingiere")
    results = chunk_by_kind(sources)
    return f"{len(documents)} documentos, {len(sources)} originales, " + ", ".join(f"{r.strategy}: {len(r.chunks)}" for r in results)


def baselines() -> str:
    found = load_baselines()
    if not found:
        raise FileNotFoundError("no hay líneas base: scripts/eval_retrieval.py --save-baseline")
    return ", ".join(f"{name} {baseline.hit_rate:.3f}" for name, baseline in found.items())


CHECKS: dict[str, Callable[[], str]] = {
    "Tokenizador de embeddings": lambda: f"{tokens.EMBEDDING_ENCODING}, {tokens.count_tokens('hola mundo')} tokens",
    "Estrategias sin red": lambda: ", ".join(free_strategies()),
    "Corpus ingerido y troceable": corpus,
    "Parejas de la prueba de cordura": lambda: f"{len(load_pairs().pairs)} parejas",
    "Líneas base de recuperación": lambda: baselines(),
    "Modelo de embeddings": lambda: f"{get_settings().EMBEDDING_MODEL} ({get_settings().EMBEDDING_DIMS})",
}


def explain(exc: Exception) -> str:
    """Un error de validación repite el valor, que puede ser un dato sin seudonimizar: solo el campo y el motivo."""
    if isinstance(exc, ValidationError):
        found = {f"{'.'.join(map(str, e['loc']))}: {e['type']}" for e in exc.errors(include_input=False, include_url=False)}
        return f"ValidationError: {'; '.join(sorted(found))}"
    return f"{type(exc).__name__}: {exc}"


def main() -> int:
    failed = 0
    for name, check in CHECKS.items():
        try:
            print(f"✓ {name}: {check()}")
        except Exception as exc:  # noqa: BLE001 - se informa y se sigue
            failed += 1
            print(f"✗ {name}: {explain(exc)}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
