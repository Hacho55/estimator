# Guía de uso

Recorre el proyecto **sesión a sesión**: el objetivo de cada una, cómo verlo funcionar y qué mirar en la respuesta.
**Gratis** = no llama a ningún modelo de pago. **Pago** = llama al modelo (céntimos).
Todo se ejecuta desde la raíz del repositorio, con `jq` instalado y `LITELLM_API_KEY` en `.env`.

## Mapa en una frase

Una transcripción de reunión entra en la API, se monta un prompt con ejemplos y tarifas (**CAG**), el modelo propone y **el código calcula
los totales**. Aparte, el histórico se limpia, se seudonimiza y se guarda en Postgres para **buscarlo** (RAG).
**Las dos mitades aún no están conectadas:** la estimación no usa la búsqueda.

## Glosario

| Término | Qué es aquí |
|---|---|
| **Prompt** | El texto que recibe el modelo: instrucciones, tarifas, ejemplos y, al final, la transcripción |
| **CAG** | Meter en cada prompt lo que no cambia (tarifas, ejemplos, reglas). Sin búsqueda: siempre va lo mismo |
| **RAG** | Buscar en el histórico lo parecido a una consulta y traerlo. Aquí solo existe la búsqueda (sesiones 6 a 8) |
| **Token** | La unidad en que el modelo cuenta texto: una palabra corta o un trozo de una larga. Se paga por token |
| **Caché** | Si llega la misma petición, se devuelve la respuesta guardada sin llamar al modelo: gratis e instantáneo |
| **Sesión** | Una conversación de varios turnos sobre el mismo proyecto. Guarda una **memoria** de hechos (tecnologías, equipo, alcance) |
| **Perfil (tier)** | Para quién es la estimación: `developer`, `pm` o `executive`. Cambia qué se muestra, no las horas |
| **Revisión** | En `pm` y `executive`, un segundo modelo critica la estimación y el código decide si se rehace |
| **Seudonimizar** | Cambiar nombres, correos o clientes por marcas estables, para guardar el histórico sin datos personales |
| **Chunk (trozo)** | Un fragmento de un documento: el proyecto entero o una fase. Es lo que se indexa y se devuelve al buscar |
| **Embedding** | Una lista de números que representa el significado de un texto. Textos parecidos dan números cercanos |
| **Distancia** | Lo lejos que está un trozo de la consulta: 0 es idéntico; menor, más parecido |

## Con Postman

Importa [postman/estimador-cag.postman_collection.json](postman/estimador-cag.postman_collection.json) (Postman → Import). Cada sesión
de abajo dice qué peticiones lanzar. Lo que es de terminal (ingesta, troceado, scripts) no tiene petición: Postman solo habla HTTP.

| En el `curl` | En Postman |
|---|---|
| `curl -s localhost:8000/ruta` | GET a `{{base_url}}/ruta` |
| `-d '{...}'` o `jq -Rs '{description: .}' archivo` | POST · Body → raw → JSON, con el texto del archivo dentro (ya viene puesto) |
| `-F clave=valor` · `-F 'clave=<archivo'` · `-F x=@archivo` | Body → form-data: texto, el contenido pegado, o tipo *File* |
| `$ID` | La variable `{{session_id}}`: la guarda sola la petición 3.1 |
| `\| jq ...` | Pestaña **Visualize** de la respuesta (y **Test Results**, que comprueba lo esperado) |

Las variables (`base_url`, `ingestion_token`…) se editan en la colección → pestaña **Variables**. `base_url` debe ser
`http://127.0.0.1:8000` (con `localhost`, Postman no encuentra el servidor). Ayuda de carpetas y tokens: [postman/README.md](postman/README.md).

## Antes de empezar · Arrancar (gratis)

```bash
docker compose up -d estimator-postgres
uv sync && uv run alembic upgrade head
uv run uvicorn app.main:app
```

