# Plan de la sesión 8 (aprobado el 2026-11-30)

Aprobadas las recomendaciones D-8.1 a D-8.12, con las rutas literales (D-8.8) y las mitigaciones de §4. La revisión externa de F0
(GPT-Sol) añadió D-8.13 y precisó D-8.4, D-8.5, D-8.6, D-8.9, F1, F3 y F5.

Ejercicio previo: persistir en Postgres + pgvector lo construido en la sesión 7 y exponer una búsqueda semántica.
**Plazo: martes 1 de diciembre de 2026, al final del día.** Rama `session-8`, que sale de `main` (`97d1313`). La entrega
consiste en mandar por correo el enlace a la rama (repo público `Hacho55/estimator`); el correo lo envía el usuario.

**Forma de trabajo.** El director decide y revisa. Cada fase se delega con un brief cerrado: archivos, criterio de hecho y
verificación. Antes de cerrar **cada fase** se pasa la batería que `AGENTS.md` pide para lo que toca: `check_structure`, ruff y
pytest siempre; si toca ingesta, PII o persistencia, `preflight_s06`, `-m presidio`, `alembic upgrade head` y `-m postgres`;
si toca troceado o embeddings, `preflight_s07` y, con el material local, `eval_retrieval`. Después, revisión externa y commit.

**Fuentes.**
- El enunciado, en 12 capturas.
- La rama `session_08` del curso: solo como contexto. No se toma su reorganización de paquetes.
- La rama `session_08_live`, con los índices HNSW y halfvec y el barrido de `ef_search`: **no se mira ni se adelanta**.
- `memory/16`, `memory/17`, ADR 0006, 0007 y 0009, y `docs/session-7.md`.

## 1 · Qué pide el ejercicio y qué ya tenemos

| Pide | Ya existe | Falta |
|---|---|---|
| Postgres con pgvector en compose | `estimator-postgres` (`pgvector/pgvector:pg16`, puerto 5433, healthcheck) | Servicio `ai_service` con `depends_on: service_healthy` |
| Dependencias `sqlalchemy`, `asyncpg`, `pgvector`, `alembic` | `sqlalchemy`, `alembic`, `psycopg` | `asyncpg` y `pgvector` |
| Alembic que reconozca `vector` | Alembic síncrono (`alembic/env.py`) y extensión `vector` en la migración 0001 | Registrar `ischema_names["vector"]`; migración 0003 con `documents` y `chunks` |
| `POST /embeddings/ingest` que persiste en una sola transacción y responde 409 si el documento está repetido | Troceado y embedding por lotes (`embed_many`) | Endpoint, repositorio y orquestación |
| `POST /search` con los k más cercanos por coseno | Similitud en memoria (sesión 7) | Endpoint y consulta SQL `<=>` |
| `query_examples.py` + `output_examples.txt` | `compare.py` (sesión 7) | Script con 5 consultas por HTTP y su salida real |
| README, máximo una página: dos tablas, JSONB, coseno, sin índice | ADR 0009 | Sección nueva y ADR 0010 |

**Fuera de alcance**, igual que pide el enunciado: índices vectoriales, filtros por metadatos en la búsqueda, híbrida y tuning.
La búsqueda solo excluye los chunks sin vector (`embedding IS NOT NULL`), que no tienen distancia; nunca filtra por `chunk_type`
ni por `metadata`.

## 2 · Decisiones (recomendación en negrita)

**D-8.1 · Qué entra por `content`.** El corpus limpio y seudonimizado de la sesión 6 es la única puerta al índice.
- **(a) `content` es el documento del corpus (`id`, `content`, `metadata`) tal como está en `data/ingestion/documents/historical_budgets.jsonl`.
  El servidor busca el registro canónico **por `source_path`** y exige que `content.id` sea ese mismo id y que el cuerpo coincida
  con ese registro; si no, 422 `not_in_corpus`. Lo que se trocea es la copia canónica, nunca el cuerpo recibido.**
- (b) Aceptar el JSON crudo y pasarlo por parser, limpieza y seudonimización dentro de la petición. No sirve:
  el orquestador trabaja por fuente, no por documento, porque las referencias y el directorio de clientes dependen del histórico.
- (c) Confiar en lo que mande el cliente. Así se abre un camino que se salta la PII.

**D-8.2 · Qué es `source_path`.** **El id del documento en el corpus** (`historical_budgets:ref-…:signed`). Es estable,
no lleva nombres del cliente y es lo que el olvido ya sabe borrar. Se respeta el nombre del campo; en el README se explica qué contiene.

