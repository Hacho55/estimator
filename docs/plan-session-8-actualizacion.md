# Plan de actualización de la sesión 8 · bases de datos vectoriales

Rama `session-8`. Se incorpora el material de la sesión 8 por fases. Cada fase de material hace tres cosas:

1. **Conocimiento reutilizable:** lo genérico va a `memory/` (fuera de git, un archivo por tema) y, como buena práctica en dos
   líneas, a `docs/insights.md`.
2. **Contraste con el proyecto:** qué dice el material de lo que ya tenemos.
3. **Ajustes candidatos:** cambios posibles en el proyecto, sin implementar todavía.

Los ajustes se implementan en las fases finales, cuando el material esté completo y el usuario elija cuáles. Ninguna fase cambia el
contrato de `/embeddings/ingest` ni de `/search` sin decidirlo antes.

## Estado

| Fase | Material | Estado |
|---|---|---|
| 1 | Artículo 1 · Por qué existen las BBDD vectoriales y cuándo hacen falta | Incorporado |
| 2 | Artículo 2 · Estado del mercado de BBDD vectoriales 2026 | Incorporado |
| 3 | Artículo 3 · Anatomía de un índice vectorial: HNSW, IVFFlat y DiskANN | Incorporado |
| 4 | Artículo 4 · Diseño del esquema y búsqueda semántica | Incorporado |
| 5 | Artículo 5 · Del prototipo a producción: tuning, monitorización y techo de pgvector | Incorporado |
| 6 | Directo de la sesión 8 (rama `session_08_live` del curso) | Incorporado |
| 7 | Ajuste de pgvector con pruebas registradas | Hecha (7.1–7.4) |
| 8+ | Resto de ajustes elegidos | Pendiente |

## Fase 1 · Por qué existen las BBDD vectoriales (incorporada)

**Conocimiento.** `memory/19-bases-de-datos-vectoriales.md` (tema nuevo, enlazado desde `memory/README.md`, el checklist y el
catálogo de antipatrones) y seis prácticas en `docs/insights.md`, sección «Almacén vectorial y búsqueda»:

- KNN exacto (recall 1,0, coste lineal) frente a ANN (~98 % de recall, latencias 100–1000× menores).
- Las cuatro propiedades que un array en memoria no da: persistencia, concurrencia, consultas combinadas y transacciones.
- La escala decide: ≤ 10 K vectores, array; 10 K–50 M, BBDD vectorial; > 50 M, distribuida. Si consulta y datos comparten
  vocabulario, full-text o trigram.
- Con ANN, el recall se mide contra la búsqueda exacta, y el operador de la consulta coincide con la clase de operadores del índice.

**Contraste con el proyecto.**

| El artículo dice | Aquí |
|---|---|
| KNN exacto es la línea base | Sí: `ranking_statement` ordena por `cosine_distance` sin índice vectorial (sequential scan), y el README lo justifica |
| Por debajo de ~10 K vectores basta un array | Tenemos 1.214 chunks de 127 presupuestos: estamos en esa franja. pgvector no se justifica por latencia (el ranking tarda ~15 ms) sino por las cuatro propiedades |
| Persistencia | Sí: Postgres; un reinicio no obliga a reembeber |
| Concurrencia | Sí para el índice: dos réplicas verían los mismos vectores. Las sesiones y la caché exacta siguen en memoria del proceso (un worker) |
| Consultas combinadas con datos relacionales | No: `/search` no filtra por metadatos, por decisión (fuera del enunciado). Los metadatos están en JSONB con índice GIN, listos |
| Transacciones | Sí: un documento y sus chunks entran en una transacción; `UNIQUE` en `source_path` da el 409 |
| Operador e índice alineados | Se usa `<=>` (coseno). Aún no hay índice, así que no hay clase de operadores que comprobar |
| El recall de un ANN se mide contra la búsqueda exacta | Aún no hay ANN. Las 10 consultas de `query_examples.py` y el golden de la sesión 7 pueden servir de verdad de fondo |

**Ajustes candidatos** (no implementados):

