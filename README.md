# Estimador CAG

Servicio FastAPI que recibe la transcripción de una reunión con un cliente y devuelve una estimación de software: tareas, horas,
coste, equipo, plazo, supuestos y riesgos. El histórico de presupuestos se guarda limpio y seudonimizado en Postgres con pgvector
para buscar proyectos parecidos.

## Qué hace

- **Estima con CAG.** Las tarifas y cinco ejemplos de proyectos pasados viajan en cada llamada al modelo; el código calcula los
  totales y valida la respuesta contra un schema. Caché exacta y semántica, streaming y modelo de reserva.
- **Conversa con memoria.** Las sesiones recuerdan los hechos del proyecto entre turnos, aceptan PDF y Word, adaptan la respuesta
  al perfil (`developer`, `pm`, `executive`) y, en los dos últimos, un segundo modelo revisa la estimación.
- **Prepara el histórico.** Un catálogo declara las fuentes; la ingesta limpia, valida y seudonimiza, y se puede olvidar a una persona.
- **Busca por significado.** Los presupuestos se trocean, se vectorizan y se guardan en Postgres + pgvector; `POST /search` devuelve
  los más parecidos a una consulta.

## Entrega de la sesión 8 · Persistencia vectorial y búsqueda

Postgres + pgvector con Alembic (tablas `documents` y `chunks`), ingesta de un documento en una sola transacción y búsqueda por
coseno. Decisión: [ADR 0010](docs/decisions/0010-almacen-vectorial.md). Especificación: [vector-store](docs/specs/vector-store.md).

```bash
docker compose up -d estimator-postgres                      # el servicio "postgres" del enunciado
docker compose run --rm ai_service python query_examples.py  # ingesta idempotente + 10 consultas
docker compose up -d ai_service                              # servidor en localhost:8000
curl -s localhost:8000/search -H "Content-Type: application/json" -d '{"query": "app móvil de citas", "k": 5}'
```

`.env` necesita `LITELLM_API_KEY`, `LITELLM_BASE_URL`, `INGESTION_SERVICE_TOKEN` (32 caracteres o más) y `AUTH_MODE=off`; si
falta el corpus limpio, el script lo genera y entonces hace falta `PSEUDONYM_HASH_SALT`. Salida real:
[output_examples.txt](output_examples.txt) (127 presupuestos, 1.214 chunks).

| Ruta | Entrada | Salida |
|---|---|---|
| `POST /embeddings/ingest` (`Authorization: Bearer <INGESTION_SERVICE_TOKEN>`) | `source_path`, `document_type: "historical_budget"`, `content` | 200 `document_id`, `chunks_created`, `embedding_dimension`, `ingestion_time_ms` · 409 `{"detail": "Document already ingested", "document_id": N}` |
| `POST /search` | `query`, `k` (1–50) | `query`, `k`, `search_time_ms`, `results[]` con `chunk_id`, `document_id`, `chunk_type`, `content`, `distance`, `metadata` |

**Por qué dos tablas y no una.** Un presupuesto produce N chunks. Con una tabla, los datos del documento se repiten en cada
fila y no hay integridad referencial. Con dos y `ON DELETE CASCADE`, borrar un presupuesto borra sus chunks: es lo que usa el
derecho al olvido.

**Por qué `metadata` en JSONB.** Lo estable (tipo de documento y de chunk, fechas) va en columnas tipadas. Lo que el troceador
enriquece (sector, fase, tecnologías, horas, huella del índice) cambia con cada estrategia: en JSONB, con índice GIN, se consulta
por cualquier clave sin una migración por clave nueva.

**Por qué `cosine_distance` (`<=>`) y no L2 ni producto interno.** Los embeddings de OpenAI vienen normalizados, así que los
tres ordenan igual (lo comprueba `tests/test_embeddings.py`). Coseno es la convención de RAG y es la clase de operadores que
usará el índice HNSW (`vector_cosine_ops`): si operador e índice no coinciden, Postgres ignora el índice sin avisar.

**Por qué todavía no hay índice vectorial.** El sequential scan es la línea base con la que se medirá HNSW. Con 1.214 chunks, el
ranking tarda unos 15 ms en SQL (`EXPLAIN ANALYZE`, Seq Scan + top-N heapsort); casi todo `search_time_ms` (400–600 ms) es
embeber la consulta.

## Puesta en marcha

Requisitos: Python 3.12, [uv](https://docs.astral.sh/uv/getting-started/installation/), Docker y una clave de un proxy LiteLLM.

```bash
uv sync && cp .env.example .env      # rellena LITELLM_API_KEY y LITELLM_BASE_URL
docker compose up -d estimator-postgres && uv run alembic upgrade head
uv run uvicorn app.main:app
curl -s http://127.0.0.1:8000/health
```

Variables, rutas, errores habituales y dónde se ajusta cada cosa: [docs/configuracion.md](docs/configuracion.md).

## Cómo recorrerlo

- [Guía de uso](docs/guia-uso.md): el proyecto sesión a sesión (de la 2 a la 8), con el objetivo de cada una, los comandos y qué mirar.
- Swagger, con cada ruta explicada: <http://127.0.0.1:8000/docs>.
- Colección de Postman: [docs/postman/](docs/postman/README.md).

## Documentación

- [Arquitectura](docs/architecture.md): un turno de principio a fin y qué archivo decide cada cosa.
- [Decisiones](docs/decisions/README.md): las decisiones de arquitectura, con sus alternativas.
- [Especificaciones](docs/specs/README.md): escenarios *cuando… entonces…* por capacidad, cada uno con su test.
- [Evaluación](docs/evals.md): cómo se evalúa con el modelo real.
- [Insights](docs/insights.md): lo aprendido en el curso, como buenas prácticas.
- [Experimento de contexto](experiments/CONCLUSIONES.md) y [CHANGELOG](CHANGELOG.md).

## Tests

```bash
uv run python scripts/check_structure.py
uv run ruff check .
uv run pytest
uv run pytest -m presidio
uv run pytest -m postgres
uv run python scripts/preflight_s08.py
```

Los tests no llaman al modelo. Las evals con el modelo real (`uv run pytest evals -m "eval and not slow"`) cuestan dinero y no
corren por defecto.