**D-8.3 · Qué se trocea.** **Las dos unidades de ADR 0009 en la misma tabla, separadas por `chunk_type`:**
`project` (el proyecto entero, para buscar proyectos parecidos) y `budget_component` (una fase con cabecera, para buscar componentes).
`chunk_type` existe para esto, y el filtro `chunk_type = 'budget_component'` del directo ya tendrá datos.
Alternativa: solo `budget_component`, literal al enunciado.

**D-8.4 · Duplicados.** **El índice `ix_documents_source_path` del enunciado, con su nombre, pasa a `UNIQUE`.** La comprobación
previa se mantiene para devolver el `document_id` sin escribir nada. Si dos ingestas iguales llegan a la vez, la que pierde choca
en el `flush`. Solo esa violación de unicidad se traduce: se deshace el intento, se lee el id ganador en una transacción nueva y
se devuelve el 409 literal con el mismo `document_id` que recibió la ganadora. El enunciado crea un índice normal, que con dos
ingestas a la vez deja pasar duplicados; la desviación se explica en el README.

**D-8.5 · Identidad del índice** (ADR 0009). **Cada chunk guarda en `metadata` la huella: modelo, dimensión y estrategia con su versión.**
- **Al ingerir:** la comprobación y el insert van bajo un `pg_advisory_xact_lock` propio del almacén. Así dos primeras ingestas
  con huellas distintas no pasan las dos. Una huella distinta de la que ya hay da 409 `index_identity_mismatch`.
- **Al buscar:** antes de embeber, una consulta aparte lee la huella guardada; si no es la configurada, 409
  `index_identity_mismatch` sin pagar el embedding. Después del embedding, la huella se vuelve a leer en la misma transacción que
  el ranking, así que los dos ven la misma instantánea. No es un filtro de la consulta de ranking.
- `Vector(1536)` queda fijo.

**D-8.6 · Olvido.** **Los chunks son dato derivado: el olvido borra los `documents` de los ids purgados, y sus chunks caen
por `ON DELETE CASCADE`.** Se hace en la misma pasada que JSONL y cachés, y se cuenta en el informe. Es innegociable
(insights de la sesión 7: un vector sin texto sigue siendo dato personal).
- **Ingesta frente a olvido:** se coordinan con un bloqueo consultivo de Postgres, que funciona entre procesos y entre el
  contenedor y el host (un `flock` sobre un volumen montado no lo garantiza). La ingesta toma la versión compartida
  (`pg_advisory_xact_lock_shared`) antes de leer el JSONL y la suelta al hacer commit. El olvido toma la exclusiva antes de
  empezar, así que espera a las ingestas en curso, y una ingesta que llega después ya no encuentra el documento (422).
- **Orden del olvido:** primero el SQL y después el JSONL. Si el proceso cae entre los dos, el reintento vuelve a sacar los
  ids del JSONL y el borrado SQL es idempotente. No se informa éxito hasta terminar los dos.

**D-8.7 · Conductor y capas** (ADR 0008, sin aristas nuevas). Así se reparte:
- `app/persistence/vector_store.py`: ORM `Document`/`Chunk`, motor async y repositorio.
- `app/services/vector_index.py`: ingesta y búsqueda. Recibe el almacén como `Protocol` y no importa `persistence`.
- `app/schemas/vector_search.py`: contratos.
- `app/routers/vector_search.py`: transporte. Cablea el almacén y lee el corpus a través de `ingestion`.

**D-8.8 · Rutas.** **Las del enunciado, tal cual: `POST /embeddings/ingest` y `POST /search`**, sin versión ni alias, igual que
en la rama `session_08` del curso. Son nuevas y no rompen nada, así que no hace falta versionarlas (regla de `AGENTS.md`,
corregida el 2026-11-30). Los `operation_id` serán `ingest_embeddings` y `search_chunks`. `/api/v2/ingestion` no se mueve:
`business_backend` ya lo llama.

**D-8.9 · Driver.** **`asyncpg` en el camino online y `psycopg` en Alembic y en la persistencia de la sesión 6.** `DATABASE_URL`
puede traer cualquiera de los dos. `app/config.py` deriva la URL síncrona y la asíncrona cambiando solo el driver (`make_url`),
sin tocar credenciales ni host. Compose pasa a `ai_service` la URL literal del enunciado (`postgresql+asyncpg://…`).
Un test comprueba las dos derivaciones contra la misma base. Solo se admiten URLs sin opciones de conexión: si trae alguna
(`sslmode`…), se rechaza al arrancar con un error claro, porque `psycopg` y `asyncpg` no las interpretan igual. En el README va una línea sobre `alembic init -t async`: las
migraciones no ganan nada siendo async.

