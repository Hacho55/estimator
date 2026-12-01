# Guía de uso

Diez pasos, en orden. **Gratis** = no llama a ningún modelo de pago. **Pago** = llama al modelo (céntimos).
Todo se ejecuta desde la raíz del repositorio, con `jq` instalado y `LITELLM_API_KEY` en `.env`. Las líneas son las del 2026-12-01.

## Mapa en una frase

Una transcripción de reunión entra en la API, se monta un prompt con ejemplos y tarifas (**CAG**), el modelo propone y **el código calcula
los totales**. Aparte, el histórico se limpia, se seudonimiza y se guarda en Postgres para **buscarlo** (RAG).
**Las dos mitades aún no están conectadas:** la estimación no usa la búsqueda.

## Con Postman

Importa [postman/estimador-cag.postman_collection.json](postman/estimador-cag.postman_collection.json) (Postman → Import). Cada paso de abajo dice qué
petición lanzar. Arrancar, la web y los pasos 7, 8 y 10 son de terminal: Postman solo habla HTTP.

Cómo leer un `curl` de esta guía en Postman:

| En el `curl` | En Postman |
|---|---|
| `curl -s localhost:8000/ruta` | GET a `{{base_url}}/ruta` |
| `-d '{...}'` o `jq -Rs '{description: .}' archivo` | POST · Body → raw → JSON, con el texto del archivo dentro (ya viene puesto) |
| `-F clave=valor` · `-F 'clave=<archivo'` · `-F x=@archivo` | Body → form-data: texto, el contenido pegado, o tipo *File* |
| `$ID` | La variable `{{session_id}}`: la guarda sola la petición 3.1 |
| `\| jq ...` | Pestaña **Visualize** de la respuesta (y **Test Results**, que comprueba lo esperado) |

Las variables (`base_url`, `ingestion_token`…) se editan en la colección → pestaña **Variables**. Ayuda de carpetas y tokens:
[postman/README.md](postman/README.md).

## 1 · Arrancar (gratis)

```bash
docker compose up -d estimator-postgres
uv sync && uv run alembic upgrade head
uv run uvicorn app.main:app
```

