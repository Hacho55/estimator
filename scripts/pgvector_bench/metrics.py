"""Métricas del banco, puras y sin BBDD: recall frente a la verdad exacta, percentiles, la regla del ★ y la lectura del plan."""

from __future__ import annotations

import json
import math
import statistics
from collections.abc import Callable, Iterator, Sequence
from typing import Any

PGVECTOR_DEFAULT_EF = 40
# Regla del directo: el menor ef_search cuyo recall llega a min(0.99, mejor − 0.005).
RECALL_CEILING = 0.99
RECALL_TOLERANCE = 0.005
LOW_QUALITY = 0.95
# Distancias iguales hasta este margen son un empate: el orden entre ellas es arbitrario y no cuenta como fallo.
TIE_EPSILON = 1e-9


def recall_at_k(retrieved: Sequence[int], truth: Sequence[tuple[int, float]], k: int, *, epsilon: float = TIE_EPSILON) -> float:
    """|top-k devuelto ∩ verdad| / k. La verdad (id, distancia exacta) viene ordenada y con más de k filas si puede.

    Un id empatado con el k-ésimo de la verdad cuenta como acierto: con vectores repetidos, el orden entre iguales es arbitrario.
    """
    if k < 1:
        raise ValueError("k tiene que ser al menos 1")
    if len(truth) < k:
        raise ValueError(f"la verdad tiene {len(truth)} filas y hacen falta {k}")
    cutoff = truth[k - 1][1] + epsilon
    expected = {chunk_id for chunk_id, distance in truth if distance <= cutoff}
    hits = len(set(retrieved[:k]) & expected)
    return min(hits, k) / k


def truth_with_ties(top_k: Sequence[tuple[int, float]], within: Callable[[float], Sequence[tuple[int, float]]], k: int,
                    *, epsilon: float = TIE_EPSILON) -> list[tuple[int, float]]:
    """Verdad exacta con todo el grupo empatado con el k-ésimo, por grande que sea.

    ``top_k`` es el top-k exacto (ordenado); ``within(corte)`` devuelve, ordenadas, todas las filas con distancia ≤ ``corte``.
    Un ``LIMIT`` fijo por encima de k se queda corto si el empate tiene más filas que ese margen.
    """
    if len(top_k) < k:
        raise ValueError(f"la verdad tiene {len(top_k)} filas y hacen falta {k}")
    rows = list(within(top_k[k - 1][1] + epsilon))
    if len(rows) < k:
        raise RuntimeError(f"la consulta de empates devolvió {len(rows)} filas, menos que el top-{k}")
    return rows


def overlap_at_k(first: Sequence[int], second: Sequence[int], k: int) -> float:
    """Solape del top-k de dos índices: |A ∩ B| / k."""
    return len(set(first[:k]) & set(second[:k])) / k


def percentile(samples: Sequence[float], q: float) -> float:
    """Percentil con interpolación lineal (como ``numpy.percentile`` por defecto)."""
    if not samples:
        raise ValueError("sin muestras no hay percentil")
    if not 0 <= q <= 100:
        raise ValueError("el percentil va de 0 a 100")
    ordered = sorted(samples)
    position = (len(ordered) - 1) * q / 100
    low, high = math.floor(position), math.ceil(position)
    return ordered[low] + (ordered[high] - ordered[low]) * (position - low)


def latency_summary(samples: Sequence[float]) -> dict[str, float]:
    """p50, p95 y p99 sobre todas las muestras (ms), más la media y cuántas hay."""
    return {
        "p50_ms": round(percentile(samples, 50), 3),
        "p95_ms": round(percentile(samples, 95), 3),
        "p99_ms": round(percentile(samples, 99), 3),
        "mean_ms": round(statistics.fmean(samples), 3),
        "samples": len(samples),
    }


def recall_summary(values: Sequence[float], name: str) -> dict[str, float]:
    return {f"{name}_mean": round(statistics.fmean(values), 4), f"{name}_min": round(min(values), 4)}


def recommendation_labels(results: Sequence[tuple[int, float]]) -> dict[int, str]:
    """Columna de recomendación del directo: (ef_search, recall@5 medio) en orden creciente de ef_search → etiqueta.

    ★ en el menor ef_search cuyo recall llega a ``min(0.99, mejor − 0.005)``; si ninguno llega (no puede pasar: el mejor
    siempre llega), el último. Los menores: «rápido / baja calidad» por debajo de 0,95 y «bueno» si no. Los mayores:
    «rendimiento decreciente». El 40 lleva además «(default pgvector)».
    """
    if not results:
        raise ValueError("el barrido está vacío")
    efs = [ef for ef, _ in results]
    if efs != sorted(efs) or len(set(efs)) != len(efs):
        raise ValueError("los ef_search tienen que ir en orden creciente y sin repetir")
    best = max(recall for _, recall in results)
    threshold = min(RECALL_CEILING, best - RECALL_TOLERANCE)
    recommended = next((ef for ef, recall in results if recall >= threshold), results[-1][0])
    labels: dict[int, str] = {}
    for ef, recall in results:
        if ef == recommended:
            label = "★ recomendado"
        elif ef < recommended:
            label = "rápido / baja calidad" if recall < LOW_QUALITY else "bueno"
        else:
            label = "rendimiento decreciente"
        if ef == PGVECTOR_DEFAULT_EF:
            label += " (default pgvector)"
        labels[ef] = label
    return labels


