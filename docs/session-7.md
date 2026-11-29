# Sesión 7 · registro rápido

Qué se construyó, dónde está y dónde tocar. Plan y razonamiento: [`plan-session-7.md`](plan-session-7.md). Decisiones: [ADR 0008](decisions/0008-capas.md)
(capas) y [ADR 0009](decisions/0009-troceado-y-embeddings.md) (troceado y embeddings). Resultados: [`experiments-session-7.md`](experiments-session-7.md).

## En una frase

El corpus limpio se convierte en chunks y vectores comparables, con cada decisión medida; todavía no se persiste ni se conecta con `/sessions`.

## Recorrido

```
Document (JSONL) ─▶ build_sources ─▶ Chunker ─▶ ChunkingResult ─▶ Embedder ─▶ EmbeddingRun
                    cabecera única    por tipo   coste, fallos     caché por huella   vectores + identidad
                                                                     │ llm_client.embed_many (inyectado, sin trazas)
evaluación:  corpus local ─▶ BM25 o vector ─▶ acierto a contexto fijo ─▶ línea base ─▶ aviso de retroceso
```

## Mapa de piezas

| Pregunta | Dónde mirar |
|---|---|
| ¿Quién puede importar a quién? | `tests/test_layers.py`, `docs/architecture.md` |
| ¿Cómo se prepara el texto y la cabecera? | `app/rag/chunking/source.py` |
| ¿Qué estrategias hay y cuál toca? | `app/rag/chunking/registry.py`; sin red en `strategies.py`, con modelo en `model_strategies.py` |
| ¿Cómo se cortan los textos? | `app/rag/chunking/splitting.py` (posiciones exactas), `app/rag/analysis/segmentation.py` (temas) |
| ¿Cómo se embebe? | `llm_client.embed_many`, `app/rag/embedding/` |
| ¿Qué pasa con el olvido? | `VectorCache.forget_sources`, llamado desde `app/ingestion/pii/forget.py` |
| ¿Qué puede salir del equipo? | `SourceDocument.exportable`; las clases, nunca (`evals/retrieval_corpora.py`) |
| ¿Cómo se compara un modelo o una estrategia? | `scripts/compare.py`, `compare_chunkers.py`, `eval_retrieval.py`, `session7_experiments.py` |

## Comandos

```bash
uv run python scripts/preflight_s07.py
uv run python scripts/compare_chunkers.py --source historical_budgets
uv run python scripts/compare.py --pairs
uv run python scripts/eval_retrieval.py --corpus classes --strategy recursive --size 256
uv run python scripts/session7_experiments.py --only e2
```

## Pendiente y límites conocidos

- **Golden de analogía (D-7.7):** 20–30 consultas revisadas por quien conoce el negocio. Sin él no se cierran la cabecera ni con qué consultar.
- **3-large a 1536:** mejora medida, decisión pendiente (ADR 0009).
- **Clases y API (D-7.14):** en «no»; sin eso no se mide la segmentación con embeddings.
- **Coste de embeddings:** el proxy no lo informa; se estima con el precio por token.
- **Gasto de la sesión:** ≈ 0,93 USD (estimado), de los que unos 0,83 fueron lanzar dos veces una prueba con el modelo principal por omisión.
- **Trazas:** hasta corregirlo, los textos de embeddings de las pruebas (histórico seudonimizado, licitaciones y muestra del curso) pasaron por Langfuse con las máscaras de PII.
  Las clases, nunca.
- `llm_service.py` sigue sin partir. Persistencia (sesión 8), híbrida y reranker (10) y métricas formales (11) no se adelantan.

Aceptados en la revisión del 2026-11-30:

- El tope de dinero no reserva: se pueden pasar las llamadas que ya estaban en vuelo.
- Un `budget_ref` se valida contra el histórico crudo; si aún no se ha reingerido, apunta a un documento que todavía no existe.
- Un texto ya seudonimizado puede enviarse al modelo mientras un olvido está en curso; su vector no se guarda.
- El título de sección va en metadatos, no en el texto: medirlo con el golden de analogía.
- «3m» en minúsculas no se reconoce como cliente: sería cualquier abreviatura.
