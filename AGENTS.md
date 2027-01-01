# Convenciones del estimador

Arquitectura híbrida (ADR 0006): lo estable (rol, formato, tarifas, plantillas, reglas) viaja como CAG en cada llamada; el histórico pasa a RAG. Desde la sesión 6 hay un pipeline offline de ingesta que deja el corpus auditado, limpio y seudonimizado en Postgres/JSONL; el retrieval llega en la sesión 7.

## Referencia del curso (LIDR)

Material de enseñanza en `../lidr-ai-engineering` (clon local, junto a este repositorio) (`LIDR-academy-temp/ai-engineering`). Consulta para ideas y conceptos; no obliga a paridad. Ver `CONSULTA.md` allí y la regla `.cursor/rules/lidr-curso-referencia.mdc`. Ramas `session_N` / `session_N_live`.

## Forma de trabajo

- El modelo principal (Opus) dirige y asesora: decisiones de arquitectura, definición del proyecto, plan por fases (`docs/plan-session-N.md`) y tareas complejas.
- Exploración, interpretación, código y tareas operativas se delegan a modelos menos capaces, con un brief cerrado (archivos, criterio de hecho, comandos de verificación). El director revisa lo que vuelve.
- El trabajo de la sesión N queda en la rama `session-N`.
- `docs/insights.md` recoge lo que se aprende en la formación, como buenas prácticas reutilizables (principio · por qué · cuándo no, en dos líneas). No van ahí las reglas de trabajo ni las instrucciones del usuario (esas van en este archivo) ni las notas de un fallo concreto del código (van al commit o al CHANGELOG).
- El conocimiento genérico del curso vive en `../../ai-eng-memory` (otro repositorio, privado), un archivo por tema. Consúltalo (su `README.md`) antes de decidir arquitectura de contexto, datos, RAG, memoria, evals u orquestación, y guarda ahí el contenido del curso ya procesado o actualizado, con sus convenciones. La carpeta `memory/` de este proyecto es una copia antigua: no se escribe en ella.

## Qué archivo se toca