| Id | Ajuste | Valor | Coste |
|---|---|---|---|
| A1 | Decir en el README por qué pgvector con 1.214 chunks: la franja de escala y las cuatro propiedades, no la velocidad (ampliado en la fase 2) | Responde la pregunta que hará cualquier evaluador | Bajo: un párrafo |
| A2 | Test que compruebe con `EXPLAIN` el operador del ranking y, cuando exista índice, que su clase de operadores sea `vector_cosine_ops` | Evita el seq scan silencioso del antipatrón | Bajo-medio: test `postgres` |
| A3 | Medir el recall de un índice ANN contra la búsqueda exacta, con las consultas de `query_examples.py` y el golden | Requisito antes de añadir HNSW | Medio. Depende de la fase 5 |
| A4 | Filtros combinados en `/search` (sector, fecha, importe) | Es el caso que el artículo pone como motivo | Medio. Cambia el contrato: solo si el material o el enunciado lo piden |

## Fase 2 · Estado del mercado de BBDD vectoriales 2026 (incorporada)

**Conocimiento.** `memory/19-bases-de-datos-vectoriales.md` suma la sección «Elegir una BBDD vectorial»: los cuatro ejes (modelo
operativo, escala práctica, funcionalidades nativas y coste de factura, operación y migración), las cinco opciones de 2026
(pgvector, Qdrant, Weaviate, Milvus y Pinecone), el árbol de decisión, las razones del programa para pgvector y cuándo dejaría de
ser lo correcto. Checklist y antipatrones, ampliados. Cuatro prácticas más en `docs/insights.md`: elegir por los cuatro ejes y no
por el QPS, pgvector si ya se opera Postgres, coste total y una capa propia para poder migrar.

**Contraste con el proyecto.** El árbol de decisión se cierra en dos preguntas, como en el programa: no hay más de 50 M vectores
y Postgres ya está en el stack.

| El artículo dice | Aquí |
|---|---|
| ¿Más de 50 M vectores? | No: 1.214 chunks hoy; un cliente real tendría decenas o cientos de miles |
| Razón 1: alineamiento con el stack (backend de negocio en Postgres) | Se cumple por otro camino. Nuestro backend de negocio simulado usa SQLite, no Postgres; el que ya opera Postgres es el propio servicio IA: seis tablas (`ingestion_jobs`, `pseudonym_mappings`, `forget_audit_log`, `vector_forget_pending`, `documents` y `chunks`) |
| Razón 2: joins transaccionales con clientes, sectores, fechas e importes | Posible, no usado. El cliente está seudonimizado y no hay tabla de clientes en el servicio IA; sector, fechas y horas viajan en `metadata` (JSONB con índice GIN). Es el ajuste A4 |
| Razón 3: búsqueda híbrida con `tsvector` y `ts_rank` | No la hay. BM25 solo existe en la evaluación (`app/rag/analysis/bm25.py`), y en la sesión 7 la híbrida no siempre ganó |
| Razón 4: escala, dos órdenes de magnitud bajo cualquier techo | Sí, con margen: ni siquiera hace falta índice ANN todavía |
| Capa de acceso que permita migrar | Sí: los servicios reciben el almacén como `Protocol` (`VectorStore`, `SearchStore`); pgvector y SQLAlchemy solo viven en `app/persistence/` |
| Techo de pgvector: índice fuera de `shared_buffers` | Lejos: 1.214 vectores de 1536 dimensiones ocupan unos 7,5 MB |

**Ajustes candidatos nuevos** (no implementados):

| Id | Ajuste | Valor | Coste |
|---|---|---|---|
| A5 | Búsqueda híbrida en Postgres: `tsvector` + `ts_rank` combinados con la distancia coseno en una consulta | Es la tercera razón del programa para pgvector | Medio. Solo si una medición con el golden de la sesión 7 muestra mejora; cambia el ranking, no el contrato |

A1 se amplía: el párrafo del README explicaría también la elección (las dos preguntas del árbol) y cuándo dejaría de ser pgvector.

## Fase 3 · Anatomía de un índice vectorial: HNSW, IVFFlat y DiskANN (incorporada)

**Conocimiento.** `memory/19-bases-de-datos-vectoriales.md` suma la sección «Algoritmos de indexación», con los comandos y valores
copiados tal cual del artículo: el sequential scan como línea base; IVFFlat (`lists ≈ sqrt(rows)`, `probes ≈ sqrt(lists)`, training y
degradación con inserciones); HNSW (capas, `m`, `ef_construction`, `ef_search` y el `CREATE INDEX` del programa); DiskANN
(pgvectorscale, `USING diskann`); la tabla de cuándo gana cada uno; las tres clases de operadores; y `EXPLAIN ANALYZE` con el plan
esperado y las tres causas de un `Seq Scan`. Los nombres `hnsw.ef_search` e `ivfflat.probes`, con `SET` y `SET LOCAL`, se comprobaron en
el README de pgvector. Cinco prácticas más en `docs/insights.md`.

