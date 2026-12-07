# Ajuste de pgvector · corrida 20261206T175706Z

- PostgreSQL: PostgreSQL 16.16 (Debian 16.16-1.pgdg12+1) · pgvector 0.8.7 · base `estimador_bench`
- Parámetros: shared_buffers=512MB, effective_cache_size=1536MB, work_mem=64MB, maintenance_work_mem=512MB, max_parallel_maintenance_workers=2
- Commit: 50f00cc16d3715d57a3781ebe5cfc03d4bf59dd3 (con cambios sin confirmar) · macOS-15.7.9-arm64-arm-64bit · 10 CPU
- Corpus: 101214 chunks (historical_budget/budget_component: 1087, historical_budget/project: 127, synthetic_test/synthetic: 100000) · reales 1214 · sintéticos 100000 · consultas apartadas 0
- Embedder: openai:openrouter/openai/text-embedding-3-small · consultas: examples+synthetic:20 (30) · semilla 42
- Mediciones: 1 calentamiento + 5 por consulta · LIMIT 10 · índice forzado (enable_seqscan=off): sí
- Construcciones por índice (--repeat): 3 en E1–E4 y E6; E5 y E7, una.
- Embeddings: estimados 0 tokens ≈ 0.0 USD (0 textos fuera de la caché, tope 0.01) · reales 0 tokens, 0.0 USD según LiteLLM (0 llamadas, 0 sin coste)
- Verdad de fondo: SET LOCAL enable_indexscan = off · p50 141.362 ms

## E3

¿Qué ef_search? Barrido con la regla del directo: el menor cuyo recall@5 (de la peor construcción) llega a min(0.99, mejor − 0.005).

| ef_search | builds | recall@5_mean | recall@5_worst | recall@5_min | recall@10_mean | recall@10_worst | p50_ms | p95_ms | p99_ms | plan_node | plan_index | recommendation |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 10 | 3 | 0.8756 | 0.86 | 0 | 0.8856 | 0.87 | 3.711 | 5.185 | 5.824 | Index Scan | bench_e3_hnsw | rápido / baja calidad |
| 20 | 3 | 0.8933 | 0.88 | 0 | 0.8989 | 0.8767 | 3.715 | 5.322 | 5.877 | Index Scan | bench_e3_hnsw | rápido / baja calidad |
| 40 | 3 | 0.9156 | 0.8933 | 0 | 0.92 | 0.89 | 3.419 | 5.211 | 6.896 | Index Scan | bench_e3_hnsw | rápido / baja calidad (default pgvector) |
| 80 | 3 | 0.9644 | 0.9467 | 0 | 0.9589 | 0.9433 | 3.952 | 6.077 | 7.361 | Index Scan | bench_e3_hnsw | rápido / baja calidad |
| 120 | 3 | 0.9644 | 0.9467 | 0 | 0.9589 | 0.9433 | 4.436 | 6.957 | 8.801 | Index Scan | bench_e3_hnsw | rápido / baja calidad |
| 200 | 3 | 0.9778 | 0.9667 | 0 | 0.9689 | 0.9567 | 5.127 | 8.028 | 9.455 | Index Scan | bench_e3_hnsw | ★ recomendado |
| 400 | 3 | 0.9778 | 0.9667 | 0 | 0.9711 | 0.96 | 7.027 | 11.373 | 13.274 | Index Scan | bench_e3_hnsw | rendimiento decreciente |

recall@5 por familia de consultas (examples: 10, synthetic: 20); media entre construcciones y peor construcción:

| ef_search | r5_examples_mean | r5_examples_worst | r5_synthetic_mean | r5_synthetic_worst | recommendation |
|---|---|---|---|---|---|
| 10 | 0.66 | 0.62 | 0.9833 | 0.98 | rápido / baja calidad |
| 20 | 0.7133 | 0.68 | 0.9833 | 0.98 | rápido / baja calidad |
| 40 | 0.7467 | 0.68 | 1 | 1 | rápido / baja calidad (default pgvector) |
| 80 | 0.8933 | 0.84 | 1 | 1 | rápido / baja calidad |
| 120 | 0.8933 | 0.84 | 1 | 1 | rápido / baja calidad |
| 200 | 0.9333 | 0.9 | 1 | 1 | ★ recomendado |
| 400 | 0.9333 | 0.9 | 1 | 1 | rendimiento decreciente |

Índice: halfvec, m=32, ef_construction=128 (414449664 bytes, 60.77 s de media en 3 construcciones: 61.782, 60.079, 60.448 s).  
El ★ se calcula con recall@5_worst (la media de la peor construcción), no con la media entre construcciones.  
★ ef_search = 200 · mejor recall@5 (peor construcción) = 0.9667 · llega a 0,99: no
