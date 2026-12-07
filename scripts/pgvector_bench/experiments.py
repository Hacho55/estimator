"""E1–E7 sobre la base de pruebas. Cada experimento crea sus índices y los quita al terminar: son independientes.

Las mediciones con índice corren con ``SET LOCAL enable_seqscan = off`` (``force_index``): con pocos miles de filas el
planificador puede preferir el sequential scan y entonces no se estaría midiendo el índice. Cada fila guarda además el plan
que se ejecutó, y E1 y E7 el que elige el planificador sin forzar.

HNSW no es determinista (los niveles del grafo se sortean): con ``repeat`` > 1, E1–E4 y E6 construyen el índice varias veces y
cada fila da el recall medio entre construcciones y el de la peor; la regla del ★ usa el de la peor. E5 (mide la construcción)
y E7 (mira el plan, que no depende del sorteo) construyen una vez.

En E1–E4 cada fila con índice lleva ``conclusive``: si el plan medido no es el ``Index Scan`` del índice esperado, lo medido
no habla del índice. E3 solo da ★ con filas concluyentes, y E1 no da aceleración si su fila HNSW no lo es.
"""

from __future__ import annotations

import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

import numpy as np
from sqlalchemy import Engine
from sqlalchemy.exc import DBAPIError

from scripts.pgvector_bench import database as db
from scripts.pgvector_bench.metrics import (
    PGVECTOR_DEFAULT_EF,
    RECALL_CEILING,
    combine_builds,
    conclusive_labels,
    family_recall,
    latency_summary,
    overlap_at_k,
    parse_plan,
    plan_is_index_scan,
    recall_at_k,
    recommended_ef,
    truth_with_ties,
)

K = 10  # Una consulta con LIMIT 10 da el top-5 y el top-10; el planificador no cambia entre LIMIT 5 y 10.
DEFAULT_EF_VALUES = (10, 20, 40, 80, 120, 200)
E2_EF_CONSTRUCTION = (64, 128, 200)
E5_MEMORY = ("64MB", "512MB")
E5_WORKERS = (0, 2)
ALL = ("E1", "E2", "E3", "E4", "E5", "E6", "E7")
SINGLE_BUILD = ("E5", "E7")
QUESTIONS = {
    "E1": "¿Desde qué escala compensa el índice? Sequential scan frente a HNSW al tamaño cargado.",
    "E2": "¿Qué ef_construction? 64, 128 y 200 con m = 16, a ef_search = 40.",
    "E3": "¿Qué ef_search? Barrido con la regla del directo: el menor cuyo recall@5 (de la peor construcción) llega a min(0.99, mejor − 0.005).",
    "E4": "¿vector o halfvec? Los dos índices a la vez, cada consulta con su expresión.",
    "E5": "¿Afectan maintenance_work_mem y max_parallel_maintenance_workers a la construcción? (una construcción por combinación)",
    "E6": "¿Qué parámetros de servidor? SHOW, ratio índice / shared_buffers y buffers de una consulta (comparar dos perfiles).",
    "E7": "¿Se usa el índice? <=> frente a <-> contra un índice vector_cosine_ops, con idx_scan antes y después (una construcción).",
}


@dataclass
class Query:
    label: str
    vector: np.ndarray
    family: str = "holdout"  # holdout | examples | synthetic: el recall de E3 se desglosa por familia.


@dataclass
class Bench:
    engine: Engine
    queries: list[Query]
    warmup: int = 1
    runs: int = 5
    repeat: int = 1
    ef_values: Sequence[int] = DEFAULT_EF_VALUES
    force_index: bool = True
    server_profile: str = "sin etiqueta"
    e3_index: db.IndexSpec = field(default_factory=lambda: db.IndexSpec("bench_e3_hnsw"))
    truth: list[list[tuple[int, float]]] = field(default_factory=list)

    def index_settings(self, ef_search: int) -> list[str]:
        return [*([db.FORCE_INDEX] if self.force_index else []), db.set_ef_search(ef_search)]


