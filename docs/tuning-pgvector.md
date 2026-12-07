# Ajuste de pgvector

Qué configuración de índice y de Postgres usa el estimador, y con qué números se decidió. Las corridas están en
`experiments/pgvector/<fecha>/` (`results.json` con el entorno, un CSV por experimento y `report.md`) y se repiten con
`scripts/tune_pgvector.py`. Método y fases: [plan-session-8-actualizacion.md](plan-session-8-actualizacion.md), fase 7.

## Decisión

| Parámetro | Valor | Por qué |
|---|---|---|
| Índice | HNSW sobre `(embedding::halfvec(1536))` con `halfvec_cosine_ops` | La mitad de tamaño que `vector` (395 MB frente a 790 MB con 100.000 chunks), se construye unas 2 veces más rápido y da el mismo recall y la misma latencia (solape del top-5: 0,97) |
| Consulta | Ordena por `embedding::halfvec(1536) <=> :q` | Un índice de expresión solo se usa si la consulta repite la expresión |
| `m` | 16 | `m = 32` no aporta: con `ef_construction = 200` los dos llegan a recall 1,0, y `m = 32` construye un 48 % más lento (76,9 s frente a 51,8 s) con más latencia |
| `ef_construction` | **200**, no los 128 del programa | Con 128, las consultas reales no pasan de 0,85 de recall@5 (0,93 con `m = 32`) aunque se suba `ef_search` a 400; con 200 llegan a 1,0 |
| `hnsw.ef_search` | **120** | Es el ★ de la regla del directo (el menor cuyo recall@5 llega a `min(0.99, mejor − 0.005)`) en la peor de 3 construcciones: recall@5 = 1,0, p50 4,1 ms, p95 5,9 ms. Con 80, la peor construcción baja a 0,98; con 200, solo sube la latencia |
| Servidor | El perfil de desarrollo del directo: `shm_size: 1gb`, `shared_buffers=512MB`, `effective_cache_size=1536MB`, `work_mem=64MB`, `maintenance_work_mem=512MB`, `max_parallel_maintenance_workers=2` | Con los valores por defecto, la construcción en paralelo con 512 MB falla (`No space left on device`: la memoria compartida de Docker es de 64 MB). Con el perfil, las construcciones van unas 2 veces más rápidas y la primera consulta lee unas 2,3 veces menos bloques de disco, con el mismo recall |

Medido en una base aparte (`estimador_bench`), con los 1.214 chunks reales más chunks sintéticos de nuestro dominio, todos con
embeddings reales de `text-embedding-3-small`. Las consultas son las 10 de `query_examples.py` («reales») y 20 sintéticas que no
están en el corpus. La verdad de fondo es la misma consulta con `SET LOCAL enable_indexscan = off`. Cada índice se construyó 3 veces y
se decide con la peor, porque HNSW no da el mismo grafo dos veces.

## Lo medido

### ¿Desde qué tamaño compensa el índice? (E1)

| Corpus | Sin índice, p50 | HNSW, p50 | ¿Postgres usa el índice por su cuenta? |
|---|---|---|---|
| 1.184 chunks (reales) | 4,9 ms | 2,7 ms | No: prefiere el sequential scan |
| 31.214 | 84 ms | 3,0 ms (28×) | No |
| 101.214 | 123 ms | 3,5 ms (35×) | Sí |
| 101.214, perfil del directo | 148 ms | 2,8 ms (53×) | Sí |

El HNSW de E1 es `vector`, `m = 16`, `ef_construction = 128` y `ef_search = 40`, con el plan forzado; la configuración adoptada (`halfvec`, `ef_construction = 200`, `ef_search = 120`) dio p50 de 4,1 ms a 101.214 chunks (E3). Con el corpus real de hoy, el índice no hace falta por rendimiento. Se crea para la escala de un cliente real.

### Qué índice: las cuatro configuraciones (E3, `halfvec`, 101.214 chunks, perfil del directo)

| Configuración | Construcción | Tamaño | ★ `ef_search` | recall@5 de la peor construcción en el ★ |
|---|---|---|---|---|
| m=16, ef_construction=128 | 35,7 s | 395 MB | 200 | 0,94 |
| **m=16, ef_construction=200** | **51,8 s** | **395 MB** | **120** | **1,0** |
| m=32, ef_construction=128 | 60,8 s | 395 MB | 200 | 0,967 |
| m=32, ef_construction=200 | 76,9 s | 395 MB | 120 | 1,0 |

Barrido de la configuración elegida, recall@5 media / peor construcción:

| `ef_search` | Todas | Consultas reales | Consultas sintéticas | p50 / p95 |
|---|---|---|---|---|
| 40 (default de pgvector) | 0,96 / 0,95 | 0,87 / 0,84 | 1,0 / 1,0 | 3,7 / 5,1 ms |
| 80 | 0,993 / 0,98 | 0,98 / 0,94 | 1,0 / 1,0 | 4,1 / 5,7 ms |
| **120 ★** | **1,0 / 1,0** | **1,0 / 1,0** | **1,0 / 1,0** | **4,1 / 5,9 ms** |
| 200 | 1,0 / 1,0 | 1,0 / 1,0 | 1,0 / 1,0 | 4,6 / 6,5 ms |

