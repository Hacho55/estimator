# Ajuste de pgvector · corrida 20261206T112819Z

- PostgreSQL: PostgreSQL 16.16 (Debian 16.16-1.pgdg12+1) · pgvector 0.8.7 · base `estimador_bench`
- Parámetros: shared_buffers=128MB, effective_cache_size=4GB, work_mem=4MB, maintenance_work_mem=64MB, max_parallel_maintenance_workers=2
- Commit: 50f00cc16d3715d57a3781ebe5cfc03d4bf59dd3 (con cambios sin confirmar) · macOS-15.7.9-arm64-arm-64bit · 10 CPU
- Corpus: 101214 chunks (historical_budget/budget_component: 1087, historical_budget/project: 127, synthetic_test/synthetic: 100000) · reales 1214 · sintéticos 100000 · consultas apartadas 0
- Embedder: openai:openrouter/openai/text-embedding-3-small · consultas: examples+synthetic:20 (30) · semilla 42
- Mediciones: 1 calentamiento + 5 por consulta · LIMIT 10 · índice forzado (enable_seqscan=off): sí
- Construcciones por índice (--repeat): 3 en E1–E4 y E6; E5 y E7, una.
- Embeddings: estimados 3039449 tokens ≈ 0.060789 USD (70000 textos fuera de la caché, tope 0.15) · reales 3039449 tokens, 0.0 USD según LiteLLM (140 llamadas, 140 sin coste)
- Verdad de fondo: SET LOCAL enable_indexscan = off · p50 121.832 ms

## E1

¿Desde qué escala compensa el índice? Sequential scan frente a HNSW al tamaño cargado.

| config | plan_node | natural_plan_node | builds | build_s | index_mb | recall@5_mean | recall@5_worst | recall@10_mean | recall@10_worst | p50_ms | p95_ms | p99_ms |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| sin índice (seq scan) | Seq Scan | Seq Scan | 1 | — | — | 1 | 1 | 1 | 1 | 123.466 | 133.131 | 161.857 |
| HNSW m=16 efc=128 · ef_search=40 | Index Scan | Index Scan | 3 | 187.177 | 790.49 | 0.9 | 0.8933 | 0.8967 | 0.8933 | 3.519 | 5.408 | 6.585 |

Aceleración p50 (seq scan / HNSW): 35.09×  

## E2

¿Qué ef_construction? 64, 128 y 200 con m = 16, a ef_search = 40.

| config | builds | build_s | index_mb | recall@5_mean | recall@5_worst | recall@5_min | recall@10_mean | recall@10_worst | p50_ms | p95_ms | plan_node | notices |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| m=16 efc=64 · ef_search=40 | 3 | 132.288 | 790.49 | 0.8978 | 0.8933 | 0 | 0.8989 | 0.8933 | 3.762 | 5.491 | Index Scan | hnsw graph no longer fits into maintenance_work_mem after 9217 tuples / hnsw graph no longer fits into maintenance_work_mem after 9216 tuples / hnsw graph no longer fits into maintenance_work_mem after 9218 tuples |
| m=16 efc=128 · ef_search=40 | 3 | 188.319 | 790.49 | 0.9333 | 0.9067 | 0 | 0.9278 | 0.8933 | 3.58 | 5.293 | Index Scan | hnsw graph no longer fits into maintenance_work_mem after 9217 tuples |
| m=16 efc=200 · ef_search=40 | 3 | 273.158 | 790.49 | 0.9467 | 0.9467 | 0.2 | 0.9511 | 0.95 | 3.48 | 5.59 | Index Scan | hnsw graph no longer fits into maintenance_work_mem after 9217 tuples / hnsw graph no longer fits into maintenance_work_mem after 9216 tuples |


## E3

¿Qué ef_search? Barrido con la regla del directo: el menor cuyo recall@5 (de la peor construcción) llega a min(0.99, mejor − 0.005).

| ef_search | builds | recall@5_mean | recall@5_worst | recall@5_min | recall@10_mean | recall@10_worst | p50_ms | p95_ms | p99_ms | plan_node | recommendation |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 10 | 3 | 0.8156 | 0.7733 | 0 | 0.8033 | 0.7633 | 2.844 | 4.806 | 5.682 | Index Scan | rápido / baja calidad |
| 20 | 3 | 0.8778 | 0.8467 | 0 | 0.8756 | 0.85 | 3.649 | 5.189 | 6.415 | Index Scan | rápido / baja calidad |
| 40 | 3 | 0.9178 | 0.9 | 0 | 0.9078 | 0.89 | 3.827 | 5.489 | 6.484 | Index Scan | rápido / baja calidad (default pgvector) |
| 80 | 3 | 0.9511 | 0.94 | 0 | 0.9456 | 0.9333 | 3.632 | 5.531 | 7.027 | Index Scan | ★ recomendado |
| 120 | 3 | 0.9511 | 0.94 | 0 | 0.9456 | 0.9333 | 4.191 | 6.3 | 7.983 | Index Scan | rendimiento decreciente |
| 200 | 3 | 0.9511 | 0.94 | 0 | 0.9489 | 0.9367 | 4.54 | 6.65 | 9.29 | Index Scan | rendimiento decreciente |