Lo que el programa usará, literal:

```sql
CREATE INDEX chunks_embedding_idx ON chunks USING hnsw (embedding vector_cosine_ops)
WITH (m = 16, ef_construction = 128); -- ef_search se configura por sesión con SET
```

**Contraste con el proyecto.**

| El artículo dice | Aquí |
|---|---|
| Tabla `chunks`, columna `embedding`, operador `<=>` y clase `vector_cosine_ops` | Coincide: `chunks.embedding` es `vector(1536)` y `ranking_statement` ordena por `cosine_distance` (`<=>`). El índice tendría que ser `vector_cosine_ops` |
| Forma de la consulta: `SELECT … embedding <=> :query AS distance … ORDER BY … LIMIT k` | La nuestra añade `WHERE embedding IS NOT NULL` y ordena por la distancia etiquetada. Hay que confirmar con `EXPLAIN ANALYZE` que esa forma usa el índice |
| Hasta unos pocos miles de vectores, sequential scan | Con 1.214 vectores estamos en esa franja: el índice HNSW no es necesario por rendimiento hoy. Un cliente real, con decenas o cientos de miles, cae en la franja de HNSW |
| Corpus que crece: HNSW, no IVFFlat | Nuestro corpus crece con cada ingesta: si hay índice, HNSW |
| `ef_search` por sesión o por consulta con `SET` / `SET LOCAL` | La búsqueda ya corre en una transacción `REPEATABLE READ` (`_SqlSnapshot`): un `SET LOCAL hnsw.ef_search` cabría ahí sin tocar la conexión |
| Tres causas de `Seq Scan`: operador, filtros selectivos, vacuum | Operador: alineado. Filtros: solo `embedding IS NOT NULL`. Vacuum: a tener en cuenta si el índice se crea en una migración sobre datos existentes |

**Ajustes candidatos** (no implementados):

| Id | Ajuste | Valor | Coste |
|---|---|---|---|
| A2 (precisado) | Test `postgres` que, con el índice creado, compruebe que `EXPLAIN` de `ranking_statement` dice `Index Scan using chunks_embedding_idx`, y que la clase sea `vector_cosine_ops` | Cierra el antipatrón del operador y comprueba que nuestra forma de consulta usa el índice | Bajo-medio |
| A3 (precisado) | Barrer `ef_search` entre 10 y 200 con las consultas de `query_examples.py` y el golden: recall frente al sequential scan (verdad de fondo) y latencia | Elegir `ef_search` con datos propios | Medio. Pide más vectores que 1.214 para que se note |
| A6 | Migración con el índice HNSW del programa (`chunks_embedding_idx`, `vector_cosine_ops`, `m = 16`, `ef_construction = 128`) y `ef_search` configurable por `SET LOCAL` | Deja el proyecto listo para la franja de HNSW | Medio. Con 1.214 filas no mejora la latencia; esperar al directo (fase 5), que es donde el curso lo crea |

## Fase 4 · Diseño del esquema y búsqueda semántica (incorporada)

**Conocimiento.** `memory/19-bases-de-datos-vectoriales.md` suma la sección «Esquema y búsqueda semántica en pgvector», con el SQL
copiado tal cual: el esquema `documents`/`chunks`, las cinco decisiones del esquema, las tres métricas (tabla, fórmulas y rangos), el
caso de los embeddings normalizados de OpenAI, el antipatrón operador frente a operator class (con el ejemplo alineado de 4.82 ms y el
desalineado de 8 234 ms), el `CREATE INDEX` y la consulta del programa, las tres causas de un `Seq Scan` en orden de frecuencia y la
consulta de tres capas con `hnsw.iterative_scan` (pgvector 0.8). Seis prácticas más en `docs/insights.md`.

**Una corrección al artículo, comprobada en la documentación de PostgreSQL.** El artículo dice que el índice GIN sobre `metadata`
acelera `WHERE metadata->>'sector' = 'fintech'`. El GIN por defecto sobre `jsonb` solo indexa `@>`, `?`, `?|`, `?&`, `@?` y `@@`: esa
consulta no lo usa. Para usarlo, el filtro se escribe `metadata @> '{"sector": "fintech"}'`, o se crea un índice de expresión sobre
`(metadata->>'sector')`. Está anotado en la memoria junto a la frase del artículo, sin borrarla.

**Contraste con el proyecto.**

