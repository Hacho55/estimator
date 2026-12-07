# Ajuste de pgvector · corrida 20261206T101452Z

- PostgreSQL: PostgreSQL 16.16 (Debian 16.16-1.pgdg12+1) · pgvector 0.8.7 · base `estimador_bench`
- Parámetros: shared_buffers=128MB, effective_cache_size=4GB, work_mem=4MB, maintenance_work_mem=64MB, max_parallel_maintenance_workers=2
- Commit: 50f00cc16d3715d57a3781ebe5cfc03d4bf59dd3 (con cambios sin confirmar) · macOS-15.7.9-arm64-arm-64bit · 10 CPU
- Corpus: 1184 chunks (historical_budget/budget_component: 1058, historical_budget/project: 126) · reales 1184 · sintéticos 0 · consultas apartadas 30
- Embedder: none · consultas: holdout:30 (30) · semilla 42
- Mediciones: 1 calentamiento + 5 por consulta · LIMIT 10 · índice forzado (enable_seqscan=off): sí
- Verdad de fondo: SET LOCAL enable_indexscan = off · p50 3.391 ms

## E1

¿Desde qué escala compensa el índice? Sequential scan frente a HNSW al tamaño cargado.

| config | plan_node | natural_plan_node | build_s | index_mb | recall@5_mean | recall@10_mean | p50_ms | p95_ms | p99_ms |
|---|---|---|---|---|---|---|---|---|---|
| sin índice (seq scan) | Seq Scan | Seq Scan | — | — | 1 | 1 | 4.908 | 7.488 | 10.673 |
| HNSW m=16 efc=128 · ef_search=40 | Index Scan | Seq Scan | 0.419 | 9.01 | 1 | 0.9967 | 2.646 | 3.854 | 4.702 |

Aceleración p50 (seq scan / HNSW): 1.85×  

## E2

¿Qué ef_construction? 64, 128 y 200 con m = 16, a ef_search = 40.

| config | build_s | index_mb | recall@5_mean | recall@5_min | recall@10_mean | recall@10_min | p50_ms | p95_ms | plan_node |
|---|---|---|---|---|---|---|---|---|---|
| m=16 efc=64 · ef_search=40 | 0.299 | 9.01 | 1 | 1 | 0.9967 | 0.9 | 2.687 | 4.262 | Index Scan |
| m=16 efc=128 · ef_search=40 | 0.433 | 9.01 | 1 | 1 | 0.9967 | 0.9 | 2.96 | 4.223 | Index Scan |
| m=16 efc=200 · ef_search=40 | 0.504 | 9.01 | 1 | 1 | 1 | 1 | 2.788 | 3.996 | Index Scan |


## E3

¿Qué ef_search? Barrido con la regla del directo: el menor cuyo recall@5 llega a min(0.99, mejor − 0.005).

| ef_search | recall@5_mean | recall@5_min | recall@10_mean | recall@10_min | p50_ms | p95_ms | p99_ms | plan_node | recommendation |
|---|---|---|---|---|---|---|---|---|---|
| 10 | 0.9533 | 0 | 0.9533 | 0.3 | 3.253 | 4.91 | 5.791 | Index Scan | bueno |
| 20 | 1 | 1 | 0.9967 | 0.9 | 3.306 | 4.687 | 5.407 | Index Scan | ★ recomendado |
| 40 | 1 | 1 | 0.9967 | 0.9 | 3.201 | 5.037 | 6.032 | Index Scan | rendimiento decreciente (default pgvector) |
| 80 | 1 | 1 | 1 | 1 | 3.227 | 4.854 | 6.634 | Index Scan | rendimiento decreciente |
| 120 | 1 | 1 | 1 | 1 | 3.301 | 5.109 | 5.903 | Index Scan | rendimiento decreciente |
| 200 | 1 | 1 | 1 | 1 | 3.504 | 5.37 | 6.543 | Index Scan | rendimiento decreciente |

Índice: m=16, ef_construction=128 (9445376 bytes, 0.429 s).  
★ ef_search = 20 · mejor recall@5 = 1.0 · llega a 0,99: sí  

## E4

¿vector o halfvec? Los dos índices a la vez, cada consulta con su expresión.

| config | build_s | index_mb | plan_index | recall@5_mean | recall@5_min | recall@10_mean | p50_ms | p95_ms | p99_ms |
|---|---|---|---|---|---|---|---|---|---|
| vector · vector_cosine_ops | 0.434 | 9.01 | bench_e4_vector | 1 | 1 | 0.9967 | 2.439 | 3.758 | 4.218 |
| halfvec · halfvec_cosine_ops | 0.26 | 4.51 | bench_e4_halfvec | 1 | 1 | 0.9967 | 2.588 | 4.44 | 4.843 |

Solape top-5 vector/halfvec: 1.0 · top-10: 1.0 · tamaño halfvec / vector: 0.5  

## E5

¿Afectan maintenance_work_mem y max_parallel_maintenance_workers a la construcción?

| config | build_s | index_mb | notices | error |
|---|---|---|---|---|
| maintenance_work_mem=64MB · workers=0 | 0.459 | 9.01 |  | — |
| maintenance_work_mem=64MB · workers=2 | 0.456 | 9.01 |  | — |
| maintenance_work_mem=512MB · workers=0 | 0.455 | 9.01 |  | — |
| maintenance_work_mem=512MB · workers=2 | 0.467 | 9.01 |  | — |


## E6

¿Qué parámetros de servidor? SHOW, ratio índice / shared_buffers y buffers de una consulta (comparar dos perfiles).

| config | plan_node | plan_index | shared_hit_blocks | shared_read_blocks | execution_ms |
|---|---|---|---|---|---|
| EXPLAIN ANALYZE n.º 1 | Index Scan | bench_e6_hnsw | 446 | 0 | 0.379 |
| EXPLAIN ANALYZE n.º 2 | Index Scan | bench_e6_hnsw | 446 | 0 | 0.359 |

Perfil: defaults · shared_buffers=128MB, effective_cache_size=4GB, work_mem=4MB, maintenance_work_mem=64MB, max_parallel_maintenance_workers=2  
Índice / shared_buffers: 0.0704 (9445376 / 134217728 bytes)  
Latencia ef_search=40: p50 2.595 ms · p95 4.062 ms · p99 4.745 ms  

## E7

¿Se usa el índice? <=> frente a <-> contra un índice vector_cosine_ops, con idx_scan antes y después.

| config | plan_node | plan_index | node_types | idx_scan_before | idx_scan_after | idx_scan_delta |
|---|---|---|---|---|---|---|
| <=> · planificador libre | Seq Scan | — | Limit > Sort > Seq Scan | 0 | 0 | 0 |
| <=> · enable_seqscan=off | Index Scan | bench_e7_hnsw | Limit > Index Scan | 0 | 1 | 1 |
| <-> · planificador libre | Seq Scan | — | Limit > Sort > Seq Scan | 1 | 1 | 0 |
| <-> · enable_seqscan=off | Seq Scan | — | Limit > Sort > Seq Scan | 1 | 1 | 0 |

Índice bench_e7_hnsw (vector_cosine_ops).