def ground_truth(bench: Bench) -> dict[str, Any]:
    """Verdad exacta de cada consulta: el top-``K`` de ``cosine_statement`` (``vector``) con ``enable_indexscan = off`` y,
    después, todas las filas empatadas con el k-ésimo (``truth_with_ties``): un empate cuenta como acierto, sea del tamaño que sea."""
    samples: list[float] = []
    bench.truth = []
    with bench.engine.connect() as conn:
        for query in bench.queries:
            rows, elapsed = db.ranked(conn, db.cosine_statement(query.vector, K), [db.EXACT])
            if len(rows) < K:
                raise RuntimeError(f"la verdad de «{query.label}» tiene {len(rows)} filas: el corpus es demasiado pequeño")
            def within(cutoff: float, vector: np.ndarray = query.vector) -> list[tuple[int, float]]:
                return db.ranked(conn, db.within_statement(vector, cutoff), [db.EXACT])[0]

            bench.truth.append(truth_with_ties(rows, within, K))
            samples.append(elapsed)
    depths = [len(truth) for truth in bench.truth]
    return {"depth": f"top-{K} + empates con el {K}.º", "max_depth": max(depths, default=0), "setting": db.EXACT,
            "queries": len(bench.queries), "latency": latency_summary(samples)}


def measure(bench: Bench, builder: db.StatementBuilder, settings: Sequence[str]) -> dict[str, Any]:
    """Cada consulta: calentamiento + mediciones, cada una en su transacción. Recall frente a la verdad y latencias en bruto."""
    samples: list[float] = []
    recall5: list[float] = []
    recall10: list[float] = []
    ids: list[list[int]] = []
    with bench.engine.connect() as conn:
        plan = parse_plan(db.explain(conn, builder(bench.queries[0].vector, K), settings))
        for query, truth in zip(bench.queries, bench.truth, strict=True):
            statement = builder(query.vector, K)
            rows: list[tuple[int, float]] = []
            for run in range(bench.warmup + bench.runs):
                rows, elapsed = db.ranked(conn, statement, settings)
                if run >= bench.warmup:
                    samples.append(elapsed)
            top = [chunk_id for chunk_id, _ in rows]
            ids.append(top)
            recall5.append(recall_at_k(top, truth, 5))
            recall10.append(recall_at_k(top, truth, 10))
    return {"recall5": recall5, "recall10": recall10, "samples": samples, "ids": ids,
            "plan_node": plan["access_node"], "plan_index": plan["index_name"]}


def _same(values: Sequence[Any]) -> Any:
    distinct = list(dict.fromkeys(values))
    return distinct[0] if len(distinct) == 1 else " / ".join(map(str, distinct))


def _row(config: str, built: Sequence[dict[str, Any]], measured: Sequence[dict[str, Any]], queries: Sequence[Query]) -> dict[str, Any]:
    """Fila de una configuración: combinada sobre sus construcciones, con el detalle de cada una (``per_build``)."""
    row: dict[str, Any] = {"config": config, **combine_builds(measured)}
    if built:
        row |= {"build_s": round(statistics.fmean(b["build_s"] for b in built), 3),
                "index_bytes": int(statistics.fmean(b["index_bytes"] for b in built)),
                "index_mb": round(statistics.fmean(b["index_bytes"] for b in built) / 2**20, 2),
                "notices": " | ".join(dict.fromkeys(n for b in built for n in b["notices"]))}
    row |= {"plan_node": _same([m["plan_node"] for m in measured]), "plan_index": _same([m["plan_index"] for m in measured])}
    row["per_build"] = [
        {"build": number, **({"build_s": b["build_s"], "index_bytes": b["index_bytes"]} if b else {}),
         "recall@5_mean": round(statistics.fmean(m["recall5"]), 4), "recall@10_mean": round(statistics.fmean(m["recall10"]), 4),
         **{key: value for key, value in latency_summary(m["samples"]).items() if key in ("p50_ms", "p95_ms")}}
        for number, (b, m) in enumerate(zip(list(built) or [None] * len(measured), measured, strict=True), start=1)
    ]
    row["per_query"] = [
        {"query": q.label, "recall@5": [m["recall5"][i] for m in measured], "recall@10": [m["recall10"][i] for m in measured]}
        for i, q in enumerate(queries)
    ]
    return row