| El artículo dice | Aquí |
|---|---|
| Esquema `documents` / `chunks` (DDL del programa) | Igual, columna por columna (migración `0003`): tipos, `DEFAULT NOW()`, `JSONB DEFAULT '{}'`, `ON DELETE CASCADE`, `vector(1536)` nullable y `created_at`. Añadimos `source_path` único (el 409), índices sobre `document_id` y `chunk_type`, y el GIN sobre `chunks.metadata` |
| Consulta del programa: `SELECT id, document_id, chunk_type, content, metadata, embedding <=> :query_vector AS distance … ORDER BY embedding <=> :query_vector LIMIT :k` | `ranking_statement` genera exactamente esa consulta, con `<=>` en el `SELECT` y en el `ORDER BY`, más `WHERE chunks.embedding IS NOT NULL` |
| Coseno con embeddings normalizados | Sí: `<=>`; `tests/test_embeddings.py` comprueba que las tres métricas ordenan igual |
| `vector(1536)` fijo; un modelo nuevo, columna nueva | Fijo en la migración y en el ORM. Además, la huella del índice en `metadata` impide mezclar modelos |
| `embedding` nullable, ingesta atómica en el ejercicio | Igual: nullable, y documento más chunks en una transacción |
| Sin índice vectorial en el ejercicio previo | Igual |
| GIN sobre `metadata` para filtrar | El GIN está en `chunks.metadata`; la metadata del documento (sector, tipo de proyecto, `valid_from`) está en `documents.metadata`, que no tiene GIN. Y el README dice que con el GIN «se consulta por cualquier clave»: solo es cierto con `@>` |
| `ANALYZE chunks` tras cargas grandes | `query_examples.py` carga 127 documentos de golpe y no lanza `ANALYZE`; con 1.214 filas no importa, con un índice HNSW sí |

**Ajustes candidatos** (no implementados):

| Id | Ajuste | Valor | Coste |
|---|---|---|---|
| A4 (precisado) | Si se añaden filtros a `/search`, escribir los de `documents.metadata` con `@>` y darles índice (GIN en `documents.metadata` o índices de expresión para rangos como horas o importes) | Que los filtros no caigan a seq scan | Medio. Cambia el contrato |
| A6 (precisado) | Con el índice HNSW, `ANALYZE chunks` después de la carga masiva | Estadísticas al día para el planificador | Bajo |
| A7 | Corregir en el README la frase «con índice GIN, se consulta por cualquier clave»: con `@>` | Que lo escrito sea cierto | Bajo: una frase |

## Fase 5 · Del prototipo a producción: tuning, monitorización y techo de pgvector (incorporada)

**Conocimiento.** `memory/19-bases-de-datos-vectoriales.md` suma la sección «Del prototipo a producción», con comandos y cifras tal cual:
- **Sizing:** la regla del ~80 % (que el índice quepa en memoria), 5 µs frente a 100 µs por salto, 6.144 bytes por vector, índice HNSW de
  2× a 3× los vectores y RAM ≥ 1,5 × (vectores + índice).
- **Parámetros de Postgres:** `shared_buffers`, `effective_cache_size` y `work_mem`, con sus defaults, la línea de `docker-compose.yml`
  para 32 GB y la construcción del índice (`maintenance_work_mem`, `max_parallel_maintenance_workers`, `shm_size` y `CONCURRENTLY`).
- **Cifras de 2026** para 100K, 1M y 5M vectores.
- **`halfvec`** con su `CREATE INDEX`.
- **Monitorización:** `pg_stat_user_indexes`, `pg_stat_statements` y el ciclo `VACUUM ANALYZE` / `REINDEX INDEX CONCURRENTLY` / `ANALYZE`
  con su cadencia.
- **Las tres señales objetivas de migración.**

Seis prácticas más en `docs/insights.md`.

**Una corrección al artículo, comprobada en la documentación de pgvector.** El artículo dice que, con el índice de expresión
`((embedding::halfvec(1536)) halfvec_cosine_ops)`, las consultas siguen usando `<=>` sin cambios porque el planificador aplica el cast
solo. La documentación escribe la consulta con el mismo cast (`ORDER BY embedding::halfvec(3) <-> '[1,2,3]'`): un índice de expresión
solo se usa si la consulta repite la expresión. También de la documentación: HNSW indexa `vector` hasta 2.000 dimensiones y `halfvec`
hasta 4.000.

**Contraste con el proyecto.**