def recommended_ef(labels: dict[int, str]) -> int | None:
    return next((ef for ef, label in labels.items() if label.startswith("★")), None)


INDEX_SCAN = "Index Scan"
NOT_CONCLUSIVE = "no concluyente"


def plan_is_index_scan(plan_node: Any, plan_index: Any, expected_index: str) -> bool:
    """¿El plan medido es el ``Index Scan`` del índice HNSW esperado? Si no (seq scan, otro índice o construcciones con planes
    distintos), lo medido no habla del índice."""
    return plan_node == INDEX_SCAN and plan_index == expected_index


def conclusive_labels(rows: Sequence[dict[str, Any]], expected_index: str) -> dict[int, str]:
    """Etiquetas del barrido de E3 solo con evidencia del índice: la regla del ★ corre sobre las filas cuyo plan es el
    ``Index Scan`` esperado; las demás quedan como «no concluyente». Sin ninguna fila válida, no hay ★."""
    valid = [(row["ef_search"], row["recall@5_worst"]) for row in rows if plan_is_index_scan(row["plan_node"], row["plan_index"], expected_index)]
    labels = recommendation_labels(valid) if valid else {}
    return {row["ef_search"]: labels.get(row["ef_search"], f"{NOT_CONCLUSIVE} (plan: {row['plan_node']})") for row in rows}


def _nodes(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield node
    for child in node.get("Plans", []):
        yield from _nodes(child)


def parse_plan(explain: Any, relation: str = "chunks") -> dict[str, Any]:
    """Lee la salida de ``EXPLAIN (FORMAT JSON)``: el nodo que accede a ``relation``, su índice y los buffers del plan.

    Acepta la lista que devuelve Postgres (``[{"Plan": …}]``), el dict de dentro o el texto JSON. Los buffers son los del
    nodo raíz, que acumula los de sus hijos; sin ``BUFFERS`` quedan en ``None``.
    """
    if isinstance(explain, str):
        explain = json.loads(explain)
    if isinstance(explain, list):
        explain = explain[0]
    root = explain["Plan"]
    access = next((node for node in _nodes(root) if node.get("Relation Name") == relation), None)
    return {
        "access_node": access["Node Type"] if access else None,
        "index_name": access.get("Index Name") if access else None,
        "node_types": [node["Node Type"] for node in _nodes(root)],
        "shared_hit_blocks": root.get("Shared Hit Blocks"),
        "shared_read_blocks": root.get("Shared Read Blocks"),
        "execution_time_ms": explain.get("Execution Time"),
        "planning_time_ms": explain.get("Planning Time"),
    }


def combine_builds(builds: Sequence[dict[str, Sequence[float]]]) -> dict[str, Any]:
    """Una configuración medida sobre varias construcciones del índice (HNSW no es determinista).

    Cada construcción trae ``recall5``, ``recall10`` (uno por consulta) y ``samples`` (latencias en ms). Devuelve el recall medio
    entre construcciones, el de la peor (mínimo de las medias, el conservador), el mínimo por consulta en todas ellas y los
    percentiles de latencia sobre todas las muestras juntas.
    """
    if not builds:
        raise ValueError("sin construcciones no hay nada que combinar")
    row: dict[str, Any] = {}
    for key, name in (("recall5", "recall@5"), ("recall10", "recall@10")):
        means = [statistics.fmean(build[key]) for build in builds]
        row[f"{name}_mean"] = round(statistics.fmean(means), 4)
        row[f"{name}_worst"] = round(min(means), 4)
        row[f"{name}_min"] = round(min(min(build[key]) for build in builds), 4)
    row |= latency_summary([sample for build in builds for sample in build["samples"]])
    row["builds"] = len(builds)
    return row


def family_recall(per_build: Sequence[Sequence[float]], families: Sequence[str]) -> dict[str, dict[str, float]]:
    """Recall por familia de consultas: ``per_build[b][i]`` es el recall de la consulta i en la construcción b.

    Para cada familia, la media entre construcciones de la media de sus consultas y la de la peor construcción.
    """
    if not per_build or any(len(values) != len(families) for values in per_build):
        raise ValueError("cada construcción tiene que traer un recall por consulta")
    result: dict[str, dict[str, float]] = {}
    for family in dict.fromkeys(families):
        positions = [i for i, name in enumerate(families) if name == family]
        means = [statistics.fmean(values[i] for i in positions) for values in per_build]
        result[family] = {"mean": round(statistics.fmean(means), 4), "worst": round(min(means), 4), "queries": len(positions)}
    return result
