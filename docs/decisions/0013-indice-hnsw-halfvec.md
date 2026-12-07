# 0013 · Índice HNSW `halfvec` con la configuración medida

**Estado:** aceptada (sesión 8, después del directo). Amplía [ADR 0010](0010-almacen-vectorial.md), que dejaba la búsqueda sin índice
como línea base. Números: [tuning-pgvector.md](../tuning-pgvector.md). Plan: [plan-session-8-actualizacion.md](../plan-session-8-actualizacion.md), fase 7.

## Contexto

El ejercicio previo de la sesión 8 pide buscar sin índice vectorial; el directo añade un índice HNSW, lo pasa a `halfvec` y elige
`ef_search` con un barrido propio. Con nuestros 1.214 chunks reales, el sequential scan tarda unos 15 ms y el planificador ni siquiera
usa un índice. La configuración se midió, por eso, a la escala de un cliente real (30.000 y 100.000 chunks con embeddings reales) en una
base de pruebas aparte, con la peor de tres construcciones.

## Decisión

- **Índice** `chunks_embedding_halfvec_idx`: HNSW sobre `(embedding::halfvec(1536))` con `halfvec_cosine_ops`, `m = 16` y
  `ef_construction = 200` (migración `0005`, creado con `CONCURRENTLY` y seguido de `ANALYZE`). La columna sigue siendo `vector(1536)`.
- **Consulta:** ordena por `embedding::halfvec(1536) <=> :q`. Un índice de expresión solo se usa si la consulta repite la expresión.
- **`hnsw.ef_search = 120`**, configurable (`HNSW_EF_SEARCH`) y aplicado con `set_config(..., true)` en la transacción de la búsqueda.
- **Postgres** con el perfil de desarrollo del directo: `shm_size: 1gb`, `shared_buffers=512MB`, `effective_cache_size=1536MB`,
  `work_mem=64MB`, `maintenance_work_mem=512MB`, `max_parallel_maintenance_workers=2`.
- **Tras un olvido**, `VACUUM (ANALYZE)` de `chunks` y `documents`, como mantenimiento: las filas borradas quedan como tuplas muertas hasta el `VACUUM`. `VACUUM` deja reutilizable el espacio de las filas borradas y limpia el índice; no garantiza que los datos desaparezcan del disco (una instantánea abierta puede conservarlas, las páginas no se sobrescriben al momento) ni del WAL ni de las copias de seguridad, que tienen su propia retención.

Alternativas medidas: `vector` (el doble de tamaño, mismo recall), `ef_construction = 128` (las consultas reales no pasan de 0,85 de
recall@5 a 100.000), `m = 32` (mismo recall con un 48 % más de construcción) y los valores por defecto de Postgres (la construcción en
paralelo falla sin `shm_size`).

## Consecuencias

- La distancia devuelta por `/search` se calcula en media precisión.
- Cambiar el índice, el cast o `ef_search` obliga a volver a medir con `scripts/tune_pgvector.py`; un test ata `HNSW_EF_SEARCH` a la
  corrida registrada.
- Con el corpus actual el índice no aporta rendimiento: está para la escala esperada. Si el corpus real crece, conviene repetir la medición
  con datos reales en vez de sintéticos.