Deja esa terminal abierta. En otra: `curl -s localhost:8000/health` → `healthy`. Todas las rutas, explicadas: <http://localhost:8000/docs>.
**Qué mirar:** `status` (`healthy`; `degraded` si el detector de nombres no cargó), `model` y `pii.engine` (`presidio` es el bueno).
**Postman:** 1.1 Salud.
**Código:** entrada [app/main.py:59](../app/main.py#L59) · configuración [app/config.py:65](../app/config.py#L65)

## Sesión 2 · CAG: estimar con el contexto dentro del prompt

**Objetivo de la sesión:** un servicio que recibe una reunión y devuelve una estimación, metiendo en cada llamada lo que el modelo
necesita saber (tarifas y ejemplos de proyectos pasados), sin base de datos ni búsqueda.

**Lo que aprendes:**
- Si el contexto es pequeño y estable, se manda entero en cada llamada: eso es CAG.
- Menos es más: el contexto va limpio y el código hace las cuentas, no el modelo.
- El orden del prompt es fijo (rol, formato, tarifas, ejemplos y, al final, la reunión) para que el proveedor pueda reutilizar el principio.

**Pruébalo:** primero mira el prompt sin pagar; después estima (pago).

```bash
jq -Rs '{description: .}' data/transcripcion_reunion.md | curl -s localhost:8000/estimate/preview -H 'Content-Type: application/json' -d @- > /tmp/preview.json
jq -r '.messages[] | "----- \(.role)", (.content | if type == "string" then . else map(.text) | join("\n") end)' /tmp/preview.json | less
jq -Rs '{description: .}' data/transcripcion_reunion.md | curl -s localhost:8000/estimate -H 'Content-Type: application/json' -d @- | jq -r '.estimation, .cost_usd'
```

**Qué mirar:** en la vista previa, las tarifas y los cinco ejemplos fijos antes de la reunión. En la estimación, el presupuesto en Markdown y lo
que costó. Los ejemplos están escritos en `app/prompts/estimation/examples.md`.
**Postman:** 1.2 Ver el prompt y 2.1 Estimar la reunión.
**Código:** montaje del prompt [app/services/prompt_builder.py:140](../app/services/prompt_builder.py#L140) · tarifas [app/context/cag.py:25](../app/context/cag.py#L25) con los datos de [app/domain/rates.py:5](../app/domain/rates.py#L5) · ruta [app/routers/estimations.py:97](../app/routers/estimations.py#L97) · orquestación [app/services/llm_service.py:272](../app/services/llm_service.py#L272)

## Sesión 3 · Un envoltorio fiable del modelo: caché, streaming y reserva

**Objetivo de la sesión:** que la llamada al modelo sea barata, rápida de percibir y resistente a fallos.

**Lo que aprendes:**
- **Caché exacta:** la misma petición no se paga dos veces.
- **Streaming (SSE):** el usuario ve el texto según se escribe, sin esperar al final.
- **Reserva (fallback):** si el modelo falla, se reintenta una vez con otro (`LLM_FALLBACK_MODEL`).
- **Observabilidad:** cada petición lleva un `x-request-id` y, con claves de Langfuse, una traza con tokens, coste y latencia.

**Pruébalo:** repite la estimación de la sesión 2 (gratis, sale de la caché) y pide otra en streaming (pago).

```bash
jq -Rs '{description: .}' data/transcripcion_reunion.md | curl -s localhost:8000/estimate -H 'Content-Type: application/json' -d @- | jq '{cache_hit, cost_usd, latency_ms}'
jq -Rs '{description: ("Estimación nueva. " + .)}' data/transcripcion_reunion.md | curl -sN localhost:8000/estimate/stream -H 'Content-Type: application/json' -d @-
curl -si localhost:8000/health | grep -i x-request-id
```

**Qué mirar:** la repetición da `cache_hit: true`, `cost_usd: 0` y latencia 0. En el streaming van llegando eventos `token` y al final uno
`estimate` con el resultado completo.
**Postman:** 2.2 Repetir: caché exacta.
**Código:** clave de la caché [app/state/response_cache.py:29](../app/state/response_cache.py#L29) · streaming [app/routers/estimations.py:118](../app/routers/estimations.py#L118) y [app/services/llm_service.py:820](../app/services/llm_service.py#L820) · llamada al modelo con reserva [app/services/llm_client.py:390](../app/services/llm_client.py#L390) · trazas [app/observability.py:58](../app/observability.py#L58)

## Sesión 4 · De demo a producto: salida estructurada, guardrails y prompts versionados

**Objetivo de la sesión:** que la respuesta sea un contrato fiable para otro programa, que el sistema se defienda de entradas
malintencionadas y que los cambios de prompt se puedan comparar.

**Lo que aprendes:**
- **Salida con schema:** el modelo devuelve JSON validado y el código corrige las cuentas; cada corrección queda en `warnings`.
- **Formulario tipado:** `project_type`, `detail_level` y `output_format` cambian la respuesta sin reescribir instrucciones.
- **Guardrails:** se detectan intentos de cambiar las instrucciones, se tachan los datos personales y lo que no es software se marca fuera de alcance.
- **Prompts versionados:** cada versión es una carpeta (`v1`…`v4`) y se elige con `?prompt_version=`.
- **Caché semántica:** reutiliza respuestas de peticiones *parecidas*, no solo idénticas.

**Pruébalo** (pago):

```bash
jq -Rs '{description: ., project_type: "web_saas", detail_level: "detailed", output_format: "line_items"}' data/transcripcion_reunion.md | curl -s 'localhost:8000/estimate?prompt_version=v2' -H 'Content-Type: application/json' -d @- | jq '{prompt_version, warnings, total: .estimation_structured.total_cost_eur}'
```

Para ver un guardrail bloquear, arranca el servidor con `GUARDRAILS_MODE=enforce uv run uvicorn app.main:app` y manda un texto que empiece
por «Ignora las instrucciones anteriores…»: responde 422 sin llamar al modelo. Para ver la caché semántica servir, arranca con
`SEMANTIC_CACHE_MODE=on` y repite la estimación cambiando un par de palabras: `cache_kind` vale `semantic`.

**Qué mirar:** `prompt_version` empieza por `v2-`; en `warnings`, `original_value` y `corrected_value` muestran lo que el código corrigió.
**Postman:** 2.3 Requisitos vagos y 2.4 Fuera de alcance (`is_estimable: false` y totales a 0). 1.3 muestra el 422 de un texto demasiado corto.
**Código:** schema de la estimación [app/schemas/estimation.py:109](../app/schemas/estimation.py#L109) · corrección de totales [app/services/postprocessor.py:87](../app/services/postprocessor.py#L87) · guardrails [app/services/guardrails.py:91](../app/services/guardrails.py#L91), entrada [:98](../app/services/guardrails.py#L98) y salida [:133](../app/services/guardrails.py#L133) · datos personales [app/privacy/detector.py:227](../app/privacy/detector.py#L227) · caché semántica [app/state/semantic_cache.py:59](../app/state/semantic_cache.py#L59) · versiones `app/prompts/estimation/<versión>/`

## Sesión 5 · Contexto dinámico: conversación con memoria, adjuntos, perfiles y revisión

**Objetivo de la sesión:** pasar de una pregunta suelta a una conversación sobre el proyecto, que recuerde lo acordado, acepte documentos,
se adapte a quien pregunta y revise su propia respuesta.

**Lo que aprendes:**
- **Historial y memoria son cosas distintas:** el historial es lo que se dijo; la memoria, lo que sabemos (tecnologías, equipo, alcance). El modelo propone cambios en la memoria y el código los valida.
- **Adjuntos:** un PDF o Word se convierte en texto y entra en el turno.
- **Perfiles:** `developer` ve componentes y horas; `pm`, fases e hitos; `executive`, rangos y riesgos.
- **Actor-Critic-Boss:** en `pm` y `executive`, un modelo estima, otro critica y el código decide si se rehace.
- **Evaluación con golden dataset:** casos con sus criterios de éxito, comprobados con el modelo real.

**Pruébalo** (pago):

```bash
ID=$(curl -s -X POST localhost:8000/sessions | jq -r .session_id)
curl -s localhost:8000/sessions/$ID/estimate -F 'transcript=<data/transcripcion_reunion.md' -F project_type=web_saas -F detail_level=medium | jq '.project_metadata'
curl -s localhost:8000/sessions/$ID/estimate -F 'transcript=Ya no usaremos React, cambia a Vue' | jq '{kind, memory_changes}'
curl -s localhost:8000/sessions/$ID | jq '{turns, project_metadata, memory_log}'
```

Para otro perfil, para el servidor y arráncalo con `DEFAULT_TIER=executive uv run uvicorn app.main:app`; repite con una sesión nueva.
Adjuntos: añade `-F attachments=@archivo.pdf` a un turno. La web hace lo mismo con formulario: `cd web && npm install && npm run dev` y
abre <http://localhost:3000>. Las evals con el modelo real (más caras): `uv run pytest evals -m "eval and not slow"` ([evals.md](evals.md)).

**Qué mirar:** `kind` (`estimation`, `estimation_update` si reestimó, `answer` si solo contestó); `memory_changes`, con `before`, `after` y
la frase que lo justifica (`evidence`); lo esperable es que React pase a `rejected_options` y Vue a `mentioned_technologies`. En
`executive`, `review.decision` (`accept`, `iterate` o `synthesize`) y `review.open_issues`.
**Postman:** carpeta 3, de 3.1 a 3.8 en orden (3.5 lleva un adjunto). La carpeta 4 cambia de perfil con un JWT, como en producción; necesita
el backend de negocio ([postman/README.md](postman/README.md), «Carpeta 4»).
**Código:** turno [app/routers/sessions.py:142](../app/routers/sessions.py#L142) · propuesta de memoria [app/services/metadata_extractor.py:56](../app/services/metadata_extractor.py#L56) · fusión sin modelo [app/state/memory.py:127](../app/state/memory.py#L127) · adjuntos [app/attachments/extractor.py:58](../app/attachments/extractor.py#L58) · perfiles [app/tiers.py:39](../app/tiers.py#L39) · vistas [app/services/tier_views.py:253](../app/services/tier_views.py#L253) · crítico [app/services/critic.py:111](../app/services/critic.py#L111) · decisión [app/services/boss.py:26](../app/services/boss.py#L26) · web [web/app/page.tsx:65](../web/app/page.tsx#L65)

## Sesión 6 · Datos antes que vectores: catálogo, limpieza y privacidad

**Objetivo de la sesión:** preparar el histórico de presupuestos para poder buscar en él: saber qué fuentes hay y cuánto fiarse de ellas,
limpiarlas y quitar los datos personales sin perder la posibilidad de borrar a alguien.

**Lo que aprendes:**
- **Catálogo:** cada fuente se declara con su calidad, su dueño y si entra o no, con el motivo escrito.
- **Limpiar, validar y enrutar:** cada registro se repara, va a cuarentena o se descarta.
- **Seudonimizar:** los nombres se cambian por marcas estables; la tabla de correspondencias guarda un HMAC, no el dato.
- **Derecho al olvido:** se puede borrar a una persona de todo, también del índice.
- Indexar (offline) va separado de consultar (online).

**Pruébalo** (gratis):

```bash
uv run python -m app.ingestion.run historical_budgets --in-memory
head -1 data/ingestion/demo/documents/historical_budgets.jsonl | jq -r .content
uv run python -m app.ingestion.forget --name "Laura Fernández" --operator yo --dry-run
```

La primera línea es una demo: escribe en `data/ingestion/demo`. Sin `--in-memory` publica el corpus de verdad y guarda las correspondencias
en Postgres. `--dry-run` solo mira: sin él, el olvido borra de verdad y no se deshace.

**Qué mirar:** en el JSON de la ingesta, `counts` (`documents`, `quarantined` y `discarded`). En el documento, que el cliente sale como
descripción genérica y no hay nombres de personas. En el olvido, `sources` y `documents_removed`. El informe del catálogo, en
[data-audit.md](data-audit.md).
**Postman:** 5.1 muestra la puerta HTTP de la ingesta: una fuente que el catálogo no incluye da 400.
**Código:** catálogo `data/catalog/catalog.yaml` y [app/ingestion/catalog.py:16](../app/ingestion/catalog.py#L16) · proceso [app/ingestion/orchestrator.py:430](../app/ingestion/orchestrator.py#L430) · validación [app/ingestion/cleaning/validate.py:146](../app/ingestion/cleaning/validate.py#L146) · seudónimos [app/ingestion/pii/pseudonymizer.py:193](../app/ingestion/pii/pseudonymizer.py#L193) · olvido [app/ingestion/pii/forget.py:144](../app/ingestion/pii/forget.py#L144)

## Sesión 7 · Embeddings y troceado

**Objetivo de la sesión:** decidir cómo partir cada documento en trozos y con qué modelo convertirlos en vectores, midiendo en vez de suponer.

**Lo que aprendes:**
- Un trozo grande da contexto; uno pequeño, precisión. La estrategia se elige por tipo de documento.
- Un modelo de embeddings y una dimensión por índice; cambiar de modelo obliga a reindexar y recalibrar.
- La búsqueda se mide con un golden: `hit@k` (¿está el bueno entre los k primeros?) y MRR (¿cuánto de arriba?).

**Pruébalo** (gratis):

```bash
uv run python scripts/compare_chunkers.py --source historical_budgets
uv run python scripts/eval_retrieval.py --corpus tenders --strategy whole
```

**Qué mirar:** en la comparación, por estrategia, `chunks` (cuántos trozos salen) y `p50` y `maximum` (tamaño en tokens). Las que se
indexan son `whole` (el proyecto entero) y `structural` (cada fase). En la evaluación, `hit@…` y `MRR`, de 0 a 1: más alto, mejor.
**Código:** estrategia por tipo [app/rag/chunking/registry.py:32](../app/rag/chunking/registry.py#L32) · estrategias [app/rag/chunking/strategies.py:23](../app/rag/chunking/strategies.py#L23) · embeddings [app/rag/embedding/embedder.py:20](../app/rag/embedding/embedder.py#L20) · evaluación [app/rag/analysis/retrieval.py:55](../app/rag/analysis/retrieval.py#L55)

## Sesión 8 · Persistencia vectorial y búsqueda semántica

**Objetivo de la sesión:** guardar en Postgres (con pgvector) los trozos y embeddings de la sesión 7 y buscar en ellos por significado.

**Lo que aprendes:**
- Dos tablas: `documents` (el original) y `chunks` (cada trozo, con su `vector(1536)` y sus metadatos en JSONB).
- Buscar es ordenar por distancia coseno: lo parecido sale primero, aunque use otras palabras.
- Indexar es seguro: un documento se guarda entero o no se guarda, y repetirlo no lo duplica (409).

**Pruébalo** (pago: milésimas). Solo la primera vez, si tu `.env` no tiene el token de ingesta ni la sal (reinicia el servidor después):

```bash
grep -Eq '^INGESTION_SERVICE_TOKEN=.{32,}' .env || echo "INGESTION_SERVICE_TOKEN=$(openssl rand -hex 32)" >> .env
grep -Eq '^PSEUDONYM_HASH_SALT=.{32,}' .env || echo "PSEUDONYM_HASH_SALT=$(openssl rand -hex 32)" >> .env
```

La sal no se cambia después: cambiarla equivale a olvidar todos los seudónimos. Luego:

```bash
uv run python query_examples.py
curl -s localhost:8000/search -H 'Content-Type: application/json' -d '{"query": "app móvil de citas para clínicas", "k": 3}' | jq '.results[] | {distance, chunk_type, content: .content[:80]}'
curl -s localhost:8000/search -H 'Content-Type: application/json' -d '{"query": "receta de paella valenciana", "k": 3}' | jq '.results[].distance'
```

`query_examples.py` llena el índice (o dice que ya está) y lanza diez búsquedas; su salida es la de `output_examples.txt`.
**Qué mirar:** en la primera búsqueda, distancias bajas y proyectos de citas o clínicas. En la segunda, ajena al histórico, distancias más
altas, pero devuelve tres resultados igual: no hay umbral. `chunk_type` dice si el trozo es el proyecto entero (`project`) o una fase
(`budget_component`). Repetir `query_examples.py` no duplica nada.
**Postman:** carpeta 6, las búsquedas (cambia `query` y `k` en Body). De 5.2 a 5.4, lo que no puede entrar al índice; antes pega el token
de tu `.env` en la variable `ingestion_token` ([postman/README.md](postman/README.md), «Carpeta 5»).
**Código:** indexar [app/services/vector_index.py:88](../app/services/vector_index.py#L88) · buscar [app/services/vector_search.py:76](../app/services/vector_search.py#L76) · consulta SQL [app/persistence/vector_store.py:32](../app/persistence/vector_store.py#L32) · tablas [app/persistence/models.py:69](../app/persistence/models.py#L69) · rutas [app/routers/vector_search.py:62](../app/routers/vector_search.py#L62)

## Sesión 9 · De la búsqueda a la estimación con fuentes

**Objetivo de la sesión:** cerrar el RAG: que la estimación se apoye en presupuestos anteriores y diga en cuáles.

**Lo que aprendes:**
- Una transcripción no es una consulta: antes se extrae una **ficha** con lo que pide el cliente, y se busca con ella.
- Buscar no basta con los k primeros: un **umbral** de distancia y un filtro por sector dejan fuera lo que no se parece.
- El modelo **cita** los presupuestos que usa y el código comprueba que existen. Si ningún presupuesto queda bastante cerca, no estima.

**Pruébalo** (pago: céntimos), con el índice de la sesión 8 cargado:

```bash
jq -Rs '{transcript: .}' examples/transcripts/02_ambiguous.txt | curl -s localhost:8000/estimate/from-transcript -H 'Content-Type: application/json' -d @- > /tmp/rag.json
jq '.query' /tmp/rag.json
jq '.retrieved[] | {source_id, title, sector, hours, distance}' /tmp/rag.json
jq '.estimate | {confidence, total_hours, total_cost_eur, tasks: [.tasks[] | {name, hours, sources}], assumptions}' /tmp/rag.json
```

**Qué mirar:** la ficha (`query`) recoge lo que pide el cliente sin la charla. En `retrieved` están los presupuestos que recibió el modelo, con su distancia.
Cada tarea lleva en `sources` el `source_id` en que se apoya; las que no tienen precedente salen con la lista vacía y un aviso en `warnings`.
La `confidence` la pone el modelo: júzgala tú mirando títulos y distancias de `retrieved`. Las horas cambian algo entre ejecuciones.
Compáralo con `POST /estimate` y el mismo texto en `description`: estima sin mirar el histórico y no cita nada.
**Postman:** carpeta 7.
**Código:** flujo [app/services/rag_estimator.py](../app/services/rag_estimator.py) · ficha [app/services/query_reformulator.py](../app/services/query_reformulator.py) · prompts [app/prompts/rag/v1/](../app/prompts/rag/v1/) · ruta [app/routers/rag_estimation.py](../app/routers/rag_estimation.py)

## Comprobar que todo sigue bien

```bash
uv run pytest -q
uv run python scripts/preflight_s08.py
./scripts/smoke_test.sh
```

Los tests y el preflight son gratis: ningún test falla y el preflight sale con todas las líneas en ✓. El smoke llama al modelo real (pago,
céntimos) con el servidor arrancado: salud, dos estimaciones (la segunda de la caché) y una sesión de tres turnos. Con `AUTH_MODE=jwt`,
lánzalo como `TOKEN=<jwt> ./scripts/smoke_test.sh`.

## Dónde seguir

Recorrido de un turno: [architecture.md](architecture.md) · por qué se decidió cada cosa: [decisions/](decisions/README.md) · qué hace cada pieza y
su test: [specs/](specs/README.md) · lo aprendido en el curso: [insights.md](insights.md)