def _mark(row: dict[str, Any], index_name: str) -> dict[str, Any]:
    row["conclusive"] = plan_is_index_scan(row["plan_node"], row["plan_index"], index_name)
    return row


def _builds(bench: Bench, spec: db.IndexSpec, work: Callable[[dict[str, Any]], Any], times: int | None = None) -> list[tuple[dict, Any]]:
    """Construye, mide y quita el índice ``times`` veces (por defecto ``repeat``). Devuelve (construcción, resultado) de cada vez."""
    done = []
    for _ in range(times or bench.repeat):
        built = db.build_index(bench.engine, spec)
        try:
            done.append((built, work(built)))
        finally:
            db.drop_index(bench.engine, spec.name)
    return done


def _natural_plan(bench: Bench, builder: db.StatementBuilder, ef_search: int) -> dict[str, Any]:
    with bench.engine.connect() as conn:
        return parse_plan(db.explain(conn, builder(bench.queries[0].vector, K), [db.set_ef_search(ef_search)]))


def e1_scale(bench: Bench) -> dict[str, Any]:
    seq = measure(bench, db.cosine_statement, [])
    rows = [_row("sin índice (seq scan)", [], [seq], bench.queries) | {"natural_plan_node": seq["plan_node"]}]
    done = _builds(bench, db.IndexSpec("bench_e1_hnsw"), lambda _b: (
        _natural_plan(bench, db.cosine_statement, PGVECTOR_DEFAULT_EF),
        measure(bench, db.cosine_statement, bench.index_settings(PGVECTOR_DEFAULT_EF)),
    ))
    hnsw = _mark(_row("HNSW m=16 efc=128 · ef_search=40", [b for b, _ in done], [m for _, (_, m) in done], bench.queries), "bench_e1_hnsw")
    hnsw["natural_plan_node"] = _same([natural["access_node"] for _, (natural, _) in done])
    rows.append(hnsw)
    speedup = rows[0]["p50_ms"] / rows[1]["p50_ms"] if rows[1]["p50_ms"] and hnsw["conclusive"] else None
    return {"rows": rows, "p50_speedup": None if speedup is None else round(speedup, 2)}


def e2_ef_construction(bench: Bench) -> dict[str, Any]:
    rows = []
    for efc in E2_EF_CONSTRUCTION:
        done = _builds(bench, db.IndexSpec(f"bench_e2_efc{efc}", ef_construction=efc),
                       lambda _b: measure(bench, db.cosine_statement, bench.index_settings(PGVECTOR_DEFAULT_EF)))
        rows.append(_mark(_row(f"m=16 efc={efc} · ef_search=40", [b for b, _ in done], [m for _, m in done], bench.queries)
                          | {"ef_construction": efc}, f"bench_e2_efc{efc}"))
    return {"rows": rows}


def e3_ef_search(bench: Bench) -> dict[str, Any]:
    """Barrido de ef_search sobre el índice de ``bench.e3_index`` (``--index-type``, ``--m``, ``--ef-construction``).

    Con ``halfvec`` la consulta es la de la API con el cast (``halfvec_statement``); la verdad sigue siendo la exacta en ``vector``.
    """
    spec = bench.e3_index
    builder = db.halfvec_statement if spec.kind == "halfvec" else db.cosine_statement
    done = _builds(bench, spec, lambda _b: {ef: measure(bench, builder, bench.index_settings(ef)) for ef in bench.ef_values})
    families = [query.family for query in bench.queries]
    rows = []
    for ef in bench.ef_values:
        measured = [sweep[ef] for _, sweep in done]
        row = _row(f"ef_search={ef}", [], measured, bench.queries) | {"ef_search": ef}
        by_family = family_recall([m["recall5"] for m in measured], families)
        row["recall@5_by_family"] = by_family
        for family, values in by_family.items():
            row[f"r5_{family}_mean"], row[f"r5_{family}_worst"] = values["mean"], values["worst"]
        rows.append(_mark(row, spec.name))
    # Conservador: la peor construcción, y solo con filas cuyo plan es el Index Scan del índice (si no, no hay ★).
    labels = conclusive_labels(rows, spec.name)
    for row in rows:
        row["recommendation"] = labels[row["ef_search"]]
    valid = [row["recall@5_worst"] for row in rows if row["conclusive"]]
    best = max(valid) if valid else None
    builds = [{key: built[key] for key in ("build_s", "index_bytes")} for built, _ in done]
    return {"index": {"index": spec.name, "kind": spec.kind, "m": spec.m, "ef_construction": spec.ef_construction, "builds": builds,
                      "build_s": round(statistics.fmean(b["build_s"] for b in builds), 3), "index_bytes": builds[0]["index_bytes"],
                      "index_mb": round(builds[0]["index_bytes"] / 2**20, 2)},
            "families": {family: families.count(family) for family in dict.fromkeys(families)},
            "rows": rows, "recommended_ef_search": recommended_ef(labels), "best_recall@5_worst": best,
            "reaches_0_99": best is not None and best >= RECALL_CEILING, "conclusive": bool(valid)}


