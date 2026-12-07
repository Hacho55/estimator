# Ajuste de pgvector · corrida 20261206T175351Z

- PostgreSQL: PostgreSQL 16.16 (Debian 16.16-1.pgdg12+1) · pgvector 0.8.7 · base `estimador_bench`
- Parámetros: shared_buffers=512MB, effective_cache_size=1536MB, work_mem=64MB, maintenance_work_mem=512MB, max_parallel_maintenance_workers=2
- Commit: 50f00cc16d3715d57a3781ebe5cfc03d4bf59dd3 (con cambios sin confirmar) · macOS-15.7.9-arm64-arm-64bit · 10 CPU
- Corpus: 101214 chunks (historical_budget/budget_component: 1087, historical_budget/project: 127, synthetic_test/synthetic: 100000) · reales 1214 · sintéticos 100000 · consultas apartadas 0
- Embedder: openai:openrouter/openai/text-embedding-3-small · consultas: examples+synthetic:20 (30) · semilla 42
- Mediciones: 1 calentamiento + 5 por consulta · LIMIT 10 · índice forzado (enable_seqscan=off): sí
- Construcciones por índice (--repeat): 3 en E1–E4 y E6; E5 y E7, una.
- Embeddings: estimados 0 tokens ≈ 0.0 USD (0 textos fuera de la caché, tope 0.01) · reales 0 tokens, 0.0 USD según LiteLLM (0 llamadas, 0 sin coste)
- Verdad de fondo: SET LOCAL enable_indexscan = off · p50 170.671 ms

## E3

¿Qué ef_search? Barrido con la regla del directo: el menor cuyo recall@5 (de la peor construcción) llega a min(0.99, mejor − 0.005).

| ef_search | builds | recall@5_mean | recall@5_worst | recall@5_min | recall@10_mean | recall@10_worst | p50_ms | p95_ms | p99_ms | plan_node | plan_index | recommendation |
|---|---|---|---|---|---|---|---|---|---|---|---|---|
| 10 | 3 | 0.7978 | 0.7533 | 0 | 0.7989 | 0.7433 | 3.33 | 4.8 | 6.278 | Index Scan | bench_e3_hnsw | rápido / baja calidad |
| 20 | 3 | 0.9067 | 0.8733 | 0 | 0.8989 | 0.87 | 3.508 | 5.146 | 6.071 | Index Scan | bench_e3_hnsw | rápido / baja calidad |
| 40 | 3 | 0.9578 | 0.9467 | 0.2 | 0.9456 | 0.9333 | 3.739 | 5.078 | 5.923 | Index Scan | bench_e3_hnsw | rápido / baja calidad (default pgvector) |
| 80 | 3 | 0.9933 | 0.98 | 0.4 | 0.9856 | 0.9767 | 4.14 | 5.746 | 6.739 | Index Scan | bench_e3_hnsw | bueno |
| 120 | 3 | 1 | 1 | 1 | 0.9889 | 0.9867 | 4.058 | 5.85 | 8.754 | Index Scan | bench_e3_hnsw | ★ recomendado |
| 200 | 3 | 1 | 1 | 1 | 0.9922 | 0.99 | 4.567 | 6.532 | 8.104 | Index Scan | bench_e3_hnsw | rendimiento decreciente |
| 400 | 3 | 1 | 1 | 1 | 0.9933 | 0.9933 | 5.708 | 8.19 | 9.392 | Index Scan | bench_e3_hnsw | rendimiento decreciente |

recall@5 por familia de consultas (examples: 10, synthetic: 20); media entre construcciones y peor construcción:

| ef_search | r5_examples_mean | r5_examples_worst | r5_synthetic_mean | r5_synthetic_worst | recommendation |
|---|---|---|---|---|---|
| 10 | 0.5467 | 0.42 | 0.9233 | 0.92 | rápido / baja calidad |
| 20 | 0.7933 | 0.7 | 0.9633 | 0.96 | rápido / baja calidad |
| 40 | 0.8733 | 0.84 | 1 | 1 | rápido / baja calidad (default pgvector) |
| 80 | 0.98 | 0.94 | 1 | 1 | bueno |
| 120 | 1 | 1 | 1 | 1 | ★ recomendado |
| 200 | 1 | 1 | 1 | 1 | rendimiento decreciente |
| 400 | 1 | 1 | 1 | 1 | rendimiento decreciente |

Índice: halfvec, m=16, ef_construction=200 (414449664 bytes, 51.835 s de media en 3 construcciones: 57.056, 49.116, 49.333 s).  
El ★ se calcula con recall@5_worst (la media de la peor construcción), no con la media entre construcciones.  
★ ef_search = 120 · mejor recall@5 (peor construcción) = 1.0 · llega a 0,99: sí
