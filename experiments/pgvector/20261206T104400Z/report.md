# Ajuste de pgvector · corrida 20261206T104400Z

- PostgreSQL: PostgreSQL 16.16 (Debian 16.16-1.pgdg12+1) · pgvector 0.8.7 · base `estimador_bench`
- Parámetros: shared_buffers=128MB, effective_cache_size=4GB, work_mem=4MB, maintenance_work_mem=64MB, max_parallel_maintenance_workers=2
- Commit: 50f00cc16d3715d57a3781ebe5cfc03d4bf59dd3 (con cambios sin confirmar) · macOS-15.7.9-arm64-arm-64bit · 10 CPU
- Corpus: 31214 chunks (historical_budget/budget_component: 1087, historical_budget/project: 127, synthetic_test/synthetic: 30000) · reales 1214 · sintéticos 30000 · consultas apartadas 0
- Embedder: openai:openrouter/openai/text-embedding-3-small · consultas: examples+synthetic:20 (30) · semilla 42
- Mediciones: 1 calentamiento + 5 por consulta · LIMIT 10 · índice forzado (enable_seqscan=off): sí
- Construcciones por índice (--repeat): 3 en E1–E4 y E6; E5 y E7, una.
- Embeddings: estimados 1281821 tokens ≈ 0.025636 USD (29530 textos fuera de la caché, tope 0.15) · reales 1281821 tokens, 0.0 USD según LiteLLM (60 llamadas, 60 sin coste)
- Verdad de fondo: SET LOCAL enable_indexscan = off · p50 87.069 ms

## E1

¿Desde qué escala compensa el índice? Sequential scan frente a HNSW al tamaño cargado.

| config | plan_node | natural_plan_node | builds | build_s | index_mb | recall@5_mean | recall@5_worst | recall@10_mean | recall@10_worst | p50_ms | p95_ms | p99_ms |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| sin índice (seq scan) | Seq Scan | Seq Scan | 1 | — | — | 1 | 1 | 1 | 1 | 84.29 | 91.452 | 100.752 |
| HNSW m=16 efc=128 · ef_search=40 | Index Scan | Seq Scan | 3 | 39.485 | 243.62 | 0.9911 | 0.9867 | 0.9889 | 0.9867 | 2.954 | 4.539 | 5.186 |

Aceleración p50 (seq scan / HNSW): 28.53×  

## E2

¿Qué ef_construction? 64, 128 y 200 con m = 16, a ef_search = 40.

| config | builds | build_s | index_mb | recall@5_mean | recall@5_worst | recall@5_min | recall@10_mean | recall@10_worst | p50_ms | p95_ms | plan_node | notices |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| m=16 efc=64 · ef_search=40 | 3 | 29.285 | 243.62 | 0.9356 | 0.9 | 0 | 0.9278 | 0.9033 | 3.396 | 5.145 | Index Scan | hnsw graph no longer fits into maintenance_work_mem after 9215 tuples / hnsw graph no longer fits into maintenance_work_mem after 9217 tuples |
| m=16 efc=128 · ef_search=40 | 3 | 38.765 | 243.62 | 0.9956 | 0.9867 | 0.6 | 0.9922 | 0.99 | 3.943 | 5.646 | Index Scan | hnsw graph no longer fits into maintenance_work_mem after 9216 tuples / hnsw graph no longer fits into maintenance_work_mem after 9217 tuples |
| m=16 efc=200 · ef_search=40 | 3 | 48.528 | 243.62 | 0.9889 | 0.9867 | 0.6 | 0.9911 | 0.99 | 3.706 | 5.234 | Index Scan | hnsw graph no longer fits into maintenance_work_mem after 9217 tuples / hnsw graph no longer fits into maintenance_work_mem after 9216 tuples / hnsw graph no longer fits into maintenance_work_mem after 9215 tuples |


## E3

¿Qué ef_search? Barrido con la regla del directo: el menor cuyo recall@5 (de la peor construcción) llega a min(0.99, mejor − 0.005).

| ef_search | builds | recall@5_mean | recall@5_worst | recall@5_min | recall@10_mean | recall@10_worst | p50_ms | p95_ms | p99_ms | plan_node | recommendation |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 10 | 3 | 0.9089 | 0.8933 | 0 | 0.8967 | 0.8767 | 2.469 | 4.034 | 5.542 | Index Scan | rápido / baja calidad |
| 20 | 3 | 0.98 | 0.98 | 0.6 | 0.9622 | 0.96 | 2.017 | 3.621 | 5.347 | Index Scan | bueno |
| 40 | 3 | 0.9867 | 0.9867 | 0.6 | 0.9867 | 0.9867 | 2.388 | 3.924 | 5.631 | Index Scan | bueno (default pgvector) |
| 80 | 3 | 1 | 1 | 1 | 0.9967 | 0.9967 | 2.81 | 4.619 | 5.612 | Index Scan | ★ recomendado |
| 120 | 3 | 1 | 1 | 1 | 0.9967 | 0.9967 | 3.67 | 5.407 | 7.618 | Index Scan | rendimiento decreciente |
| 200 | 3 | 1 | 1 | 1 | 0.9967 | 0.9967 | 4.524 | 7.478 | 10.88 | Index Scan | rendimiento decreciente |