| El artículo dice | Aquí |
|---|---|
| Sizing: 6.144 bytes por vector; índice 2×–3× | 1.214 vectores ≈ 7,5 MB; un índice HNSW, unos 15–22 MB. Cabe de sobra en los 128 MB por defecto de `shared_buffers`. Ninguna señal de migración se acerca |
| Parámetros de producción (`shared_buffers`, `effective_cache_size`, `work_mem`, `maintenance_work_mem`) y `shm_size` | `estimator-postgres` arranca con los defaults y sin `shm_size`. Correcto para desarrollo; para producción, no |
| `CREATE INDEX CONCURRENTLY` en producción | Postgres no permite `CONCURRENTLY` dentro de un bloque de transacción, y Alembic ejecuta cada migración en una: crear el índice así desde una migración exige un bloque de autocommit. Con 1.214 filas, un `CREATE INDEX` normal tarda poco |
| `halfvec` desde el día uno | La columna es `vector(1536)`. Un índice `halfvec` obligaría a que `ranking_statement` ordenase por `embedding::halfvec(1536) <=> ...` |
| `pg_stat_user_indexes` (`idx_scan`, `last_idx_scan`, PG 16+) y `pg_stat_statements` | Usamos `pgvector/pgvector:pg16`: la vista y sus columnas existen. `pg_stat_statements` no está activada. La observabilidad del proyecto es Langfuse, no Logfire |
| Mantenimiento: bloat de actualizaciones y borrados; `VACUUM ANALYZE` | El derecho al olvido borra documentos y chunks (en cascada). Postgres no elimina físicamente una fila al hacer `DELETE`: queda como tupla muerta hasta que `VACUUM` recupera el espacio. Hoy `forget` no lanza `VACUUM` |
| El directo: HNSW y su impacto, tres métricas, híbrida, tuning | Coincide con los ajustes A3, A5 y A6 |

**Ajustes candidatos nuevos** (no implementados):

| Id | Ajuste | Valor | Coste |
|---|---|---|---|
| A8 | Después de un olvido, `VACUUM ANALYZE` de `chunks` y `documents` | Mantenimiento: que las tuplas muertas del olvido no esperen al autovacuum. No es una garantía de borrado físico (ni del WAL ni de las copias); eso se decide con el responsable de privacidad | Bajo |
| A9 | Comprobación de uso del índice con la consulta de `pg_stat_user_indexes` (en `preflight_s08` o un script) | Detecta el bug del operador en minutos (`idx_scan = 0`) | Bajo. Tiene sentido con el índice de A6 |
| A10 | Variante `halfvec` del índice (con el cast también en `ranking_statement`), midiendo recall frente a `vector` | Es lo que el artículo pone por defecto para producción | Medio. Depende de A6 y A3 |
| A11 | Perfil de producción de Postgres: `-c shared_buffers=… -c effective_cache_size=… -c work_mem=… -c maintenance_work_mem=…`, `shm_size` y `pg_stat_statements` | Para el día del despliegue | Bajo, pero no aporta nada en desarrollo: solo si se despliega |

A6 se precisa: si el índice se crea desde una migración y se quiere `CONCURRENTLY`, va en un bloque de autocommit; después,
`ANALYZE chunks`.

## Fase 6 · Directo de la sesión 8 (incorporada)

**Material.** La rama `session_08_live` del repositorio del curso añade cinco scripts de medición (`measure_baseline`,
`sweep_ef_search`, `compare_indexes`, `report_index_sizes` e `insert_synthetic_chunks`), seis SQL (`sql_s08/01` a `05` y `99`), el cast
a `halfvec` en la consulta del repositorio y parámetros de desarrollo para Postgres en el compose. Está recogido en
`memory/19-bases-de-datos-vectoriales.md`, sección «Cómo se ajusta y se mide en el directo de la sesión 8», con tres prácticas más en
`docs/insights.md`.

**El entregable posterior al directo**, según el README de esa rama:
1. Repositorio actualizado: índice `halfvec` activo, parámetros de tuning en el compose y consultas de monitorización en el README.
2. Un documento corto con los números del barrido de `ef_search` propio y la decisión razonada del valor adoptado.

**Contraste con el proyecto.**