- Contrato HTTP o campos de la respuesta: `app/schemas/`. Las rutas van en la raíz, sin versión (ADR 0011); si el enunciado fija una ruta, se usa tal cual (`/sessions`, `/embeddings/ingest`, `/search`). Una función tiene una sola ruta: antes de añadir otra que haga lo mismo, se amplía la existente o se retira la vieja. Un cambio incompatible se anota en `CHANGELOG.md` y sus clientes (web, scripts, backend de negocio, Postman) se adaptan en el mismo commit. `test_api_surface_is_exactly_the_published_routes` (`tests/test_health.py`) fija la lista de rutas.
- Texto del prompt: `app/prompts/estimation/<versión>/*.j2`. No se edita una carpeta ya publicada: una versión nueva es una carpeta nueva. Orden, segmentos y caché del prefijo: `app/services/prompt_builder.py`. Carga: `app/prompts/loader.py`.
- Ejemplos del prompt: texto fijo en `app/prompts/estimation/examples.md`, compartido por todas las versiones (ADR 0012). Editarlo cambia la huella de todas (`tests/prompts/test_prompt_fingerprints.py`): se hace a propósito, se actualizan las huellas y se anota en `CHANGELOG.md`. Su cliente y título, para la regla de duplicados de la ingesta, en `data/catalog/prompt_examples.yaml`.
- Tarifas, sin lógica ni formato: `app/domain/rates.py`; su texto en el prompt y el bloque CAG: `app/context/cag.py`. Reglas de negocio puras (horas, roles, fechas): `app/domain/normalize.py`.
- Capas: quién puede importar a quién está en `tests/test_layers.py` (ADR 0008, `docs/architecture.md`). Un import nuevo entre paquetes se decide ahí; no hay lista de excepciones. Errores de servicio: `app/errors.py`. Langfuse, solo con `observability.langfuse_client`.
- Llamada al modelo y embeddings (`embed_many`, por lotes): solo `app/services/llm_client.py` (`AsyncOpenAI` contra LiteLLM).
- Validación de la estimación: `app/services/postprocessor.py`.
- Guardrails (política declarada por control): `app/services/guardrails.py`. Detección de PII (regex, Presidio, canario, tecnologías): `app/privacy/detector.py`.
- Orquestación: `app/services/llm_service.py` (`generate_estimation`). No conoce HTTP.
- Memoria de la sesión (hechos del proyecto): el extractor propone un delta en `app/services/metadata_extractor.py` y `app/state/memory.py` lo valida y fusiona, sin LLM. Las sesiones usan una ventana deslizante sin anclas porque los hechos que importan viven en la memoria, que no se recorta.
- Historial de conversación y caché exacta: `app/state/` en memoria del proceso. Caché semántica: `app/state/semantic_cache.py` (Redis si hay `REDIS_URL`; si no, memoria). Nunca dentro de `services/`.
- Perfiles (tiers): configuración en `app/tiers.py` (plantilla, schemas y revisión por tier); schemas en `app/schemas/tiers.py` (borrador del modelo y vista del cliente); del borrador a la vista, sin LLM, en `app/services/tier_views.py`; plantillas `system_<tier>.j2` con parciales en la carpeta de versión. El tier llega por `app/security/caller.py` (JWT del backend de negocio o `AUTH_MODE=off`), nunca del cuerpo de la petición.
- Revisión Actor-Critic-Boss: contrato en `app/schemas/review.py`; crítico en dos capas (propiedades + LLM) en `app/services/critic.py` con su prompt en `app/prompts/critic/<versión>/`; decisión en `app/services/boss.py` (código, sin LLM); bucle con tope en `app/services/review_loop.py`. Se activa por tier en `app/tiers.py`.
- Backend de negocio simulado: `business_backend/` (otro servicio, puerto 8100, SQLite propia). Guarda `users.tier`, emite el JWT y exporta los presupuestos históricos para la ingesta. `app/` nunca lo importa ni abre su BBDD: le habla por HTTP (hay un test que lo comprueba).
- Ingesta offline (sesión 6, ADR 0007): contratos en `app/schemas/ingestion.py`; catálogo de fuentes en `data/catalog/catalog.yaml` (`app/ingestion/catalog.py`, informe `docs/data-audit.md` generado); loaders, parsers, normalizer y orquestador en `app/ingestion/`; limpieza y política reparar/cuarentena/descartar en `app/ingestion/cleaning/` (pandas y Pandera solo aquí, nunca en el camino online); seudonimización, HMAC y olvido en `app/ingestion/pii/`; persistencia (Postgres + pgvector, Alembic, repositorios como `Protocol`) en `app/persistence/`; API `POST /ingestion/runs` en `app/routers/ingestion.py`. Corpus sintético: `scripts/seed_corpus.py` → `data/corpus/`. Presidio: una sola configuración en `app/privacy/detector.py`.
- Recuperación (sesión 7): contratos en `app/schemas/chunking.py`; documento a trocear y cabecera única en `app/rag/chunking/source.py`; cortes puros en `splitting.py`; estrategias en `strategies.py`, las que llaman a un modelo en `model_strategies.py` (inyectado desde `app/services/chunking_model.py`, con tope de unidades y de dinero; prompts en `app/prompts/chunking/<versión>/`) y cuál toca a cada tipo en `registry.py` (lo da el catálogo); estadísticos en `app/rag/analysis/`. `app/rag/` no importa `services/`: el embedding se le inyecta. Embedder y caché de vectores (dato derivado, entra en el olvido): `app/rag/embedding/`. Similitud: `app/domain/similarity.py`, que lanza error en vez de devolver 0. Los tokens del embedding (`app/rag/tokens.py`, `cl100k_base`) no son los del generador.
- Almacén vectorial (sesión 8, ADR 0010): ORM en `app/persistence/models.py` (`VectorDocument`, `VectorChunk`), migración `0003`, motor async en `app/persistence/database.py`, URLs sync/async en `app/config.py` y servicio `ai_service` en `docker-compose.yml`. Ingesta (`POST /embeddings/ingest`): contratos en `app/schemas/vector_search.py`; orquestación en `app/services/vector_index.py` (recibe el almacén como `Protocol`); repositorio async y bloqueos consultivos en `app/persistence/vector_store.py`; lectura del corpus por id en `app/ingestion/corpus.py`; ruta y cableado en `app/routers/vector_search.py`. Búsqueda (`POST /search`): `app/services/vector_search.py` (almacén como `Protocol`; el ranking `ranking_statement` vive en `app/persistence/vector_store.py`). El olvido lo alcanza a través de `MappingStore` (`forget_vector_sources`, `exclusive_corpus_lock` y `vacuum_vector_tables`, en `app/persistence/repositories.py`; orden en `app/ingestion/pii/forget.py`). Índice `chunks_embedding_halfvec_idx` (migración `0005`, HNSW `halfvec` m=16 ef_construction=200), `HNSW_EF_SEARCH` aplicado con `set_config` en la transacción de búsqueda; configuración medida en `docs/tuning-pgvector.md`. Ejercicio: `scripts/query_examples.py` (por HTTP; sin servidor, la app en proceso) y su atajo `query_examples.py` en la raíz. Ajuste de pgvector: `scripts/tune_pgvector.py` (piezas en `scripts/pgvector_bench/`), que solo escribe en la base `*_bench` y deja cada corrida en `experiments/pgvector/<UTC>/`.
- Estimación con histórico (sesión 9, ADR 0014): `POST /estimate/from-transcript` en `app/routers/rag_estimation.py`; flujo en `app/services/rag_estimator.py` (tachado, contexto, corrección única, citas y totales); ficha y texto de búsqueda en `app/services/query_reformulator.py`; búsqueda de presupuestos enteros en `VectorSearcher.find_budgets` (`budget_ranking_statement` en `app/persistence/vector_store.py`); contratos en `app/schemas/rag.py`; prompts en `app/prompts/rag/<versión>/`. El umbral `RAG_MAX_DISTANCE` se calibra con `scripts/calibrate_rag.py` (pago). El texto del histórico no va a Langfuse: `complete_untraced`.
- Pydantic va en `app/schemas/`. `app/models/` queda reservado para el ORM de más adelante.