Índice: m=16, ef_construction=128 (255451136 bytes, 43.243 s de media en 3 construcciones).  
El ★ se calcula con recall@5_worst (la media de la peor construcción), no con la media entre construcciones.  
★ ef_search = 80 · mejor recall@5 (peor construcción) = 1.0 · llega a 0,99: sí  

## E4

¿vector o halfvec? Los dos índices a la vez, cada consulta con su expresión.

| config | builds | build_s | index_mb | plan_index | recall@5_mean | recall@5_worst | recall@10_mean | recall@10_worst | p50_ms | p95_ms | p99_ms |
|---|---|---|---|---|---|---|---|---|---|---|---|
| vector · vector_cosine_ops | 3 | 42.273 | 243.62 | bench_e4_vector | 0.9911 | 0.9867 | 0.99 | 0.9867 | 2.743 | 4.833 | 14.158 |
| halfvec · halfvec_cosine_ops | 3 | 17.452 | 121.81 | bench_e4_halfvec | 0.98 | 0.98 | 0.9867 | 0.9867 | 2.002 | 4.378 | 5.162 |

Solape top-5 vector/halfvec: 0.9889 (peor construcción 0.98) · top-10: 0.9922 · tamaño halfvec / vector: 0.5  

## E5

¿Afectan maintenance_work_mem y max_parallel_maintenance_workers a la construcción? (una construcción por combinación)

| config | build_s | index_mb | notices | error |
|---|---|---|---|---|
| maintenance_work_mem=64MB · workers=0 | 103.779 | 243.62 | hnsw graph no longer fits into maintenance_work_mem after 9761 tuples | — |
| maintenance_work_mem=64MB · workers=2 | 39.33 | 243.62 | hnsw graph no longer fits into maintenance_work_mem after 9217 tuples | — |
| maintenance_work_mem=512MB · workers=0 | 37.509 | 243.62 |  | — |
| maintenance_work_mem=512MB · workers=2 | — | — |  | could not resize shared memory segment "/PostgreSQL.2679430630" to 533761472 bytes: No space left on device |

Una construcción por combinación, sea cual sea --repeat: mide el tiempo de construcción.  

## E6

¿Qué parámetros de servidor? SHOW, ratio índice / shared_buffers y buffers de una consulta (comparar dos perfiles).

| config | plan_node | plan_index | shared_hit_blocks | shared_read_blocks | execution_ms |
|---|---|---|---|---|---|
| construcción 1 · EXPLAIN ANALYZE n.º 1 | Index Scan | bench_e6_hnsw | 239 | 356 | 1.424 |
| construcción 1 · EXPLAIN ANALYZE n.º 2 | Index Scan | bench_e6_hnsw | 595 | 0 | 0.359 |
| construcción 2 · EXPLAIN ANALYZE n.º 1 | Index Scan | bench_e6_hnsw | 226 | 351 | 1.458 |
| construcción 2 · EXPLAIN ANALYZE n.º 2 | Index Scan | bench_e6_hnsw | 577 | 0 | 0.34 |
| construcción 3 · EXPLAIN ANALYZE n.º 1 | Index Scan | bench_e6_hnsw | 264 | 368 | 1.55 |
| construcción 3 · EXPLAIN ANALYZE n.º 2 | Index Scan | bench_e6_hnsw | 632 | 0 | 0.6 |

Perfil: defaults · shared_buffers=128MB, effective_cache_size=4GB, work_mem=4MB, maintenance_work_mem=64MB, max_parallel_maintenance_workers=2  
Índice / shared_buffers: 1.9033 (255451136 / 134217728 bytes)  
Latencia ef_search=40 (todas las construcciones): p50 3.752 ms · p95 5.127 ms · p99 7.851 ms  

## E7

¿Se usa el índice? <=> frente a <-> contra un índice vector_cosine_ops, con idx_scan antes y después (una construcción).

| config | plan_node | plan_index | node_types | idx_scan_before | idx_scan_after | idx_scan_delta |
|---|---|---|---|---|---|---|
| <=> · planificador libre | Seq Scan | — | Limit > Sort > Seq Scan | 0 | 0 | 0 |
| <=> · enable_seqscan=off | Index Scan | bench_e7_hnsw | Limit > Index Scan | 0 | 1 | 1 |
| <-> · planificador libre | Seq Scan | — | Limit > Sort > Seq Scan | 1 | 1 | 0 |
| <-> · enable_seqscan=off | Seq Scan | — | Limit > Sort > Seq Scan | 1 | 1 | 0 |

Índice bench_e7_hnsw (vector_cosine_ops); una sola construcción: el plan no depende del sorteo del grafo.