| El directo hace | Aquí |
|---|---|
| Inserta 30.000 chunks sintéticos en la tabla `chunks` real | No se puede copiar tal cual: un chunk sin la huella del índice en `metadata` hace que `/search` responda `index_identity_mismatch`, y además se saltaría la comprobación de procedencia del corpus. Hay que medir en una base de datos de pruebas aparte |
| Mide contra la BBDD con su `ChunkStore`, no contra `/search` | Igual: nuestra consulta es `ranking_statement`, y se puede medir tal cual en la base de pruebas |
| Las 5 consultas de `query_examples.py` como benchmark | Nuestro `query_examples.py` tiene 10 consultas, en español y de nuestro dominio |
| Postgres con `shm_size: 1gb` y cinco parámetros `-c` | `estimator-postgres` arranca con los valores por defecto |
| La consulta ordena por el cast a `halfvec` | `ranking_statement` ordena por `embedding <=> …`, sin cast |

## Fase 7 · Ajuste de pgvector con pruebas registradas (propuesta)

**Objetivo.** Elegir la configuración de pgvector y de Postgres con números propios, dejarlos registrados y que unos tests impidan
cambiarla sin volver a medir. Cubre el entregable del directo y los ajustes A2, A3, A6, A8, A9 y A10.

**Una salvedad honesta.** Con los 1.214 chunks reales, el índice no hace falta por rendimiento: el sequential scan tarda ~15 ms. El ajuste
se hace para la escala que tendría un cliente real (decenas o cientos de miles de chunks) y se mide a esa escala.

### Cómo se mide

- **Base de pruebas aparte**, `estimador_bench`, en el mismo contenedor de Postgres (misma versión, misma configuración) y con el mismo
  esquema (migraciones de Alembic). Los datos de desarrollo y sus invariantes (huella, procedencia, olvido) no se tocan.
- **Corpus de pruebas con embeddings reales**, como en el directo:
  - Los 1.214 chunks reales, copiando sus vectores de la base de desarrollo (sin coste).
  - Chunks sintéticos generados con plantillas de nuestro dominio (fases, roles, tecnologías, sectores), en español, embebidos con
    `text-embedding-3-small` a través de la caché de vectores del proyecto (repetir no vuelve a pagar).
  - Dos escalas: **30.000** (la del curso) y **100.000** (la primera fila de la tabla del artículo 5, para contrastar con sus cifras:
    ~1 GB, < 2 min, p95 de 2–5 ms).
- **Consultas:** las 10 de `query_examples.py` más 20 consultas sintéticas que no están en el corpus. Se embeben una vez, fuera de los
  tiempos.
- **Verdad de fondo:** `ranking_statement` con `SET LOCAL enable_indexscan = off` (exacto, recall 1,0). Se mide la misma consulta que usa
  la API.
- **Métricas por configuración:** recall@5 y recall@10 frente a la verdad de fondo (media y mínimo por consulta); latencia p50, p95 y p99
  sobre 5 mediciones tras 1 calentamiento; tiempo de construcción; tamaño del índice (`pg_relation_size`); plan (`Index Scan` o `Seq Scan`)
  y lecturas de disco (`EXPLAIN (ANALYZE, BUFFERS)`: `shared hit` frente a `shared read`).

### Experimentos

| Id | Pregunta | Qué se compara |
|---|---|---|
| E1 | ¿Desde qué escala compensa el índice? | Sequential scan frente a HNSW, en 1.214, 30.000 y 100.000 chunks |
| E2 | ¿Qué `ef_construction`? | 64, 128 y 200 con `m = 16`: tiempo de construcción, tamaño y recall |
| E3 | ¿Qué `ef_search`? | Barrido 10, 20, 40, 80, 120 y 200 con la regla del directo: el menor cuyo recall llega a `min(0.99, mejor − 0.005)` |
| E4 | ¿`vector` o `halfvec`? | Los dos índices en paralelo: tamaño, construcción, solape del top-k y latencia |
| E5 | ¿Afectan los parámetros de construcción? | `maintenance_work_mem` 64 MB frente a 512 MB, y `max_parallel_maintenance_workers` 0 frente a 2: tiempo de construcción |
| E6 | ¿Qué parámetros de servidor? | Defaults frente al perfil de desarrollo del directo (`shm_size`, `shared_buffers`, `effective_cache_size`, `work_mem`, `maintenance_work_mem`): latencia, `shared read` y ratio tamaño del índice / `shared_buffers`. Exige recrear el contenedor; los datos del volumen se conservan |
| E7 | ¿Se usa el índice? | `EXPLAIN` con `<=>` frente a `<->` e `idx_scan` antes y después (el antipatrón, medido en nuestro esquema) |