## Contexto

Menos es más. Los ejemplos ya van anonimizados y con los totales calculados, como texto fijo; el modelo no hace esa aritmética. Todos los niveles de detalle muestran las mismas secciones. El orden del prompt es rol, formato, tarifas, ejemplos, alcance, restricciones y, al final, la descripción. Los ejemplos van en orden fijo para no romper la caché del prefijo.

## Conversación y formulario

`POST /estimate` es de un solo turno: `description` obligatoria y, opcionales, `project_type`, `detail_level` y `output_format` (`prompt_version` en la query). La única conversación es `/sessions`: ventana simple, y la memoria guarda los hechos. En el historial se guarda la estimación ya corregida, no la salida en bruto. Un solo worker: sesiones y caché exacta son memoria del proceso.

## Revisión

La conclusión del experimento de contexto está en `experiments/CONCLUSIONES.md` (historia: sus scripts se retiraron con el ADR 0012). Ideas reutilizables de las sesiones 2–5, por tema: `docs/insights.md`. Recorrido de un turno: `docs/architecture.md`. Decisiones de arquitectura: `docs/decisions/` (una nueva por decisión que cueste revertir). Especificación viva: `docs/specs/`; un escenario nuevo o cambiado lleva su test en el mismo commit (`tests/test_specs.py` comprueba que las referencias existen).

## Secretos y verificación

`.env` no se versiona. Los tests sustituyen `llm_client.complete` (y el embedding cuando toca) y no llevan claves de Langfuse. Los marcados `presidio` y `redis` no corren en el job principal.

`tests/` prueba el código con el modelo simulado; `evals/` prueba el sistema con el modelo real sobre el golden dataset (`evals/golden_dataset.yaml`), cuesta dinero y no corre en el job principal. Las propiedades que comprueban las evals viven en `app/evaluation/properties.py`. Ver `docs/evals.md`.

Antes de dar un cambio por terminado: `uv run python scripts/check_structure.py`, `uv run ruff check .`, `uv run pytest`. Si tocas troceado, embeddings o evaluación: `uv run python scripts/preflight_s07.py` y, con el material local, `uv run python scripts/eval_retrieval.py --corpus classes --strategy recursive`. Si tocas el almacén vectorial (sesión 8): `uv run python scripts/preflight_s08.py` y `uv run pytest -m postgres`. Si tocas ingesta, PII o persistencia: `uv run python scripts/preflight_s06.py`, `uv run pytest -m presidio` y, con `docker compose up -d estimator-postgres`, `uv run alembic upgrade head && uv run pytest -m postgres`. Si cambió el prompt o los ejemplos, `uv run pytest tests/prompts` (las huellas) y, con credenciales, `uv run pytest evals -m "eval and not slow"`.

Cada cambio se anota en `CHANGELOG.md`, en `[Unreleased]`. Un cambio de prompt incluye su `prompt_version`.

Las skills del repo están en `.agents/skills/`: `verify-estimador`, `iterate-system-prompt`, `add-estimation-example`, `add-golden-case`, `update-changelog`.