Todos los fallos están en las consultas reales. Las sintéticas aciertan desde `ef_search = 40` en las cuatro configuraciones: los 1.214
chunks reales son una isla pequeña dentro de 100.000 sintéticos, y el grafo necesita más candidatos al construirse para llegar a ella.

A 31.214 chunks, con `vector`, `m=16` y `ef_construction=128`, el ★ fue `ef_search = 80` con recall 1,0.

### `vector` o `halfvec` (E4)

| Corpus | Tamaño `vector` / `halfvec` | Construcción `vector` / `halfvec` | recall@5 (peor) `vector` / `halfvec` | Solape del top-5 |
|---|---|---|---|---|
| 31.214 | 244 / 122 MB | 42 / 17 s | 0,987 / 0,98 | 0,99 |
| 101.214 | 790 / 395 MB | 200 / 114 s | 0,89 / 0,89 | 0,97 |
| 101.214, perfil del directo | 790 / 395 MB | 89 / 36 s | 0,90 / 0,89 | 0,97 |

La latencia es la misma en todos los casos. (En E4 los índices son `m=16`, `ef_construction=128` con `ef_search = 40`: de ahí el
recall bajo a 100.000.)

### Construcción del índice (E5, `vector`, 101.214 chunks)

| `maintenance_work_mem` · workers | Valores por defecto | Perfil del directo |
|---|---|---|
| 64 MB · 0 | 480 s | 408 s |
| 64 MB · 2 | 186 s | 159 s |
| 512 MB · 0 | 234 s | 219 s |
| 512 MB · 2 | **Falla**: `could not resize shared memory segment … No space left on device` | **89 s** |

Todas las construcciones avisan de que el grafo no cabe en `maintenance_work_mem` (con 512 MB, a partir de 78.025 tuplas): el índice
`vector` ocupa 790 MB. Para el de `halfvec` (395 MB) no se registraron los avisos de construcción: queda por comprobar si cabe.

### Memoria y disco (E6)

| Corpus y perfil | Índice / `shared_buffers` | Bloques leídos de disco en la primera consulta |
|---|---|---|
| 31.214, defaults (`vector`) | 1,90 | ~360 |
| 101.214, defaults (`vector`) | 6,18 | 345–461 |
| 101.214, directo (`vector`) | 1,54 | ~155 |

En la segunda ejecución de la misma consulta no se lee nada de disco. Con `halfvec` y el perfil del directo, el índice (395 MB) es el 77 %
de `shared_buffers` y el 26 % de `effective_cache_size`: la primera de las tres señales de migración del artículo 5 (índice > ~70 % de la
memoria de `shared_buffers` más la caché del sistema) queda lejos.

### El antipatrón, en nuestro esquema (E7)

Con un índice `vector_cosine_ops`, la consulta con `<=>` usa `Index Scan` e `idx_scan` sube; con `<->` es siempre `Seq Scan` (aunque se
fuerce el índice) e `idx_scan` no se mueve.

## Contraste con el artículo 5

Para 100.000 vectores, el artículo da ~1 GB de índice, menos de 2 minutos de construcción y un p95 de 2–5 ms. Aquí: 790 MB con `vector` y
395 MB con `halfvec`; 200 s de construcción con los valores por defecto y 89 s con el perfil del directo; p95 de 5–6 ms en la consulta SQL.

## Límites

- El corpus de 100.000 es un 99 % sintético (plantillas de nuestro dominio). Un cliente real tendría sobre todo presupuestos reales, más
  variados. Las consultas reales fueron las difíciles; conviene repetir la medición cuando haya más datos reales.
- 30 consultas, recall@5 y recall@10, una sola máquina (macOS, 10 CPU, Postgres 16 en Docker), sin concurrencia. Las latencias son de la
  consulta SQL; `/search` suma unos 400–600 ms de embeber la consulta.
- El coste de los embeddings (0,087 USD en total) es una estimación por tokens: LiteLLM no devolvió la cabecera de coste.

## Cómo repetirlo

Con el compose del repositorio, Postgres arranca con el perfil del directo: la corrida se etiqueta `directo`, y el script comprueba
que los valores efectivos del servidor coinciden con la etiqueta.

```bash
docker compose up -d estimator-postgres
uv run python scripts/tune_pgvector.py --real --synthetic 100000 --embedder openai --allow-spend --max-spend-usd 0.15 \
  --queries examples+synthetic:20 --experiments E3 --index-type halfvec --m 16 --ef-construction 200 --repeat 3 --server-profile directo
```

Para comparar con los valores por defecto, Postgres tiene que arrancar sin el bloque `command` ni `shm_size` del compose (un fichero
de override aparte) y la corrida se etiqueta `defaults`. Las corridas con `--real` borran al terminar la copia de los presupuestos
reales de la base de pruebas: esa copia no la alcanza el olvido.

Los vectores ya pagados están en `experiments/pgvector/.cache/`: repetir no vuelve a pagar. Sin `--allow-spend`, el script se niega a
embeber lo que no esté en caché.