def e4_vector_halfvec(bench: Bench) -> dict[str, Any]:
    vector_spec, half_spec = db.IndexSpec("bench_e4_vector"), db.IndexSpec("bench_e4_halfvec", kind="halfvec")
    built_vector, built_half, on_vector, on_half, overlaps = [], [], [], [], []
    for _ in range(bench.repeat):
        built_vector.append(db.build_index(bench.engine, vector_spec))
        try:
            built_half.append(db.build_index(bench.engine, half_spec))
            try:  # Los dos índices a la vez: cada consulta tiene que encontrar el suyo.
                settings = bench.index_settings(PGVECTOR_DEFAULT_EF)
                on_vector.append(measure(bench, db.cosine_statement, settings))
                on_half.append(measure(bench, db.halfvec_statement, settings))
            finally:
                db.drop_index(bench.engine, half_spec.name)
        finally:
            db.drop_index(bench.engine, vector_spec.name)
        pairs = list(zip(on_vector[-1]["ids"], on_half[-1]["ids"], strict=True))
        overlaps.append((statistics.fmean(overlap_at_k(a, b, 5) for a, b in pairs), statistics.fmean(overlap_at_k(a, b, 10) for a, b in pairs)))
    rows = [_mark(_row("vector · vector_cosine_ops", built_vector, on_vector, bench.queries), vector_spec.name),
            _mark(_row("halfvec · halfvec_cosine_ops", built_half, on_half, bench.queries), half_spec.name)]
    return {"rows": rows, "overlap@5_mean": round(statistics.fmean(o[0] for o in overlaps), 4),
            "overlap@5_worst": round(min(o[0] for o in overlaps), 4), "overlap@10_mean": round(statistics.fmean(o[1] for o in overlaps), 4),
            "halfvec_size_ratio": round(rows[1]["index_bytes"] / rows[0]["index_bytes"], 3),
            "conclusive": all(row["conclusive"] for row in rows)}


def e5_build_params(bench: Bench) -> dict[str, Any]:
    rows = []
    for memory in E5_MEMORY:
        for workers in E5_WORKERS:
            settings = [db.set_session("maintenance_work_mem", memory), db.set_session("max_parallel_maintenance_workers", workers)]
            spec = db.IndexSpec(f"bench_e5_{memory.lower()}_w{workers}")
            row: dict[str, Any] = {"config": f"maintenance_work_mem={memory} · workers={workers}",
                                   "maintenance_work_mem": memory, "max_parallel_maintenance_workers": workers}
            try:
                built = db.build_index(bench.engine, spec, settings)
                row |= {"build_s": built["build_s"], "index_bytes": built["index_bytes"],
                        "index_mb": round(built["index_bytes"] / 2**20, 2), "notices": " | ".join(built["notices"]), "error": None}
            except DBAPIError as exc:  # Sin shm_size, una construcción en paralelo puede quedarse sin memoria compartida.
                row |= {"build_s": None, "index_bytes": None, "index_mb": None, "notices": "",
                        "error": str(exc.orig).splitlines()[0] if exc.orig else type(exc).__name__}
            finally:
                db.drop_index(bench.engine, spec.name)
            rows.append(row)
    return {"rows": rows}