Deja esa terminal abierta. En otra: `curl -s localhost:8000/health` → `healthy`. Todas las rutas: <http://localhost:8000/docs>.
**Postman:** 1.1 Salud. Si sale `Could not get response`, el servidor no está arrancado o usa otro puerto: cambia `base_url`.
**Código:** entrada [app/main.py:28](../app/main.py#L28) · configuración [app/config.py:65](../app/config.py#L65)

## 2 · Ver el prompt sin pagar (gratis)

```bash
curl -s localhost:8000/context | jq '{examples_included, token_budget}'
jq -Rs '{description: .}' data/transcripcion_reunion.md | curl -s localhost:8000/estimate/preview -H 'Content-Type: application/json' -d @- | jq -r '.messages[0].content | if type == "string" then . else map(.text) | join("\n") end' | head -40
```

Verás qué ejemplos entran, cuántos tokens ocupan y el texto que recibiría el modelo.
**Postman:** 1.2 Contexto CAG y 1.3 Ver el prompt (Visualize). 1.4 muestra el 422 de un texto demasiado corto.
**Código:** montaje [app/services/prompt_builder.py:141](../app/services/prompt_builder.py#L141) · ejemplos [app/context/examples.py:8](../app/context/examples.py#L8) · tarifas [app/domain/rates.py:5](../app/domain/rates.py#L5) · plantillas `app/prompts/estimation/<versión>/`

## 3 · Estimar (pago)

```bash
jq -Rs '{description: .}' data/transcripcion_reunion.md | curl -s localhost:8000/estimate -H 'Content-Type: application/json' -d @- | jq -r '.estimation, .cost_usd'
```

Sale la estimación en Markdown y lo que costó. Los totales los pone el código, no el modelo.
**Postman:** carpeta 2. 2.1 estima; 2.2 repite y sale de la caché, gratis; 2.3 y 2.4, requisitos vagos y fuera de alcance.
**Código:** ruta [app/routers/estimations.py:83](../app/routers/estimations.py#L83) · orquestación [app/services/llm_service.py:308](../app/services/llm_service.py#L308) · llamada al modelo [app/services/llm_client.py:390](../app/services/llm_client.py#L390) · corrección de totales [app/services/postprocessor.py:87](../app/services/postprocessor.py#L87) · filtros de entrada [app/services/guardrails.py:98](../app/services/guardrails.py#L98)

## 4 · Conversar con memoria (pago)

```bash
ID=$(curl -s -X POST localhost:8000/sessions | jq -r .session_id)
curl -s localhost:8000/sessions/$ID/estimate -F 'transcript=<data/transcripcion_reunion.md' -F project_type=web_saas -F detail_level=medium | jq '.project_metadata'
curl -s localhost:8000/sessions/$ID/estimate -F 'transcript=Ya no usaremos React, cambia a Vue' -F project_type=web_saas -F detail_level=medium | jq '.memory_changes'
curl -s localhost:8000/sessions/$ID | jq '{turns, project_metadata, memory_log}'
```

El modelo propone cambios en la memoria; el código los valida. Adjuntos: añade `-F attachments=@archivo.pdf`.
**Postman:** carpeta 3, en orden de 3.1 a 3.6 (3.1 guarda `session_id`; en 3.5 elige el archivo en Body). 3.7 y 3.8, gratis: heredar memoria y el 409 de la sesión archivada.
**Código:** ruta [app/routers/sessions.py:119](../app/routers/sessions.py#L119) · propuesta [app/services/metadata_extractor.py:56](../app/services/metadata_extractor.py#L56) · fusión sin modelo [app/state/memory.py:127](../app/state/memory.py#L127) · adjuntos [app/attachments/extractor.py:58](../app/attachments/extractor.py#L58)

## 5 · Cambiar de perfil (pago)

Para el servidor (`Ctrl+C`), arráncalo así y repite el paso 4 con una sesión nueva:

```bash
DEFAULT_TIER=executive uv run uvicorn app.main:app
```

`developer` ve componentes y horas; `pm`, fases e hitos; `executive`, rangos y riesgos. `pm` y `executive` llevan revisión: un modelo critica y
el código decide si se repite.
**Postman:** con el servidor así, repite 3.1 y 3.2. La carpeta 4 hace lo mismo con el perfil dentro de un JWT, como en producción; necesita el backend
de negocio ([postman/README.md](postman/README.md), «Carpeta 4»).
**Código:** perfiles [app/tiers.py:42](../app/tiers.py#L42) · vistas [app/services/tier_views.py:253](../app/services/tier_views.py#L253) · crítico [app/services/critic.py:111](../app/services/critic.py#L111) · decisión [app/services/boss.py:26](../app/services/boss.py#L26) · bucle [app/services/review_loop.py:44](../app/services/review_loop.py#L44)

## 6 · La web (pago al estimar)

```bash
cd web && npm install && npm run dev
```

Abre la dirección que imprima (normalmente <http://localhost:3000>). Hace lo mismo que los pasos 4 y 5, con formulario.
**Código:** [web/app/page.tsx:66](../web/app/page.tsx#L66)

## 7 · Limpiar y seudonimizar el histórico (gratis)

```bash
uv run python -m app.ingestion.run historical_budgets --in-memory
head -1 data/ingestion/demo/documents/historical_budgets.jsonl | jq -r .content
```

185 documentos con los datos personales sustituidos. Es una demo: escribe en `data/ingestion/demo`. Sin `--in-memory` publica el corpus de verdad y guarda las correspondencias en Postgres.
**Postman:** este paso es de terminal. 5.1 enseña la puerta HTTP de la ingesta: una fuente fuera del catálogo da 400.
**Código:** proceso [app/ingestion/orchestrator.py:430](../app/ingestion/orchestrator.py#L430) · seudónimos [app/ingestion/pii/pseudonymizer.py:193](../app/ingestion/pii/pseudonymizer.py#L193) · fuentes permitidas `data/catalog/catalog.yaml`

## 8 · Trocear (gratis)

```bash
uv run python scripts/compare_chunkers.py --source historical_budgets
```

Compara estrategias. Las que se indexan: `whole` (proyecto entero) y `structural` (cada fase).
**Código:** cuál toca a cada tipo [app/rag/chunking/registry.py:32](../app/rag/chunking/registry.py#L32) · estrategias [app/rag/chunking/strategies.py:23](../app/rag/chunking/strategies.py#L23)

## 9 · Indexar y buscar (pago: milésimas)

Solo la primera vez, si tu `.env` no tiene el token de ingesta ni la sal de los seudónimos (reinicia el servidor después):

```bash
grep -Eq '^INGESTION_SERVICE_TOKEN=.{32,}' .env || echo "INGESTION_SERVICE_TOKEN=$(openssl rand -hex 32)" >> .env
grep -Eq '^PSEUDONYM_HASH_SALT=.{32,}' .env || echo "PSEUDONYM_HASH_SALT=$(openssl rand -hex 32)" >> .env
```

Solo añaden lo que falta o tiene menos de 32 caracteres; si queda una línea vacía antes, vale la última. La sal no se cambia después: cambiarla equivale a olvidar todos los seudónimos.

```bash
uv run python query_examples.py
curl -s localhost:8000/search -H 'Content-Type: application/json' -d '{"query": "app móvil de citas para clínicas", "k": 3}' | jq '.results[] | {distance, chunk_type, content: .content[:80]}'
```

Distancia menor = más parecido. Repetir no duplica: responde 409. Si Presidio falla, 503.
**Postman:** `query_examples.py` llena el índice desde la terminal; hazlo una vez. Luego:
- **Carpeta 6:** las búsquedas. Cambia `query` y `k` en Body y mira Visualize.
- **5.2 a 5.4:** lo que no puede entrar al índice. Antes pega el token de tu `.env` en la variable `ingestion_token` y prepara el archivo de 5.4 ([postman/README.md](postman/README.md), «Carpeta 5»).
**Código:** ingesta [app/services/vector_index.py:88](../app/services/vector_index.py#L88) · búsqueda [app/services/vector_search.py:50](../app/services/vector_search.py#L50) · consulta SQL [app/persistence/vector_store.py:27](../app/persistence/vector_store.py#L27) · tablas [app/persistence/models.py:69](../app/persistence/models.py#L69) · rutas [app/routers/vector_search.py:62](../app/routers/vector_search.py#L62)

## 10 · Olvidar a una persona y comprobar que todo sigue bien (gratis)

```bash
uv run python -m app.ingestion.forget --name "Laura Fernández" --operator yo --dry-run
uv run pytest -q
uv run python scripts/preflight_s08.py
uv run python scripts/eval_retrieval.py --corpus tenders --strategy whole
```

`--dry-run` solo mira. No lo quites salvo que quieras borrar de verdad: no se deshace.
**Postman:** este paso es de terminal.
**Código:** olvido [app/ingestion/pii/forget.py:144](../app/ingestion/pii/forget.py#L144) · evaluación [app/rag/analysis/retrieval.py:55](../app/rag/analysis/retrieval.py#L55) · quién puede importar a quién [tests/test_layers.py:25](../tests/test_layers.py#L25)

## Dónde seguir

Recorrido de un turno: [architecture.md](architecture.md) · por qué se decidió cada cosa: [decisions/](decisions/README.md) · qué hace cada pieza y
su test: [specs/](specs/README.md) · límites de la búsqueda: [session-8.md](session-8.md)
