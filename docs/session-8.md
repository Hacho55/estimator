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

127 presupuestos (uno por original), 1.214 chunks, 85 s de ingesta, ≈0,002 USD (estimado). El ranking tarda unos 15 ms en SQL. En un
clon limpio con un servidor de embeddings falso, nueve de las diez búsquedas tardan 15–17 ms (la primera, 799 ms: lo más probable,
la carga de Presidio): con el modelo real, el resto de los 400–600 ms es embeber. La directa sale a 0,18, la reformulación a 0,38 y el dominio ajeno
en español a 0,68. Las dos consultas que están en los dos idiomas quedan ≈0,1 más lejos en inglés. Son diez consultas sin golden: no
miden calidad. Varios de los cinco resultados son del mismo presupuesto.

Clon limpio y volumen nuevo (sin `.env` propio): el comando de la entrega genera el corpus, migra, ingiere y busca; repetirlo da 127
duplicados. `eval_retrieval`: licitaciones, 0 puntos de diferencia; clases, no comparable con la línea base porque el material local
cambió después de fijarla, con las mismas cifras que `main`.

## Dónde nos apartamos del enunciado

`content` tiene que ser el registro del corpus limpio y seudonimizado que
indica `source_path` (otro → 422 `not_in_corpus`): no se indexa nada que no haya pasado la ingesta de la sesión 6.
`ix_documents_source_path` es único, para que dos ingestas iguales a la vez den 409 y no dupliquen. Se guardan dos unidades,
`project` y `budget_component` (ADR 0009). La ingesta pide el token de servicio. Alembic se queda síncrono (`psycopg`): las
migraciones no ganan nada con `alembic init -t async`; la app usa `asyncpg`. El servicio se llama `estimator-postgres`.

## Límites aceptados

- **Sin `LITELLM_API_KEY` la API no arranca**; las migraciones sí. Con la clave vacía, solo falla (503) lo que embebe.
- **`--no-documents`** borra vectores y correspondencias pero no el corpus: una ingesta posterior puede reindexar ese original.
- **La ingesta serializa**: el bloqueo exclusivo del índice se mantiene durante el embedding. A esta escala no importa.
- **El embedding va dentro de la transacción**, como pide el enunciado; en producción se embebería antes.
- **`.env` local sin `INGESTION_SERVICE_TOKEN`**: las dos ejecuciones usaron uno temporal. Para el comando de compose hay que añadirlo.
- **`/search` solo autentica**: cualquier llamante válido lee el corpus seudonimizado; los permisos por perfil llegan con su integración.
- **Un documento republicado con el mismo id da 409**: para refrescarlo hay que borrarlo antes (olvido o borrado manual).
- **El entrypoint migra en cada arranque sin coordinarse**: no arranques varios contenedores a la vez sobre una base sin migrar.
- **Un umbral de distancia no sirve**, con estas diez consultas, para decir «no está en el corpus». Lo verá la evaluación formal.
- **La base del olvido y la de la ingesta:** cada registro tiene que caer en la ventana de un job completado del histórico de esa base
  (±1 minuto). Es una comprobación por hora, no una firma: dos bases que ingieren a la vez no se distinguen.
  La revisión externa lo señaló como crítico; cerrarlo del todo pide registrar cada documento publicado con su huella en su job.
- **Presidio caído:** `/search` responde 503 (`pii_unavailable`) y no envía la consulta: es más estricta que el resto del camino online,
  que sigue con regex. Un nombre que Presidio no reconozca sí saldría.
- **Una búsqueda en vuelo** puede devolver un chunk borrado por un olvido que termina mientras tanto.
- **Muchas ingestas a la vez** ocupan conexiones del pool de la búsqueda mientras esperan turno.

## Comandos

```bash
uv run python scripts/preflight_s08.py
docker compose run --rm ai_service python query_examples.py
uv run pytest -m postgres
```

Con Docker, de principio a fin, y una ingesta y una búsqueda a mano:

```bash
docker compose up -d estimator-postgres            # el servicio "postgres" del enunciado
docker compose exec estimator-postgres psql -U estimador -d estimador -c "SELECT version();"
docker compose run --rm ai_service alembic upgrade head      # el entrypoint ya migra antes de cada comando
docker compose run --rm ai_service python query_examples.py  # ingesta idempotente + 10 consultas
docker compose up -d ai_service                              # servidor en localhost:8000, para los curl
```

`.env` necesita `LITELLM_API_KEY` (sin ella la API no arranca), `INGESTION_SERVICE_TOKEN` (32 caracteres o más) y
`AUTH_MODE=off`; si falta el corpus limpio, el script lo genera y entonces hace falta `PSEUDONYM_HASH_SALT`. Salida real:
[output_examples.txt](../output_examples.txt) (127 presupuestos, 1.214 chunks).

```bash
# El token vive en .env; esta terminal no lo tiene hasta exportarlo.
export INGESTION_SERVICE_TOKEN="$(grep '^INGESTION_SERVICE_TOKEN=' .env | tail -1 | cut -d= -f2-)"
# Ingesta de una línea del JSONL: `source_path` es el `content.id` (el `id` del documento), y `content` la línea entera.
head -1 data/ingestion/documents/historical_budgets.jsonl | jq '{source_path: .id, document_type: "historical_budget", content: .}' |
  curl -s localhost:8000/embeddings/ingest -H "Authorization: Bearer $INGESTION_SERVICE_TOKEN" -H "Content-Type: application/json" -d @-
# Búsqueda; con AUTH_MODE=jwt añade -H "Authorization: Bearer <JWT del backend de negocio>"
curl -s localhost:8000/search -H "Content-Type: application/json" -d '{"query": "app móvil de citas", "k": 5}'
```