**D-8.10 · Compose.** **Se mantiene `estimator-postgres`**, porque ya lo usan scripts, docs y la CI, y **se añade `ai_service`**
(imagen `uv`, como `business-backend`, con `env_file: .env` opcional y `DATABASE_URL` hacia `estimator-postgres:5432`).
El comando de la entrega funciona tal cual: `docker compose run --rm ai_service python query_examples.py` (§4). Los comandos
del paso 1 del enunciado van en el README con nuestro nombre de servicio. Alternativa: renombrarlo a `postgres`, que toca
scripts, docs y preflights.

**D-8.11 · Modelo.** **`text-embedding-3-small` a 1536**, como el enunciado y ADR 0009. Pasar a 3-large recortado a 1536
(+3,2 puntos en licitaciones) queda pendiente: con la huella de D-8.5 es una reindexación barata, que no merece hacerse con prisa.

**D-8.12 · Corpus y consultas.** **Se indexan los 185 documentos del histórico, que es nuestro corpus de ejemplo.** Las cinco
consultas cubren los ángulos del enunciado, en español y sobre nuestro dominio. Por ejemplo, la directa:
«app móvil de citas para clínicas con RGPD», y la de otro dominio: «reservas de restaurante». Así el resultado se puede juzgar.
Las cinco en inglés del enunciado van al final como comprobación extra.

**D-8.13 · Quién puede llamar.** **La ingesta exige el token de servicio, como `/api/v2/ingestion` (`require_service_token`:
401 sin token válido, 503 si no hay token configurado).** Escribe y gasta. **La búsqueda usa `get_caller`**, como el resto del
camino online: JWT del backend de negocio, o `AUTH_MODE=off` en la demo local, que es el valor por defecto de `.env.example`.
Las dos rechazan antes de leer el corpus, escribir o llamar al modelo. `query_examples.py` envía `INGESTION_SERVICE_TOKEN`,
que lee del entorno. El README lista lo que necesita `.env` para la demo: clave del modelo, `PSEUDONYM_HASH_SALT`,
`INGESTION_SERVICE_TOKEN` y `AUTH_MODE=off`.

**Gasto previsto** (pide tu sí antes de la F5): unos 185 proyectos más ~1.100 fases ≈ 0,2 M tokens de embedding, ≈ 0,004 USD.
Las consultas cuestan casi nada. El total pasaría de ≈0,94 a ≈0,95 USD.

## 3 · Fases

| Fase | Qué | Hecho cuando | Verificación |
|---|---|---|---|
| F0 | ADR 0010, regla de rutas en `AGENTS.md`, CHANGELOG y este plan con los escenarios de §5 | Decisiones cerradas | `check_structure`, ruff, pytest |
| F1 | Dependencias con los mínimos del enunciado (`sqlalchemy>=2.0`, `asyncpg>=0.29`, `pgvector>=0.3`, `alembic>=1.13`); URLs sync y async (D-8.9); `ai_service` en compose con un `entrypoint` que sincroniza el entorno, aplica `alembic upgrade head` y hace `exec "$@"`, con el servidor como comando por defecto (así el comando de la entrega no se salta la preparación); migración 0003 (`documents`, `chunks` y exactamente estos índices: `ix_documents_source_path` único, `ix_chunks_document_id`, `ix_chunks_chunk_type` y `ix_chunks_metadata_gin`); ORM; `Vector` registrado en la conexión online de `env.py` (el modo offline no refleja y queda igual) | `alembic upgrade head`, `alembic check` y `alembic upgrade head --sql` limpios; `SELECT version()` desde el contenedor; con un volumen nuevo, `docker compose run --rm ai_service python -c "…"` llega a las tablas | `docker compose up -d estimator-postgres`, `pytest -m postgres` |
| F2 | Ingesta: corpus → chunks (`project` y `budget_component`) → `embed_many` en un lote → `add_all` → commit; 409 por duplicado o por otra huella; 422 si no está en el corpus | Si el embedder falla, no queda ningún `document` | Tests unitarios con almacén falso y tests `postgres` (rollback, 409, carrera con `UNIQUE`) |
| F3 | Búsqueda con la expresión de SQLAlchemy del enunciado: `Chunk.embedding.cosine_distance(q)`, seleccionada como `distance`, en el `ORDER BY` y devuelta en la respuesta; `embedding IS NOT NULL`; k entre 1 y 50 (fuera de rango, 422). Orden de las comprobaciones: llamante, almacén vacío (200 sin llamar al modelo), huella, clave (503) y embedding | Contrato del enunciado y `search_time_ms` | Tests unitarios y `postgres` (orden, distancias, k, nulos) |
| F4 | Olvido que llega a `documents`/`chunks` | Tras olvidar, `SELECT` no encuentra el sujeto | Test `postgres` y `preflight_s08` |
| F5 | `scripts/query_examples.py` (ingesta idempotente: solo se salta el 409 literal de duplicado, y cualquier otro conflicto aborta con diagnóstico; 5 consultas con top-5, `chunk_id`, distancia a 4 decimales, `chunk_type` y 120 caracteres), `query_examples.py` en la raíz que delega en él, y `output_examples.txt` real. Desde un clon limpio: si falta el corpus, lo genera con `python -m app.ingestion.run historical_budgets` (pide la sal en `.env`). El histórico es sintético (`scripts/seed_corpus.py`, ya público en `data/corpus/`) y la salida solo muestra texto seudonimizado; aun así, se lee antes de commitearla | La salida tiene sentido: la directa sale cerca y la de otro dominio, lejos | Ejecución real (gasto de §2) |
| F6 | Sección del README (≤1 página), CHANGELOG, `docs/insights.md`, `docs/architecture.md`, `preflight_s08` con los 7 entregables, revisión externa, commit y push | Rama lista para enviar | Batería completa de `AGENTS.md` |

