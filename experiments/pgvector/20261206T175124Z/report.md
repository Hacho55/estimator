# Ajuste de pgvector · corrida 20261206T175124Z

- PostgreSQL: PostgreSQL 16.16 (Debian 16.16-1.pgdg12+1) · pgvector 0.8.7 · base `estimador_bench`
- Parámetros: shared_buffers=512MB, effective_cache_size=1536MB, work_mem=64MB, maintenance_work_mem=512MB, max_parallel_maintenance_workers=2
- Commit: 50f00cc16d3715d57a3781ebe5cfc03d4bf59dd3 (con cambios sin confirmar) · macOS-15.7.9-arm64-arm-64bit · 10 CPU
- Corpus: 101214 chunks (historical_budget/budget_component: 1087, historical_budget/project: 127, synthetic_test/synthetic: 100000) · reales 1214 · sintéticos 100000 · consultas apartadas 0
- Embedder: openai:openrouter/openai/text-embedding-3-small · consultas: examples+synthetic:20 (30) · semilla 42
- Mediciones: 1 calentamiento + 5 por consulta · LIMIT 10 · índice forzado (enable_seqscan=off): sí
- Construcciones por índice (--repeat): 3 en E1–E4 y E6; E5 y E7, una.
- Embeddings: estimados 0 tokens ≈ 0.0 USD (0 textos fuera de la caché, tope 0.01) · reales 0 tokens, 0.0 USD según LiteLLM (0 llamadas, 0 sin coste)
- Verdad de fondo: SET LOCAL enable_indexscan = off · p50 140.063 ms

## E3

¿Qué ef_search? Barrido con la regla del directo: el menor cuyo recall@5 (de la peor construcción) llega a min(0.99, mejor − 0.005).

| ef_search | builds | recall@5_mean | recall@5_worst | recall@5_min | recall@10_mean | recall@10_worst | p50_ms | p95_ms | p99_ms | plan_node | plan_index | recommendation |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 10 | 3 | 0.7978 | 0.7733 | 0 | 0.8033 | 0.7767 | 3.38 | 5.095 | 6.672 | Index Scan | bench_e3_hnsw | rápido / baja calidad |
| 20 | 3 | 0.8733 | 0.86 | 0 | 0.8756 | 0.8633 | 3.513 | 5.194 | 6.366 | Index Scan | bench_e3_hnsw | rápido / baja calidad |
| 40 | 3 | 0.9067 | 0.9 | 0 | 0.9056 | 0.8867 | 3.374 | 5.343 | 6.534 | Index Scan | bench_e3_hnsw | rápido / baja calidad (default pgvector) |
| 80 | 3 | 0.9356 | 0.92 | 0 | 0.93 | 0.9167 | 3.953 | 5.539 | 6.215 | Index Scan | bench_e3_hnsw | rápido / baja calidad |
| 120 | 3 | 0.9356 | 0.92 | 0 | 0.93 | 0.9167 | 3.491 | 5.407 | 6.673 | Index Scan | bench_e3_hnsw | rápido / baja calidad |
| 200 | 3 | 0.9489 | 0.94 | 0 | 0.9389 | 0.93 | 4.644 | 7.062 | 8.696 | Index Scan | bench_e3_hnsw | ★ recomendado |
| 400 | 3 | 0.9489 | 0.94 | 0 | 0.9422 | 0.9333 | 5.915 | 9.249 | 11.199 | Index Scan | bench_e3_hnsw | rendimiento decreciente |

recall@5 por familia de consultas (examples: 10, synthetic: 20); media entre construcciones y peor construcción:

| ef_search | r5_examples_mean | r5_examples_worst | r5_synthetic_mean | r5_synthetic_worst | recommendation |
|---|---|---|---|---|---|
| 10 | 0.5067 | 0.42 | 0.9433 | 0.92 | rápido / baja calidad |
| 20 | 0.6867 | 0.66 | 0.9667 | 0.96 | rápido / baja calidad |
| 40 | 0.72 | 0.7 | 1 | 1 | rápido / baja calidad (default pgvector) |
| 80 | 0.8067 | 0.76 | 1 | 1 | rápido / baja calidad |
| 120 | 0.8067 | 0.76 | 1 | 1 | rápido / baja calidad |
| 200 | 0.8467 | 0.82 | 1 | 1 | ★ recomendado |
| 400 | 0.8467 | 0.82 | 1 | 1 | rendimiento decreciente |

Índice: halfvec, m=16, ef_construction=128 (414449664 bytes, 35.684 s de media en 3 construcciones: 35.635, 35.689, 35.729 s).  
El ★ se calcula con recall@5_worst (la media de la peor construcción), no con la media entre construcciones.  
★ ef_search = 200 · mejor recall@5 (peor construcción) = 0.94 · llega a 0,99: no (el plan pide probar m = 32)
