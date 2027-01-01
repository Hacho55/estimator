"""Calibra el umbral de la estimación con histórico (sesión 9, F4) con el golden de recuperación.

    uv run python scripts/calibrate_rag.py --covered 40 --output experiments/s09-rag/calibration.json

Pasa reuniones sintéticas (``data/corpus``) por el tachado, la ficha y la búsqueda reales, sin umbral, con y sin filtro de sector. Compara dos
grupos: reuniones con presupuestos relevantes conocidos y reuniones de sectores que el corpus no tiene, que deberían quedar en
«sin evidencia». Necesita el índice cargado (``scripts/query_examples.py``). Llama al modelo: se para al llegar a ``--max-spend-usd``
(aproximado: se mira entre lotes y no cuenta los embeddings, que son milésimas).
No guarda textos.

El golden cita presupuestos por su número (``BUDGET-…``) y el almacén solo conoce ids opacos: se enlazan por título, tipo y fecha,
que no se repiten. Así no depende de la sal con la que se hizo la ingesta. Solo entran reuniones con todos sus relevantes enlazados.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import statistics
import sys
from pathlib import Path

import yaml
from sqlalchemy import text

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.persistence.database import get_async_session_factory  # noqa: E402
from app.routers.vector_search import get_vector_searcher  # noqa: E402
from app.schemas.rag import EstimationQuery  # noqa: E402
from app.services.query_reformulator import compose_search_text, reformulate  # noqa: E402
from app.services.rag_estimator import redact_or_refuse  # noqa: E402

CORPUS = ROOT / "data" / "corpus"
# Proyectos que el histórico no tiene, sin sector que los delate: el golden no trae ninguno así. Fichas a mano, sin llamar al modelo.
OUT_OF_DOMAIN = (
    EstimationQuery(function="Videojuego multijugador de estrategia para consolas", features=["motor de juego", "partidas en red"]),
    EstimationQuery(function="Firmware para un dron agrícola", features=["control de vuelo", "lectura de sensores"]),
    EstimationQuery(function="Compilador para un lenguaje propio", features=["analizador sintáctico", "generación de código"]),
    EstimationQuery(function="Reforma de una cocina", features=["fontanería", "alicatado", "muebles a medida"]),
    EstimationQuery(function="Película de animación en 3D", features=["modelado de personajes", "render"]),
    EstimationQuery(function="Robot industrial de soldadura", features=["visión artificial", "control de ejes"]),
    EstimationQuery(function="Red de sensores sísmicos", features=["calibración de estaciones", "telemetría por satélite"]),
    EstimationQuery(function="Traducción de una novela", features=["corrección de estilo", "maquetación del libro"]),
)
DEPTH = 10  # Presupuestos por reunión en el resultado; al menos RAG_TOP_K, que es lo que cuenta el barrido.
BATCH = 8  # Reuniones a la vez. El gasto se comprueba entre lotes: puede pasarse del tope en un lote como mucho.
THRESHOLDS = tuple(round(0.20 + 0.02 * i, 2) for i in range(21))  # 0,20 a 0,60.


def pick(cases: list[dict], n: int) -> list[dict]:
    """``n`` casos repartidos por todo el golden, siempre los mismos."""
    return cases if n >= len(cases) else [cases[i * len(cases) // n] for i in range(n)]


def link_budgets(stored: list[tuple[int, dict]]) -> dict[str, int]:
    """``BUDGET-…`` → documento del almacén. El almacén guarda una versión de cada presupuesto: vale la que coincida."""
    by_signature = {(m["title"], m["project_type"], str(m["valid_from"])): document_id for document_id, m in stored}
    linked = {}
    for path in sorted((CORPUS / "historical_budgets").glob("*.json")):
        raw = json.loads(path.read_text(encoding="utf-8"))
        found = by_signature.get((raw["title"], raw["project_type"], str(raw.get("signed_at"))[:10]))
        if found is not None:
            linked[raw["budget_id"]] = found
    return linked


def sweep(rows: list[dict], variant: str, k: int) -> list[dict]:
    """Por umbral: cuántas reuniones con histórico conservan alguno relevante, cuánto ruido entra y cuántas sin histórico se niegan."""
    covered, uncovered = [r for r in rows if r["relevant"]], [r for r in rows if not r["relevant"]]
    out = []
    for threshold in THRESHOLDS:
        kept = {r["id"]: [h for h in r[variant][:k] if h["distance"] <= threshold] for r in rows}
        out.append({
            "threshold": threshold,
            "covered_with_a_relevant": round(sum(any(h["relevant"] for h in kept[r["id"]]) for r in covered) / len(covered), 3),
            "covered_refused": round(sum(not kept[r["id"]] for r in covered) / len(covered), 3),
            "sources_per_covered": round(statistics.mean(len(kept[r["id"]]) for r in covered), 2),
            "uncovered_refused": round(sum(not kept[r["id"]] for r in uncovered) / len(uncovered), 3) if uncovered else None,
        })
    return out


async def run(covered: int, max_spend: float) -> dict:
    golden = yaml.safe_load((CORPUS / "retrieval_golden.yaml").read_text(encoding="utf-8"))
    async with get_async_session_factory()() as session:
        rows_db = await session.execute(text("SELECT document_id, metadata FROM chunks WHERE chunk_type = 'project'"))
        stored = [(row[0], row[1]) for row in rows_db]
    linked = link_budgets(stored)
    known = [case for case in golden["queries"] if all(b in linked for b in case["relevant_budget_ids"])]
    cases = pick(known, covered) + golden["out_of_coverage"]
    if not known or covered < 1:
        raise SystemExit("No hay reuniones con histórico enlazado: carga el índice con scripts/query_examples.py y usa --covered ≥ 1.")
    searcher, spent, depth = get_vector_searcher(), 0.0, max(DEPTH, get_settings().RAG_TOP_K)

    async def one(case: dict) -> dict:
        transcript = (CORPUS / "meeting_transcripts" / f"{case['transcript_id']}.txt").read_text(encoding="utf-8")
        # La primera línea es una etiqueta del generador del corpus (sector incluido): no la dice nadie en la reunión.
        body = transcript.split("\n", 1)[1]
        query, calls = await reformulate(await redact_or_refuse(body))
        costs = [call.cost_usd for call in calls]
        search_text = compose_search_text(query)
        relevant = {linked[b] for b in case["relevant_budget_ids"]}
        row = {"id": case["transcript_id"], "sector": case["sector"], "brief_sector": query.sector, "relevant": len(relevant),
               "attempts": len(calls), "cost_usd": None if None in costs else sum(costs)}
        for variant, sector in (("all", None), ("by_sector", query.sector)):
            found = await searcher.find_budgets(search_text, k=depth, max_distance=2, sector=sector) if search_text else None
            row[variant] = [
                {"distance": b.distance, "relevant": b.source_id in relevant, "same_sector": b.sector == case["sector"]}
                for b in (found.budgets if found else [])
            ]
        return row

    rows: list[dict] = []
    for start in range(0, len(cases), BATCH):
        rows += await asyncio.gather(*(one(case) for case in cases[start : start + BATCH]))
        if any(row["cost_usd"] is None for row in rows):
            print("Aviso: el proxy no informa del coste de alguna llamada; el tope no la cuenta.", file=sys.stderr)
        spent = sum(row["cost_usd"] or 0.0 for row in rows)
        if spent >= max_spend and start + BATCH < len(cases):
            raise SystemExit(f"Gasto conocido {spent:.4f} USD: se llegó al tope de {max_spend} con {len(rows)} reuniones.")
    foreign = []
    for query in OUT_OF_DOMAIN:
        found = await searcher.find_budgets(compose_search_text(query), k=1, max_distance=2)
        foreign.append({"function": query.function, "nearest": found.budgets[0].distance})
    k = get_settings().RAG_TOP_K
    return {
        "model": get_settings().LLM_MODEL, "embedding": get_settings().EMBEDDING_MODEL, "budgets_indexed": len(stored),
        "golden_usable": len(known), "top_k": k,
        "meetings": len(rows), "known_cost_usd": round(spent, 6), "calls_without_cost": sum(r["cost_usd"] is None for r in rows),
        "brief_sector_matches": round(sum(r["sector"] == r["brief_sector"] for r in rows) / len(rows), 3),
        "sweep": {variant: sweep(rows, variant, k) for variant in ("all", "by_sector")}, "out_of_domain": foreign, "rows": rows,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--covered", type=int, default=40, help="reuniones con histórico que se prueban")
    parser.add_argument("--max-spend-usd", type=float, default=0.2)
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    result = asyncio.run(run(args.covered, args.max_spend_usd))
    print(json.dumps({key: value for key, value in result.items() if key not in {"rows", "sweep", "out_of_domain"}}, ensure_ascii=False))
    for variant, lines in result["sweep"].items():
        print(f"\n{variant}: umbral · con alguno relevante · con histórico rechazadas · fuentes por reunión · sin histórico rechazadas")
        for line in lines:
            print("  " + "  ".join(str(value) for value in line.values()))
    print("\nAjenos al histórico, distancia al presupuesto más parecido:")
    for item in sorted(result["out_of_domain"], key=lambda i: i["nearest"]):
        print(f"  {item['nearest']:.3f}  {item['function']}")
    if args.output:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