F1→F2→F3 van en orden. F4 puede ir en paralelo con F3. Entre F0 y F4 se hacen en unas horas; F5 y F6 quedan para el martes por la mañana. La spec
`docs/specs/vector-store.md` se escribe en F2 y F3, cada escenario con su test en el mismo commit (`tests/test_specs.py` exige que exista).

## 4 · Riesgos y mitigaciones

La regla: todo lo que el revisor comprueba se hace literal; lo nuestro va donde no se ve desde fuera.

**Técnicos**

| Riesgo | Mitigación | Prueba |
|---|---|---|
| Motores sync y async contra la misma BBDD | Un solo `DATABASE_URL`; el motor async cambia el driver a `asyncpg`. Solo las migraciones crean tablas. El camino nuevo es todo async; las tablas de la sesión 6 siguen en sync | Los tests `postgres` borran solo sus filas, sin `TRUNCATE` |
| Embedding dentro de la transacción | Orden literal del enunciado: comprobar, `documents` con `flush`, trocear, un lote de embedding, `add_all`, commit. La llamada lleva tiempo máximo. El README cuenta que en producción se embebería antes de abrir la transacción | Con un embedder que falla queda 0 `documents` |
| Dos ingestas iguales a la vez | El `flush` choca con el `UNIQUE`: la segunda espera y recibe 409 | Test `postgres` con dos ingestas simultáneas: una 200 y otra 409 |
| `ai_service` sin `.env` | `env_file` opcional; las migraciones no necesitan la clave (`DatabaseSettings`). Con la clave vacía, los endpoints dan 503 solo cuando hay que embeber. **Límite aceptado:** sin `LITELLM_API_KEY` la API no arranca; el README lo lista entre los requisitos | Tests con la clave vacía |
| Clon limpio | El `entrypoint` de `ai_service` aplica las migraciones y el script genera el corpus si falta. Requisitos de `.env`, listados en el README: clave del modelo, sal, token de ingesta y `AUTH_MODE=off` | Se prueba en F5 con un volumen nuevo |
| Olvido durante una ingesta | Bloqueo consultivo de Postgres: compartido en la ingesta de la validación al commit, exclusivo en el olvido; el olvido borra el SQL antes que el JSONL (D-8.6) | Test que pausa el embedder mientras se pide un olvido, y test con un fallo inyectado entre el SQL y el JSONL |
| Búsqueda durante un cambio de índice | La huella se relee en la transacción del ranking (D-8.5) | Test que cambia la huella mientras el embedder está en pausa |
| Salida pública | Corpus sintético y seudonimizado; se lee antes de commitear `output_examples.txt` | — |
| Adelantar el directo | Ni índice vectorial ni filtros por `chunk_type` o `metadata`; la huella se comprueba aparte | Un test lee la migración y la consulta de ranking: ni `hnsw`, ni `ivfflat`, ni filtros de metadatos |
| Privacidad | Solo entra el corpus seudonimizado; el cuerpo de la ingesta no se traza; el olvido llega a las tablas | Tests de olvido y de trazas |
| Plazo | Si vamos justos, se recorta por este orden: `chunk_type=project` y la huella. Los 7 entregables y el olvido no se recortan | — |
| Gasto | ≈0,004 USD; se pide el sí antes de F5 | — |

