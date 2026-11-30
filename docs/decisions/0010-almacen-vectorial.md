# 0010 · Almacén vectorial en Postgres y búsqueda por coseno

**Estado:** aceptada (sesión 8). Plan: [`plan-session-8.md`](../plan-session-8.md), D-8.1 a D-8.12.

## Contexto

La sesión 7 trocea y embebe el histórico, pero solo en memoria y en una caché local. El ejercicio de la sesión 8 pide
persistirlo en Postgres + pgvector con Alembic (`documents` y `chunks`), ingerir cada presupuesto en una transacción y
buscar los k chunks más cercanos por coseno. Postgres con pgvector y Alembic ya existen desde la sesión 6 (jobs, pseudónimos y
auditoría del olvido). El directo añadirá índices vectoriales, filtros, búsqueda híbrida y tuning sobre esta línea base.

## Decisión

- **Dos tablas con `ON DELETE CASCADE`.** `documents`: procedencia y metadatos del documento. `chunks`: N filas por documento
  con texto, vector y metadatos. Borrar un documento borra sus chunks; nada se duplica fila a fila.
- **Columnas tipadas para lo estable y `metadata JSONB` para lo variable** en las dos tablas, con índice GIN en `chunks.metadata`.
  Las columnas y los índices son los del enunciado, con sus nombres; solo `ix_documents_source_path` pasa a **`UNIQUE`**, que
  convierte la carrera de dos ingestas iguales en un 409 con el id de la ganadora.
- **`vector(1536)` fijo y anulable.** Es la dimensión de `text-embedding-3-small` (ADR 0009). Cambiarla obliga a reembeber todo.
  La columna admite nulos para una ingesta asíncrona futura; hoy chunk y vector se escriben juntos.
- **Distancia coseno (`<=>`).** Los vectores vienen normalizados y coseno, producto interno y L2 ordenan igual (lo
  comprueba `tests/test_embeddings.py`). Se usa coseno porque el índice del directo usará `vector_cosine_ops`: si el
  operador y la clase de operadores no coinciden, Postgres ignora el índice sin avisar.
- **Sin índice vectorial todavía.** El sequential scan es la línea base con la que el directo medirá HNSW. Con 185
  documentos y ~1.200 chunks responde en pocos cientos de ms.
- **El corpus limpio es la única puerta.** La ingesta busca el registro canónico por `source_path`, exige que el documento
  recibido sea ese mismo registro y trocea la copia canónica; si no está o no coincide, responde 422. `source_path` es el id del documento en el corpus, sin nombres de cliente.
- **Dos unidades en la misma tabla**, separadas por `chunk_type` (ADR 0009): `project`, para proyectos parecidos, y
  `budget_component`, para componentes.
- **Identidad del índice.** Cada chunk lleva en `metadata` el modelo, la dimensión y la estrategia con su versión. Al ingerir,
  la comprobación va bajo un bloqueo consultivo y una huella distinta se rechaza (409). Al buscar, una consulta aparte compara la
  huella guardada con la configurada antes de embeber y la relee en la transacción del ranking. La consulta de ranking no filtra por metadatos; solo excluye vectores nulos.
- **Los chunks son dato derivado y entran en el olvido**: se borran los `documents` purgados y sus chunks caen en cascada. La
  ingesta toma un bloqueo consultivo compartido de Postgres de la validación al commit y el olvido lo toma exclusivo, así que no se
  cuela en medio; el olvido borra el SQL antes que el JSONL para que un reintento sepa qué falta.
- **Quién llama:** la ingesta exige el token de servicio de la ingesta de la sesión 6; la búsqueda, el llamante del camino online.
- **`asyncpg` en el camino online y Alembic síncrono** con `psycopg`. Las dos URLs salen del mismo `DATABASE_URL` cambiando solo
  el driver. Las migraciones no ganan nada siendo async. `env.py` registra el tipo `vector` en la conexión online para que
  `alembic check` vea las columnas.
- **Rutas del enunciado tal cual** (`POST /embeddings/ingest`, `POST /search`), sin versión: son nuevas y no rompen nada.
- **Capas (ADR 0008):** ORM y repositorio en `persistence`; ingesta y búsqueda en `services`, que reciben el almacén como
  `Protocol`; el router lo cablea. Sin aristas nuevas entre paquetes.

- **Un olvido a medias bloquea la reindexación** (`vector_forget_pending`, migración 0004): una fila por original y correspondencia,
  escrita en la transacción que borra los vectores y que cae en cascada con la correspondencia, el último paso del olvido.
- **Sin detector de nombres no se busca** (503): la consulta es texto libre y va a un proveedor externo.
- **Cada registro tiene que haber salido de una ingesta de esta base** (su hora cae en un job completado del histórico): si no, el
  olvido buscaría sus correspondencias en otra.

## Alternativas descartadas

- **Una sola tabla** con los metadatos del documento repetidos en cada chunk: se pierde la integridad referencial y el
  borrado en cascada que necesita el olvido.
- **Una columna por cada metadato**: cada clave nueva que añade el troceador exigiría una migración.
- **Índice normal en `source_path`**, como el enunciado: la comprobación previa no impide que dos ingestas a la vez dupliquen.
- **Aceptar el JSON crudo y seudonimizarlo en la petición**: el orquestador trabaja por fuente, y las referencias y el
  directorio de clientes dependen del histórico entero.
- **Confiar en el `content` que manda el cliente**: abre un camino que se salta la seudonimización.
- **Embeber antes de abrir la transacción**: mantiene menos tiempo abierta la conexión, pero el enunciado fija el orden.
  Se anota para producción.

## Consecuencias

- El índice solo contiene lo que ya pasó la auditoría, la limpieza y la seudonimización, y el olvido lo alcanza.
- Un presupuesto que no esté en el corpus no se puede ingerir por HTTP: primero hay que pasarlo por la ingesta de la sesión 6.
- Cambiar de modelo obliga a vaciar y reingerir las tablas. Es barato (≈0,004 USD) y la huella impide mezclar modelos.

## Revisar cuando

- El directo añada HNSW: la clase de operadores tiene que ser `vector_cosine_ops`.
- Se pase a `text-embedding-3-large` recortado a 1536 (ADR 0009).
- La ingesta sea asíncrona: embeber fuera de la transacción y usar el nulo de `embedding`.
- Haya ingestas concurrentes de verdad o el corpus crezca en órdenes de magnitud.