Índice: m=16, ef_construction=128 (828891136 bytes, 189.038 s de media en 3 construcciones).  
El ★ se calcula con recall@5_worst (la media de la peor construcción), no con la media entre construcciones.  
★ ef_search = 80 · mejor recall@5 (peor construcción) = 0.94 · llega a 0,99: no (el plan pide probar m = 32)  

## E4

¿vector o halfvec? Los dos índices a la vez, cada consulta con su expresión.

| config | builds | build_s | index_mb | plan_index | recall@5_mean | recall@5_worst | recall@10_mean | recall@10_worst | p50_ms | p95_ms | p99_ms |
|---|---|---|---|---|---|---|---|---|---|---|---|
| vector · vector_cosine_ops | 3 | 199.822 | 790.49 | bench_e4_vector | 0.9 | 0.8933 | 0.9089 | 0.9033 | 3.463 | 4.887 | 5.464 |
| halfvec · halfvec_cosine_ops | 3 | 114.329 | 395.25 | bench_e4_halfvec | 0.8978 | 0.8933 | 0.8933 | 0.8867 | 3.619 | 5.147 | 5.827 |

Solape top-5 vector/halfvec: 0.9667 (peor construcción 0.94) · top-10: 0.9622 · tamaño halfvec / vector: 0.5  

## E5

¿Afectan maintenance_work_mem y max_parallel_maintenance_workers a la construcción? (una construcción por combinación)

| config | build_s | index_mb | notices | error |
|---|---|---|---|---|
| maintenance_work_mem=64MB · workers=0 | 480.217 | 790.49 | hnsw graph no longer fits into maintenance_work_mem after 9754 tuples | — |
| maintenance_work_mem=64MB · workers=2 | 186.002 | 790.49 | hnsw graph no longer fits into maintenance_work_mem after 9217 tuples | — |
| maintenance_work_mem=512MB · workers=0 | 234.113 | 790.49 | hnsw graph no longer fits into maintenance_work_mem after 78032 tuples | — |
| maintenance_work_mem=512MB · workers=2 | — | — |  | could not resize shared memory segment "/PostgreSQL.3179960186" to 533761472 bytes: No space left on device |

Una construcción por combinación, sea cual sea --repeat: mide el tiempo de construcción.  

## E6

¿Qué parámetros de servidor? SHOW, ratio índice / shared_buffers y buffers de una consulta (comparar dos perfiles).

| config | plan_node | plan_index | shared_hit_blocks | shared_read_blocks | execution_ms |
|---|---|---|---|---|---|
| construcción 1 · EXPLAIN ANALYZE n.º 1 | Index Scan | bench_e6_hnsw | 126 | 345 | 1.433 |
| construcción 1 · EXPLAIN ANALYZE n.º 2 | Index Scan | bench_e6_hnsw | 471 | 0 | 0.277 |
| construcción 2 · EXPLAIN ANALYZE n.º 1 | Index Scan | bench_e6_hnsw | 135 | 398 | 1.917 |
| construcción 2 · EXPLAIN ANALYZE n.º 2 | Index Scan | bench_e6_hnsw | 533 | 0 | 0.459 |
| construcción 3 · EXPLAIN ANALYZE n.º 1 | Index Scan | bench_e6_hnsw | 141 | 461 | 1.953 |
| construcción 3 · EXPLAIN ANALYZE n.º 2 | Index Scan | bench_e6_hnsw | 602 | 0 | 0.519 |

Perfil: defaults · shared_buffers=128MB, effective_cache_size=4GB, work_mem=4MB, maintenance_work_mem=64MB, max_parallel_maintenance_workers=2  
Índice / shared_buffers: 6.1757 (828891136 / 134217728 bytes)  
Latencia ef_search=40 (todas las construcciones): p50 3.121 ms · p95 5.003 ms · p99 6.339 ms  

## E7

¿Se usa el índice? <=> frente a <-> contra un índice vector_cosine_ops, con idx_scan antes y después (una construcción).

| config | plan_node | plan_index | node_types | idx_scan_before | idx_scan_after | idx_scan_delta |
|---|---|---|---|---|---|---|
| <=> · planificador libre | Index Scan | bench_e7_hnsw | Limit > Index Scan | 0 | 1 | 1 |
| <=> · enable_seqscan=off | Index Scan | bench_e7_hnsw | Limit > Index Scan | 1 | 2 | 1 |
| <-> · planificador libre | Seq Scan | — | Limit > Gather Merge > Sort > Seq Scan | 2 | 2 | 0 |
| <-> · enable_seqscan=off | Seq Scan | — | Limit > Sort > Seq Scan | 2 | 2 | 0 |

Índice bench_e7_hnsw (vector_cosine_ops); una sola construcción: el plan no depende del sorteo del grafo.