`m` se queda en 16: el artículo 3 pide no tocarlo sin haber medido que el recall no llega con los demás parámetros agotados. Solo si E3 no
alcanza 0,99 con `ef_search = 200`, se añade `m = 32`.

### Cómo se registran

- **Resultados:** `experiments/pgvector/<fecha>/results.json` y un CSV por experimento, con el entorno de cada corrida (versión de
  PostgreSQL y de pgvector, parámetros `SHOW`, CPU y memoria del contenedor, tamaño del corpus, commit) para que se pueda repetir y comparar.
- **Documento de decisión:** `docs/tuning-pgvector.md`, el segundo entregable del directo: las tablas, la decisión de cada parámetro con
  su motivo (qué recall se gana y qué latencia se paga) y lo que no se mide (por ejemplo, la concurrencia).
- **Script:** `scripts/tune_pgvector.py`, repetible, que crea la base de pruebas, carga el corpus, corre los experimentos y escribe los
  resultados. Sin servidor HTTP.

### Tests que sostienen el ajuste (después de aplicarlo)

- **La configuración sale de la prueba registrada.** Un test lee el último `results.json` y comprueba que el `ef_search` configurado es el
  recomendado por la regla y que su recall registrado llega al umbral. Si alguien cambia el valor sin volver a medir, el test falla.
- **El índice es el decidido** (`postgres`): existe, con su operator class (`halfvec_cosine_ops` o `vector_cosine_ops`) y con `m` y
  `ef_construction` en sus `reloptions`.
- **La consulta de la API usa el índice** (`postgres`): `EXPLAIN` de `ranking_statement` con `SET LOCAL enable_seqscan = off` dice
  `Index Scan using <índice>`. Si se usa `halfvec`, comprueba también que la consulta lleva el cast.
- **`ef_search` se aplica** en la transacción de la búsqueda (`SHOW hnsw.ef_search` dentro de ella).
- **Los parámetros del servidor** están en el compose (como ya comprueba `preflight_s08` con el servicio).

### Fases de implementación

| Fase | Qué | Coste |
|---|---|---|
| 7.1 | `scripts/tune_pgvector.py` y la base de pruebas, sin tocar la app. Probado primero con un corpus pequeño. **Hecha** | Sin gasto |
| 7.2 | Corrida completa de E1–E7 y `docs/tuning-pgvector.md` con las decisiones. **Hecha**: 0,087 USD | ~0,10–0,15 USD de embeddings (≈ 130.000 textos cortos, unos 6 M de tokens; se cachean) |
| 7.3 | Aplicar las decisiones: migración del índice (tras la carga, con `ANALYZE`), cast en `ranking_statement` si gana `halfvec`, `SET LOCAL hnsw.ef_search` desde la configuración, parámetros y `shm_size` en el compose, `VACUUM ANALYZE` tras el olvido y la consulta de monitorización en `docs/configuracion.md` | Sin gasto |
| 7.4 | Los tests de arriba, `preflight_s08` ampliado, revisión externa y batería de `AGENTS.md` | Sin gasto |

### Resultado de la fase 7.1

- **Script:** `scripts/tune_pgvector.py` con el paquete `scripts/pgvector_bench/` (métricas, textos y embedder, base de pruebas,
  experimentos E1–E7 e informe). Tests: `tests/test_tune_pgvector.py` (35, sin BBDD) y `tests/test_tune_pgvector_postgres.py` (de punta a
  punta sobre `estimador_bench_test`).
- **Salvaguardas comprobadas:** solo escribe en bases `*_bench` o `*_bench_test` (lo verifica en cada conexión); la base de desarrollo se
  abre en solo lectura y sigue con sus 1.214 chunks y sin índices nuevos; sin `--allow-spend` se niega a embeber lo que no esté en caché;
  los vectores falsos no se pueden mezclar con los reales y sus resultados llevan el aviso de que no sirven para decidir.
- **Primera corrida con vectores reales** (`experiments/pgvector/20261206T101452Z/`, 1.184 chunks y 30 consultas apartadas): a esta escala
  el planificador elige `Seq Scan` por su cuenta aunque haya índice; forzado, el HNSW va 1,85× más rápido (p50 2,65 ms frente a 4,91 ms).
  `ef_search = 20` sale ★; el índice `halfvec` ocupa la mitad (4,51 MB frente a 9,01 MB) con el mismo recall. `<->` contra el índice de
  coseno da `Seq Scan` e `idx_scan` no sube. Con los defaults, el índice es el 7 % de `shared_buffers` y no hay lecturas de disco.
