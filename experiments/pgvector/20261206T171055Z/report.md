# Ajuste de pgvector · corrida 20261206T171055Z

- PostgreSQL: PostgreSQL 16.16 (Debian 16.16-1.pgdg12+1) · pgvector 0.8.7 · base `estimador_bench`
- Parámetros: shared_buffers=512MB, effective_cache_size=1536MB, work_mem=64MB, maintenance_work_mem=512MB, max_parallel_maintenance_workers=2
- Commit: 50f00cc16d3715d57a3781ebe5cfc03d4bf59dd3 (con cambios sin confirmar) · macOS-15.7.9-arm64-arm-64bit · 10 CPU
- Corpus: 101214 chunks (historical_budget/budget_component: 1087, historical_budget/project: 127, synthetic_test/synthetic: 100000) · reales 1214 · sintéticos 100000 · consultas apartadas 0
- Embedder: openai:openrouter/openai/text-embedding-3-small · consultas: examples+synthetic:20 (30) · semilla 42
- Mediciones: 1 calentamiento + 5 por consulta · LIMIT 10 · índice forzado (enable_seqscan=off): sí
- Construcciones por índice (--repeat): 3 en E1–E4 y E6; E5 y E7, una.
- Embeddings: estimados 0 tokens ≈ 0.0 USD (0 textos fuera de la caché, tope 0.01) · reales 0 tokens, 0.0 USD según LiteLLM (0 llamadas, 0 sin coste)
- Verdad de fondo: SET LOCAL enable_indexscan = off · p50 157.366 ms

## E1

¿Desde qué escala compensa el índice? Sequential scan frente a HNSW al tamaño cargado.

| config | plan_node | natural_plan_node | builds | build_s | index_mb | recall@5_mean | recall@5_worst | recall@10_mean | recall@10_worst | p50_ms | p95_ms | p99_ms |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| sin índice (seq scan) | Seq Scan | Seq Scan | 1 | — | — | 1 | 1 | 1 | 1 | 147.652 | 186.978 | 235.626 |
| HNSW m=16 efc=128 · ef_search=40 | Index Scan | Index Scan | 3 | 96.027 | 790.49 | 0.9022 | 0.8933 | 0.9044 | 0.8933 | 2.785 | 4.508 | 6.357 |

Aceleración p50 (seq scan / HNSW): 53.02×  

## E3

¿Qué ef_search? Barrido con la regla del directo: el menor cuyo recall@5 (de la peor construcción) llega a min(0.99, mejor − 0.005).

| ef_search | builds | recall@5_mean | recall@5_worst | recall@5_min | recall@10_mean | recall@10_worst | p50_ms | p95_ms | p99_ms | plan_node | recommendation |
|---|---|---|---|---|---|---|---|---|---|---|---|
| 10 | 3 | 0.8 | 0.7667 | 0 | 0.7989 | 0.7667 | 3.482 | 5.043 | 7.613 | Index Scan | rápido / baja calidad |
| 20 | 3 | 0.8822 | 0.8533 | 0 | 0.8822 | 0.85 | 3.681 | 5.474 | 6.696 | Index Scan | rápido / baja calidad |
| 40 | 3 | 0.9089 | 0.8933 | 0 | 0.9122 | 0.9033 | 3.7 | 5.48 | 6.364 | Index Scan | rápido / baja calidad (default pgvector) |
| 80 | 3 | 0.9378 | 0.92 | 0 | 0.9389 | 0.9233 | 3.77 | 5.556 | 6.878 | Index Scan | rápido / baja calidad |
| 120 | 3 | 0.9378 | 0.92 | 0 | 0.9389 | 0.9233 | 4.328 | 6.464 | 7.441 | Index Scan | rápido / baja calidad |
| 200 | 3 | 0.9511 | 0.94 | 0 | 0.9467 | 0.9333 | 5.048 | 7.334 | 8.996 | Index Scan | ★ recomendado |

Índice: m=16, ef_construction=128 (828891136 bytes, 93.78 s de media en 3 construcciones).  
El ★ se calcula con recall@5_worst (la media de la peor construcción), no con la media entre construcciones.  
★ ef_search = 200 · mejor recall@5 (peor construcción) = 0.94 · llega a 0,99: no (el plan pide probar m = 32)  

## E4

¿vector o halfvec? Los dos índices a la vez, cada consulta con su expresión.

| config | builds | build_s | index_mb | plan_index | recall@5_mean | recall@5_worst | recall@10_mean | recall@10_worst | p50_ms | p95_ms | p99_ms |
|---|---|---|---|---|---|---|---|---|---|---|---|
| vector · vector_cosine_ops | 3 | 88.812 | 790.49 | bench_e4_vector | 0.9044 | 0.9 | 0.8967 | 0.8933 | 3.505 | 4.97 | 5.522 |
| halfvec · halfvec_cosine_ops | 3 | 36.418 | 395.25 | bench_e4_halfvec | 0.9022 | 0.8933 | 0.9022 | 0.9 | 3.421 | 5.155 | 6.356 |

Solape top-5 vector/halfvec: 0.9711 (peor construcción 0.96) · top-10: 0.9656 · tamaño halfvec / vector: 0.5  

## E5

¿Afectan maintenance_work_mem y max_parallel_maintenance_workers a la construcción? (una construcción por combinación)

| config | build_s | index_mb | notices | error |
|---|---|---|---|---|
| maintenance_work_mem=64MB · workers=0 | 408.202 | 790.49 | hnsw graph no longer fits into maintenance_work_mem after 9753 tuples | — |
| maintenance_work_mem=64MB · workers=2 | 158.718 | 790.49 | hnsw graph no longer fits into maintenance_work_mem after 9215 tuples | — |
| maintenance_work_mem=512MB · workers=0 | 219.05 | 790.49 | hnsw graph no longer fits into maintenance_work_mem after 78025 tuples | — |
| maintenance_work_mem=512MB · workers=2 | 88.649 | 790.49 | hnsw graph no longer fits into maintenance_work_mem after 78037 tuples | — |

Una construcción por combinación, sea cual sea --repeat: mide el tiempo de construcción.  

## E6

¿Qué parámetros de servidor? SHOW, ratio índice / shared_buffers y buffers de una consulta (comparar dos perfiles).

| config | plan_node | plan_index | shared_hit_blocks | shared_read_blocks | execution_ms |
|---|---|---|---|---|---|
| construcción 1 · EXPLAIN ANALYZE n.º 1 | Index Scan | bench_e6_hnsw | 365 | 157 | 1.405 |
| construcción 1 · EXPLAIN ANALYZE n.º 2 | Index Scan | bench_e6_hnsw | 522 | 0 | 0.388 |
| construcción 2 · EXPLAIN ANALYZE n.º 1 | Index Scan | bench_e6_hnsw | 336 | 156 | 1.063 |
| construcción 2 · EXPLAIN ANALYZE n.º 2 | Index Scan | bench_e6_hnsw | 492 | 0 | 0.512 |
| construcción 3 · EXPLAIN ANALYZE n.º 1 | Index Scan | bench_e6_hnsw | 346 | 152 | 1.073 |
| construcción 3 · EXPLAIN ANALYZE n.º 2 | Index Scan | bench_e6_hnsw | 498 | 0 | 0.371 |

Perfil: directo · shared_buffers=512MB, effective_cache_size=1536MB, work_mem=64MB, maintenance_work_mem=512MB, max_parallel_maintenance_workers=2  
Índice / shared_buffers: 1.5439 (828891136 / 536870912 bytes)  
Latencia ef_search=40 (todas las construcciones): p50 3.798 ms · p95 5.72 ms · p99 8.592 ms