**Alineación con el enunciado**

- **Rutas literales** `POST /embeddings/ingest` y `POST /search` (D-8.8).
- **Comando del entregable 5 tal cual.** `query_examples.py` en la raíz delega en `scripts/`; `ai_service` prepara su entorno al
  arrancar, así que `python` tiene las dependencias. Si el API no está levantado, el script usa la app en el mismo proceso
  (`httpx.ASGITransport`): sigue pasando por los endpoints HTTP.
- **Contratos exactos.** Ingesta: `document_id`, `chunks_created`, `embedding_dimension`, `ingestion_time_ms`. 409 literal:
  `{"detail": "Document already ingested", "document_id": N}`. Búsqueda: `query`, `k`, `search_time_ms` y `results` con `chunk_id`,
  `document_id`, `chunk_type`, `content`, `distance`, `metadata`. Tests que fijan las claves. Los errores propios se distinguen
  por `detail`: 422 `not_in_corpus` y 409 `index_identity_mismatch`.
- **Esquema exacto.** Columnas, tipos, índices (con sus nombres) y cascada del paso 3; solo cambia `ix_documents_source_path`, que pasa a `UNIQUE`. Un test compara la migración con
  esa lista y `alembic check` sale limpio.
- **`env.py` con el tipo `vector`**: la línea del enunciado, en la conexión online de nuestro `env.py` síncrono.
- **URL de `ai_service`**: la del enunciado, con `asyncpg` (D-8.9).
- **Contenido del corpus** (desviación aceptada, D-8.1). Un presupuesto ajeno recibe un 422 que explica por qué; el README trae
  un ejemplo válido y `query_examples.py` ingiere desde el corpus.
- **Autenticación** (D-8.13): no la pide el enunciado; el README dice qué cabecera lleva cada llamada.
- **Servicio `estimator-postgres`**: la única diferencia visible; el README trae los comandos del paso 1 con nuestro nombre.
- **Lista de entrega**: `preflight_s08` comprueba los 7 entregables.

## 5 · Escenarios previstos (pasan a `docs/specs/vector-store.md` con su test)

| Cuándo | Entonces |
|---|---|
| se ingiere un documento del corpus | 200 con `document_id`, `chunks_created` (proyecto + fases), `embedding_dimension` 1536 y `ingestion_time_ms` |
| el `source_path` ya está | 409 literal con su `document_id`, sin llamar al modelo |
| llegan dos ingestas iguales a la vez | una 200 y la otra 409 con el mismo `document_id` |
| el embedder falla | rollback: no queda `document` ni `chunks` |
| `content` no está en el corpus, no coincide, o su id no es el `source_path` | 422 `not_in_corpus`, sin llamar al modelo |
| ya hay chunks con otra huella, o llegan dos primeras ingestas con huellas distintas | 409 `index_identity_mismatch`; solo una huella queda en la tabla |
| se busca con otro modelo que el del índice | 409 `index_identity_mismatch`, sin distancias |
| se pide un olvido durante una ingesta | espera al commit y luego borra; el documento no vuelve |
| el olvido cae entre el borrado SQL y el del JSONL | el reintento termina la purga |
| la huella cambia mientras se embebe la consulta | 409 `index_identity_mismatch`, no distancias incompatibles |
| falta el token de servicio en la ingesta | 401 (o 503 sin token configurado), sin leer el corpus ni llamar al modelo |
| se busca | los k más cercanos por `<=>`, ordenados por distancia creciente |
| k fuera de 1–50 o consulta vacía | 422 |
| el almacén está vacío | 200 sin resultados y sin llamar al modelo, aunque falte la clave |
| hay chunks y no hay clave del modelo | 503 |
| hay un chunk sin vector | no aparece en los resultados |
| se olvida un sujeto | sus `documents` y `chunks` desaparecen y el informe los cuenta |
| se revisa la migración y la búsqueda | ni índice vectorial ni filtros |
| se borra un `document` | sus `chunks` caen por cascada |
| el olvido falla a mitad, o el corpus es de otra base | 409 `forget_pending` / `corpus_not_registered` |
