# Sesión 8 · registro rápido

Qué se construyó, dónde está y dónde tocar. Plan: [`plan-session-8.md`](plan-session-8.md). Decisión: [ADR 0010](decisions/0010-almacen-vectorial.md).
Especificación: [`specs/vector-store.md`](specs/vector-store.md). Salida real: [`../output_examples.txt`](../output_examples.txt).

## En una frase

El histórico limpio vive ahora en Postgres + pgvector (`documents` y `chunks`) y se busca por coseno, sin índice vectorial:
es la línea base del directo.

## Mapa de piezas

| Pregunta | Dónde mirar |
|---|---|
| ¿Qué tablas hay? | `alembic/versions/0003_vector_store.py`, ORM en `app/persistence/models.py` |
| ¿Cómo se conecta? | `app/config.py` (URL síncrona y asíncrona), `app/persistence/database.py` (motor async) |
| ¿Cómo se ingiere? | `app/services/vector_index.py`; almacén en `app/persistence/vector_store.py`; corpus en `app/ingestion/corpus.py` |
| ¿Cómo se busca? | `app/services/vector_search.py`, `ranking_statement` en `app/persistence/vector_store.py` |
| ¿Rutas y errores? | `app/routers/vector_search.py`, `app/schemas/vector_search.py`, `app/errors.py` |
| ¿Qué pasa con el olvido? | `SqlMappingStore.forget_vector_sources` y `exclusive_corpus_lock`, desde `app/ingestion/pii/forget.py` |
| ¿Cómo se prueba de punta a punta? | `query_examples.py` → `scripts/query_examples.py`; `scripts/preflight_s08.py` |

## Resultados (2026-11-30)

127 presupuestos (uno por original), 1.214 chunks, 85 s de ingesta, ≈0,002 USD. El ranking tarda unos 15 ms en SQL; casi todo
`search_time_ms` es embeber la consulta. La directa sale a 0,18, la reformulación a 0,38, el dominio ajeno en español a 0,68; las
consultas en inglés quedan entre 0,49 y 0,60 aunque sean del dominio. Varios de los cinco resultados son del mismo presupuesto.

## Límites aceptados

- **Sin `LITELLM_API_KEY` la API no arranca**; las migraciones sí. Con la clave vacía, solo falla (503) lo que embebe.
- **`--no-documents`** borra vectores y correspondencias pero no el corpus: una ingesta posterior puede reindexar ese original.
- **La ingesta serializa**: el bloqueo exclusivo del índice se mantiene durante el embedding. A esta escala no importa.
- **El embedding va dentro de la transacción**, como pide el enunciado; en producción se embebería antes.
- **`.env` local sin `INGESTION_SERVICE_TOKEN`**: las dos ejecuciones usaron uno temporal. Para el comando de compose hay que añadirlo.
- **Olvido a medias**: si falla tras borrar el SQL y antes de purgar el JSONL, hasta repetirlo una ingesta puede reindexar ese original.
- **Dos `DATABASE_URL`**: el olvido usa la del host y `ai_service` la de compose; deben apuntar a la misma base (por defecto, `estimator-postgres`).
- **`/search` solo autentica**: cualquier llamante válido lee el corpus seudonimizado; los permisos por perfil llegan con su integración.
- **Un documento republicado con el mismo id da 409**: para refrescarlo hay que borrarlo antes (olvido o borrado manual).
- **El entrypoint migra en cada arranque sin coordinarse**: no arranques varios contenedores a la vez sobre una base sin migrar.
- **Un umbral de distancia no sirve** para decir «no está en el corpus» (inglés contra español). Lo verá la evaluación formal.

## Comandos

```bash
uv run python scripts/preflight_s08.py
docker compose run --rm ai_service python query_examples.py
uv run pytest -m postgres
```
