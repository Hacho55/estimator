"""Registro de una corrida: ``results.json`` (todo), un CSV por experimento y ``report.md`` con las mismas tablas que se imprimen."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

COLUMNS: dict[str, tuple[str, ...]] = {
    "E1": ("config", "plan_node", "natural_plan_node", "conclusive", "builds", "build_s", "index_mb", "recall@5_mean", "recall@5_worst",
           "recall@10_mean", "recall@10_worst", "p50_ms", "p95_ms", "p99_ms"),
    "E2": ("config", "builds", "build_s", "index_mb", "recall@5_mean", "recall@5_worst", "recall@5_min", "recall@10_mean", "recall@10_worst",
           "p50_ms", "p95_ms", "plan_node", "conclusive", "notices"),
    "E3": ("ef_search", "builds", "recall@5_mean", "recall@5_worst", "recall@5_min", "recall@10_mean", "recall@10_worst", "p50_ms", "p95_ms",
           "p99_ms", "plan_node", "plan_index", "conclusive", "recommendation"),
    "E4": ("config", "builds", "build_s", "index_mb", "plan_index", "conclusive", "recall@5_mean", "recall@5_worst", "recall@10_mean",
           "recall@10_worst", "p50_ms", "p95_ms", "p99_ms"),
    "E5": ("config", "build_s", "index_mb", "notices", "error"),
    "E6": ("config", "plan_node", "plan_index", "shared_hit_blocks", "shared_read_blocks", "execution_ms"),
    "E7": ("config", "plan_node", "plan_index", "node_types", "idx_scan_before", "idx_scan_after", "idx_scan_delta"),
}


def _cell(value: Any) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.4f}".rstrip("0").rstrip(".") if abs(value) < 1000 else f"{value:.0f}"
    return str(value).replace("|", "/")


def table(rows: list[dict[str, Any]], columns: tuple[str, ...]) -> str:
    lines = ["| " + " | ".join(columns) + " |", "|" + "---|" * len(columns)]
    lines += ["| " + " | ".join(_cell(row.get(column)) for column in columns) + " |" for row in rows]
    return "\n".join(lines)


def _notes(name: str, result: dict[str, Any]) -> list[str]:
    if result.get("error"):
        return [f"**Falló:** {result['error']}"]
    if name == "E1":
        if result["p50_speedup"] is None:
            return ["Aceleración p50: no concluyente (el plan medido no es el Index Scan del índice)."]
        return [f"Aceleración p50 (seq scan / HNSW): {result['p50_speedup']}×"]
    if name == "E3":
        index = result["index"]
        if result.get("recommended_ef_search") is None:
            return ["**Sin ★:** ninguna fila del barrido se midió con el Index Scan del índice; no hay recomendación."]
        return [f"Índice: {index.get('kind', 'vector')}, m={index['m']}, ef_construction={index['ef_construction']} ({index['index_bytes']} bytes,"
                f" {index['build_s']} s de media en {len(index['builds'])} construcciones: "
                f"{', '.join(str(b['build_s']) for b in index['builds'])} s).",
                "El ★ se calcula con recall@5_worst (la media de la peor construcción), no con la media entre construcciones.",
                f"★ ef_search = {result['recommended_ef_search']} · mejor recall@5 (peor construcción) = {result['best_recall@5_worst']} · "
                f"llega a 0,99: {'sí' if result['reaches_0_99'] else ('no (el plan pide probar m = 32)' if index['m'] < 32 else 'no')}"]
    if name == "E4":
        return [f"Solape top-5 vector/halfvec: {result['overlap@5_mean']} (peor construcción {result['overlap@5_worst']}) · "
                f"top-10: {result['overlap@10_mean']} · "
                f"tamaño halfvec / vector: {result['halfvec_size_ratio']}"]
    if name == "E5":
        return ["Una construcción por combinación, sea cual sea --repeat: mide el tiempo de construcción."]
    if name == "E6":
        settings = ", ".join(f"{key}={value}" for key, value in result["server_settings"].items())
        latency = result["latency"]
        return [f"Perfil: {result['server_profile']} · {settings}",
                f"Índice / shared_buffers: {result['index_to_shared_buffers']} ({result['index_bytes']} / {result['shared_buffers_bytes']} bytes)",
                f"Latencia ef_search=40 (todas las construcciones): p50 {latency['p50_ms']} ms"
                f" · p95 {latency['p95_ms']} ms · p99 {latency['p99_ms']} ms"]
    if name == "E7":
        return [f"Índice {result['index']} ({result['operator_class']}); una sola construcción: el plan no depende del sorteo del grafo."]
    return []


def _spend(results: dict[str, Any]) -> list[str]:
    spend = results.get("embedding_spend")
    if not spend:
        return []
    estimate, actual = spend["estimate"], spend["actual"]
    price = estimate.get("estimated_price_usd_per_mtok", estimate.get("price_usd_per_mtok"))
    lines = [f"- Embeddings: estimados {estimate['missing_tokens']} tokens ≈ {estimate['estimated_cost_usd']} USD a un precio estimado de "
             f"{price} USD/M ({estimate['missing_texts']} textos fuera de la caché, tope {estimate['max_spend_usd']}) · "
             f"reales {actual['api_tokens']} tokens, {actual['known_cost_usd']} USD según LiteLLM ({actual['api_calls']} llamadas, "
             f"{actual['calls_without_cost']} sin coste)"]
    if actual.get("cap_exceeded"):
        lines.append(f"- **TOPE DE GASTO SUPERADO** ({actual['max_spend_usd']} USD): gasto real o estimado por encima.")
    return lines


def _run_notes(results: dict[str, Any]) -> list[str]:
    lines = []
    if profile := results.get("server_profile"):
        lines.append(f"- Perfil del servidor: {profile['label']} ({'comprobado contra SHOW' if profile['validated'] else 'sin validar'})")
    if results.get("real_copy_purged") is not None:
        lines.append(f"- Copia real borrada de la base de pruebas al terminar: {'sí' if results['real_copy_purged'] else 'NO'}")
    if results.get("failed_experiments"):
        lines.append(f"- **Fallaron:** {', '.join(results['failed_experiments'])}")
    if results.get("e5_failed_combinations"):
        lines.append(f"- E5: {results['e5_failed_combinations']} combinaciones fallidas (registradas; fallo parcial conocido)")
    return lines


def summary(results: dict[str, Any]) -> str:
    """Texto legible de la corrida: cabecera con el entorno y una tabla por experimento."""
    env, corpus = results["environment"], results["corpus"]
    composition = ", ".join(f"{row['document_type']}/{row['chunk_type']}: {row['chunks']}" for row in corpus["by_type"])
    lines = [f"# Ajuste de pgvector · corrida {results['run_id']}", ""]
    if results.get("warning"):
        lines += [f"> **{results['warning']}**", ""]
    lines += [
        f"- PostgreSQL: {env['postgres_version'].split(' on ')[0]} · pgvector {env['pgvector_version']} · base `{env['database']}`",
        f"- Parámetros: {', '.join(f'{k}={v}' for k, v in env['server_settings'].items())}",
        f"- Commit: {env['git_commit']}{' (con cambios sin confirmar)' if env['git_dirty'] else ''} · {env['platform']} · {env['cpu_count']} CPU",
        f"- Corpus: {corpus['chunks']} chunks ({composition}) · reales {corpus['real']} · sintéticos {corpus['synthetic']}"
        f" · consultas apartadas {corpus['held_out']}",
        f"- Embedder: {results['embedder']} · consultas: {results['queries']['spec']} ({results['queries']['count']}) · semilla {results['seed']}",
        f"- Mediciones: {results['measurement']['warmup']} calentamiento + {results['measurement']['runs']} por consulta · LIMIT "
        f"{results['measurement']['k']} · índice forzado (enable_seqscan=off): {'sí' if results['measurement']['force_index'] else 'no'}",
        f"- Construcciones por índice (--repeat): {results['measurement'].get('repeat', 1)} en E1–E4 y E6; E5 y E7, una.",
        *_spend(results),
        *_run_notes(results),
        f"- Verdad de fondo: {results['ground_truth']['setting']} · p50 {results['ground_truth']['latency']['p50_ms']} ms",
        "",
    ]
    for name, result in results["experiments"].items():
        lines += [f"## {name}", "", result["question"], "", table(result["rows"], COLUMNS[name]), ""]
        if name == "E3" and result.get("families"):
            columns = ("ef_search", *(f"r5_{family}_{kind}" for family in result["families"] for kind in ("mean", "worst")), "recommendation")
            counts = ", ".join(f"{family}: {count}" for family, count in result["families"].items())
            lines += [f"recall@5 por familia de consultas ({counts}); media entre construcciones y peor construcción:", "",
                      table(result["rows"], columns), ""]
        lines += [f"{note}  " for note in _notes(name, result)]
        lines.append("")
    return "\n".join(lines).rstrip() + "\n"


def _strip(value: Any) -> Any:
    if isinstance(value, dict):
        return {key: _strip(item) for key, item in value.items() if not key.startswith("_")}
    if isinstance(value, list):
        return [_strip(item) for item in value]
    return value


def write(results: dict[str, Any], folder: Path) -> dict[str, Path]:
    """Escribe la carpeta de la corrida. Devuelve las rutas escritas."""
    folder.mkdir(parents=True, exist_ok=False)
    clean = _strip(results)
    paths = {"results": folder / "results.json", "report": folder / "report.md"}
    paths["results"].write_text(json.dumps(clean, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    paths["report"].write_text(summary(clean), encoding="utf-8")
    for name, result in clean["experiments"].items():
        rows = [{key: value for key, value in row.items() if not isinstance(value, (list, dict))} for row in result["rows"]]
        fields = list(dict.fromkeys(key for row in rows for key in row))
        path = folder / f"{name}.csv"
        with path.open("w", encoding="utf-8", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        paths[name] = path
    return paths