- **Hallazgo para la 7.2:** la construcción de HNSW no es determinista. En dos corridas, el recall de `ef_search = 10` dio 0,953 y 0,987,
  y la ★ cayó una vez en 10 y otra en 20. La 7.2 repetirá cada construcción varias veces e informará media y mínimo antes de decidir.

### Resultado de la fase 7.2

Decisiones en [tuning-pgvector.md](tuning-pgvector.md): índice HNSW `halfvec_cosine_ops` sobre `(embedding::halfvec(1536))` con `m = 16`
y **`ef_construction = 200`** (no 128: con 128 las consultas reales no llegan a 0,99), **`hnsw.ef_search = 120`**, la consulta con el mismo
cast y el perfil de servidor del directo en el compose (sin `shm_size`, la construcción en paralelo falla). Corridas en
`experiments/pgvector/`: 30.000 y 100.000 chunks con los valores por defecto, 100.000 con el perfil del directo y las cuatro
configuraciones de `halfvec`. Gasto: 0,087 USD.

**Para la 7.3:** el test que ata la configuración a la prueba tiene que leer la corrida de la configuración elegida
(`experiments/pgvector/20261206T175351Z/`).

### Resultado de la fase 7.3

Aplicado y comprobado sobre la base de desarrollo:
- **Migración `0005`:** `chunks_embedding_halfvec_idx`, HNSW `halfvec_cosine_ops`, `m = 16`, `ef_construction = 200`. Se crea con
  `CONCURRENTLY` en un bloque autocommit y le sigue `ANALYZE`; Alembic pasa a una transacción por migración.
- **Consulta:** `ranking_statement` ordena por el cast a `halfvec`.
- **`HNSW_EF_SEARCH = 120`:** se aplica con `set_config` dentro de la transacción de la búsqueda.
- **Compose:** el perfil del directo, verificado con `SHOW shared_buffers` = 512MB y `/dev/shm` de 1 GB.
- **Olvido:** lanza `VACUUM (ANALYZE)`.
- **Documentación:** ADR 0013, README («Por qué un índice HNSW `halfvec`» y la consulta de monitorización), `docs/configuracion.md`
  y la especificación del almacén vectorial.
- **Preflight y tests:** `preflight_s08` comprueba índice, perfil y migración. Ya hay tests de que el índice tiene su operator class y sus
  parámetros, de que la consulta lo usa con el sequential scan desactivado, de que `ef_search` se aplica solo dentro de la búsqueda, del
  `VACUUM` tras el olvido y de la migración en las dos direcciones.

Con los 1.214 chunks, el planificador elige el sequential scan por su cuenta, como era de esperar.

**Lo que queda para la 7.4:** el test que ata `HNSW_EF_SEARCH` a la corrida registrada (`experiments/pgvector/20261206T175351Z/`), la
revisión externa y el commit.

### Resultado de la fase 7.4

- `tests/test_pgvector_decision.py` ata `HNSW_EF_SEARCH` y los parámetros de la migración 0005 a la corrida registrada
  (`experiments/pgvector/20261206T175351Z/`), y recalcula su ★ con la regla del directo. Probado: con `ef_search = 80` falla.
- Revisión externa (GPT-Sol): 18 hallazgos, 17 arreglados con su test. El que no aplicaba pedía incluir los resultados, que van en el commit.
  Los tres críticos: la copia de los presupuestos reales que quedaba en la base de pruebas (fuera del alcance del olvido), la salvaguarda
  del nombre de la base y el índice que una migración interrumpida dejaba inválido.
- Antes del commit, los resultados registrados se pasaron a rutas relativas: llevaban rutas locales del equipo.

## Fase 8+ (pendiente)

Cada una seguirá el mismo esquema: tema en `memory/` (ampliando el archivo 19 o uno nuevo si el tema lo pide), prácticas en
`docs/insights.md`, contraste y ajustes candidatos. El directo (fase 5) es el que más probablemente traiga ajustes de código: índice
HNSW con `vector_cosine_ops`, `halfvec`, barrido de `ef_search` y medición de recall.

## Fases de implementación (por definir)

Cuando el material esté completo, se eligen los ajustes y se planifican aquí con su criterio de hecho y su verificación. Batería
mínima de cada una, según `AGENTS.md`: `check_structure`, ruff y pytest siempre; si toca el almacén vectorial,
`preflight_s08` y `pytest -m postgres`; antes del commit, revisión externa.
