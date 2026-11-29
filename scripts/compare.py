"""Similitud entre textos con el embedder del servicio.

    uv run python scripts/compare.py --text-a "OAuth 2.0 backend" --text-b "Servicio de autorización con JWT"
    uv run python scripts/compare.py --pairs                       # prueba de cordura con el modelo configurado
    uv run python scripts/compare.py --pairs --models small,small-768,small-256,large,bge-m3 --write

En contenedor: ``docker compose run --rm <servicio> python scripts/compare.py …``. Llama al modelo (céntimos): no le pases
datos personales ni del corpus.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from datetime import date
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.domain import similarity  # noqa: E402
from app.errors import ServiceError  # noqa: E402
from app.rag.analysis.sanity import SanityReport, check  # noqa: E402
from app.schemas.embedding import EmbeddingBatch  # noqa: E402
from app.schemas.sanity import PairSet  # noqa: E402

PAIRS = ROOT / "evals" / "embedding_pairs.yaml"
REPORT = ROOT / "docs" / "embedding-sanity-check.md"
COMMENT_MARK = "## Comentario"
CONFIGURED = "configurado"
MODELS: dict[str, tuple[str, int | None]] = {
    "small": ("openrouter/openai/text-embedding-3-small", None),
    "small-768": ("openrouter/openai/text-embedding-3-small", 768),
    "small-256": ("openrouter/openai/text-embedding-3-small", 256),
    "large": ("openrouter/openai/text-embedding-3-large", None),
    "bge-m3": ("openrouter/baai/bge-m3", None),
    "qwen3-8b": ("openrouter/qwen/qwen3-embedding-8b", None),
    "gemini-001": ("openrouter/google/gemini-embedding-001", None),
}


def load_pairs(path: Path = PAIRS) -> PairSet:
    return PairSet.model_validate(yaml.safe_load(path.read_text(encoding="utf-8")))


async def _embed(texts: list[str], model: str | None, dimensions: int | None) -> EmbeddingBatch:
    from app.services import llm_client

    return await llm_client.embed_many(texts, model=model, dimensions=dimensions)


def markdown(pairs: PairSet, reports: dict[str, tuple[SanityReport, EmbeddingBatch]]) -> str:
    names = list(reports)
    lines = ["# Prueba de cordura de los embeddings", "",
             f"Generado con `scripts/compare.py --pairs --models {','.join(names)} --write` el {date.today().isoformat()}. Parejas:",
             "`evals/embedding_pairs.yaml` (textos inventados, nada del corpus). Coseno con la biblioteca estándar.", "",
             "## Margen", "",
             "Pareja cercana menos negativo difícil (*hard*) o ajeno (*far*) de su grupo. Lo que importa es el signo y la holgura:",
             "cada modelo tiene su escala y los valores absolutos no se comparan entre columnas.", "",
             "| Grupo | Contra | " + " | ".join(names) + " |", "|---|---|" + "---|" * len(names)]
    first = next(iter(reports.values()))[0]
    for i, margin in enumerate(first.margins):
        lines.append(f"| {margin.group} | {margin.against} | " + " | ".join(f"{reports[n][0].margins[i].value:+.3f}" for n in names) + " |")
    lines += ["", "## Similitud", "", "| Pareja | Espera | " + " | ".join(names) + " |", "|---|---|" + "---|" * len(names)]
    for pair in pairs.pairs:
        lines.append(f"| {pair.id} | {pair.expect} | " + " | ".join(f"{reports[n][0].similarities[pair.id]:.3f}" for n in names) + " |")
    lines += ["", "## Vectores", "", "| Configuración | Modelo | Dimensiones | Norma mín.–máx. | ms | Tokens |", "|---|---|---|---|---|---|"]
    for name, (_, batch) in reports.items():
        norms = [similarity.norm(v) for v in batch.vectors]
        span, who = f"{min(norms):.4f}–{max(norms):.4f}", batch.identity
        lines.append(f"| {name} | `{who.model}` | {who.dimensions} | {span} | {batch.latency_ms:.0f} | {batch.input_tokens} |")
    return "\n".join(lines) + "\n"


async def run_pairs(pairs: PairSet, names: list[str]) -> dict[str, tuple[SanityReport, EmbeddingBatch]]:
    reports = {}
    for name in names:
        model, dimensions = MODELS.get(name, (None, None))  # ``configurado``: lo que use el servicio.
        batch = await _embed(pairs.texts, model, dimensions)
        reports[name] = (check(pairs.pairs, dict(zip(pairs.texts, batch.vectors, strict=True))), batch)
    return reports


async def compare_texts(a: str, b: str, model: str | None, dimensions: int | None) -> str:
    batch = await _embed([a, b], model, dimensions)
    value = similarity.cosine_similarity(*batch.vectors)
    return f"Texto A: {a}\nTexto B: {b}\nModelo: {batch.identity.model} ({batch.identity.dimensions})\nSimilitud coseno: {value:.4f}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Similitud coseno entre dos textos, o la prueba de cordura.")
    parser.add_argument("--text-a")
    parser.add_argument("--text-b")
    parser.add_argument("--pairs", action="store_true", help="prueba de cordura con evals/embedding_pairs.yaml")
    parser.add_argument("--models", default="", help=f"con --pairs: lista separada por comas de {', '.join(MODELS)}")
    parser.add_argument("--write", action="store_true", help=f"con --pairs: reescribe la parte generada de {REPORT.relative_to(ROOT)}")
    parser.add_argument("--dimensions", type=int, help="con dos textos: recorte Matryoshka en origen")
    args = parser.parse_args(argv)
    if args.pairs and (args.text_a is not None or args.text_b is not None or args.dimensions is not None):
        parser.error("--pairs no se combina con --text-a, --text-b ni --dimensions")
    if not args.pairs and (not args.text_a or not args.text_b or args.models or args.write):
        parser.error("usa --text-a y --text-b (sin --models ni --write), o bien --pairs")
    names = [n.strip() for n in args.models.split(",") if n.strip()]
    if unknown := [n for n in names if n not in MODELS]:
        parser.error(f"modelos desconocidos: {', '.join(unknown)}")
    names = names or [CONFIGURED]
    pairs = load_pairs()
    old = REPORT.read_text(encoding="utf-8") if args.write and REPORT.exists() else None
    if old is not None and f"\n{COMMENT_MARK}\n" not in old:
        print(f"Error: {REPORT.name} no tiene la línea «{COMMENT_MARK}»; no se toca para no perder el comentario", file=sys.stderr)
        return 1
    try:
        if not args.pairs:
            print(asyncio.run(compare_texts(args.text_a, args.text_b, None, args.dimensions)))
            return 0
        reports = asyncio.run(run_pairs(pairs, names))
    except (ServiceError, similarity.VectorError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    text = markdown(pairs, reports)
    if args.write:
        kept = old.partition(f"\n{COMMENT_MARK}\n")[2] if old is not None else ""  # Lo escrito a mano va tras la marca.
        REPORT.write_text(f"{text}\n{COMMENT_MARK}\n{kept}", encoding="utf-8")
    print(text)
    failed = {name: [m.group for m in report.failures] for name, (report, _) in reports.items() if report.failures}
    if failed:
        print(f"Sin margen: {failed}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