def e6_server(bench: Bench, environment: dict[str, Any]) -> dict[str, Any]:
    shared_buffers = environment["shared_buffers_bytes"]
    settings = bench.index_settings(PGVECTOR_DEFAULT_EF)

    def probe(_built: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
        plans = []
        with bench.engine.connect() as conn:
            for attempt in (1, 2):
                plan = parse_plan(db.explain(conn, db.cosine_statement(bench.queries[0].vector, K), settings, analyze=True))
                plans.append({"plan_node": plan["access_node"], "plan_index": plan["index_name"], "shared_hit_blocks": plan["shared_hit_blocks"],
                              "shared_read_blocks": plan["shared_read_blocks"], "execution_ms": plan["execution_time_ms"]})
        return plans, measure(bench, db.cosine_statement, settings)

    done = _builds(bench, db.IndexSpec("bench_e6_hnsw"), probe)
    rows = [{"config": f"construcción {number} · EXPLAIN ANALYZE n.º {attempt}", **plan}
            for number, (_, (plans, _m)) in enumerate(done, start=1) for attempt, plan in enumerate(plans, start=1)]
    index_bytes = int(statistics.fmean(built["index_bytes"] for built, _ in done))
    pooled = latency_summary([sample for _, (_p, measured) in done for sample in measured["samples"]])
    return {
        "server_profile": bench.server_profile, "server_settings": environment["server_settings"],
        "index_bytes": index_bytes, "shared_buffers_bytes": shared_buffers, "index_to_shared_buffers": round(index_bytes / shared_buffers, 4),
        "rows": rows, "latency": pooled,
    }


def e7_operator(bench: Bench) -> dict[str, Any]:
    spec = db.IndexSpec("bench_e7_hnsw")

    def check(_built: dict[str, Any]) -> list[dict[str, Any]]:
        rows = []
        with bench.engine.connect() as conn:
            for operator, builder in (("<=>", db.cosine_statement), ("<->", db.l2_statement)):
                for forced in (False, True):
                    settings = [*([db.FORCE_INDEX] if forced else []), db.set_ef_search(PGVECTOR_DEFAULT_EF)]
                    before = db.index_scans(conn, spec.name)
                    plan = parse_plan(db.explain(conn, builder(bench.queries[0].vector, K), settings, analyze=True))
                    db.flush_stats(conn)
                    after = db.index_scans(conn, spec.name)
                    rows.append({"config": f"{operator} · {'enable_seqscan=off' if forced else 'planificador libre'}", "operator": operator,
                                 "forced_index": forced, "plan_node": plan["access_node"], "plan_index": plan["index_name"],
                                 "node_types": " > ".join(plan["node_types"]), "idx_scan_before": before, "idx_scan_after": after,
                                 "idx_scan_delta": None if before is None or after is None else after - before})
        return rows

    ((_, rows),) = _builds(bench, spec, check, times=1)
    return {"index": spec.name, "operator_class": "vector_cosine_ops", "rows": rows}


def run(bench: Bench, selected: Sequence[str], environment: dict[str, Any], log: Callable[[str], None] = print) -> dict[str, Any]:
    """Corre los experimentos pedidos. Si uno falla (p. ej. sin memoria compartida), lo registra, limpia sus índices y sigue."""
    steps: dict[str, Callable[[], dict[str, Any]]] = {
        "E1": lambda: e1_scale(bench), "E2": lambda: e2_ef_construction(bench), "E3": lambda: e3_ef_search(bench),
        "E4": lambda: e4_vector_halfvec(bench), "E5": lambda: e5_build_params(bench), "E6": lambda: e6_server(bench, environment),
        "E7": lambda: e7_operator(bench),
    }
    results: dict[str, Any] = {}
    for name in selected:
        log(f"· {name}: {QUESTIONS[name]}")
        builds = 1 if name in SINGLE_BUILD else bench.repeat
        try:
            result = steps[name]()
        except DBAPIError as exc:
            with bench.engine.begin() as conn:
                db.drop_vector_indexes(conn)
            message = str(exc.orig).splitlines()[0] if exc.orig else type(exc).__name__
            log(f"  {name} falló: {message}")
            result = {"rows": [], "error": message}
        results[name] = {"question": QUESTIONS[name], "builds_per_config": builds, **result}
    return results
