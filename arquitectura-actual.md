# Diagnóstico arquitectónico — Sesión 09 (pre-work)

Estado del estimador al cierre de la sesión 8. Incluye qué hace con una transcripción cruda (`02_ambiguous.txt`), qué falla y cómo
evolucionaría para que la transcripción termine en una estimación apoyada en el histórico. Las observaciones van en español; los
comandos, los payloads y los nombres de campo, en inglés.

Una diferencia con el enunciado, para leer el resto: este repositorio **ya genera estimaciones** desde la sesión 2
(`POST /estimate`, `POST /sessions/{session_id}/estimate`), pero lo hace con contexto fijo (CAG: rol, tarifas y ejemplos fijos,
ADR 0006 y 0012). La recuperación de la sesión 8 (`POST /search`) es una isla aparte: nada la conecta con el generador.

---

## 1. Diagrama de la arquitectura actual

Tres capas. El servicio IA aparece un nivel más abajo. La línea discontinua roja marca **dónde acaba lo implementado** del lado del
histórico: `POST /search` devuelve chunks con distancias y ahí termina. No hay ninguna flecha de la búsqueda al generador.

```mermaid
flowchart TB
    subgraph FE["① Frontend — web/ (Next.js 15)"]
        UI["page.tsx · lib/session.ts<br/>formulario, sesión, vista por tier"]
    end

    subgraph BIZ["② Backend de negocio — business_backend/ (FastAPI, :8100, SQLite)"]
        AUTH["auth.py · users.tier → JWT"]
        BUD["budgets.py · exporta presupuestos"]
        ICL["ingestion_client.py (HTTP)"]
    end

    subgraph AI["③ Servicio IA — app/ (FastAPI, :8000)"]
        direction TB
        subgraph GEN["Generación (sesiones 2–5) · CAG"]
            R1["POST /estimate · /estimate/stream · /estimate/preview<br/>POST /sessions · GET /sessions/{id} · POST /sessions/{id}/estimate"]
            SVC["services/llm_service.py<br/>guardrails · prompt_builder · postprocessor<br/>critic + boss (tiers) · tier_views"]
            CAG["context/cag.py + prompts/estimation/vN<br/>tarifas y ejemplos fijos"]
            ST["state/ · memoria de sesión, caché exacta y semántica"]
            R1 --> SVC
            CAG --> SVC
            ST <--> SVC
        end
        subgraph OFF["Ingesta offline (sesión 6)"]
            R2["POST /ingestion/runs · GET /ingestion/jobs/{id}"]
            ING["ingestion/ · catálogo → loaders → parsers<br/>→ cleaning → pii (seudónimos HMAC)"]
            COR[("corpus limpio JSONL<br/>+ mapeos en Postgres")]
            R2 --> ING --> COR
        end
        subgraph RAG["Recuperación (sesiones 7–8)"]
            R3["POST /embeddings/ingest"]
            IDX["services/vector_index.py<br/>rag/chunking (whole-v1 · structural-v1)<br/>rag/embedding"]
            R4["POST /search"]
            VS["services/vector_search.py<br/>redact_pii → embed → k-NN"]
            PG[("Postgres + pgvector<br/>documents · chunks (1214)<br/>HNSW halfvec m=16, ef_search=120")]
            R3 --> IDX --> PG
            R4 --> VS --> PG
        end
        END(["FIN de lo implementado:<br/>lista de chunks + distance"])
        VS -.-> END
    end

    LLM["LiteLLM (externo)<br/>chat + text-embedding-3-small · 1536d"]

    UI -- "login demo" --> AUTH
    UI -- "JWT · transcripción (≤ 40 000 car.)" --> R1
    ICL -- "dispara la ingesta" --> R2
    BUD -. "export de históricos" .-> ING
    COR -- "por id (scripts/query_examples.py)" --> R3
    SVC --> LLM
    IDX --> LLM
    VS --> LLM

    style END stroke:#c00,stroke-width:2px,stroke-dasharray: 6 4
```

Quién llama a cada ruta hoy:
- `/sessions*` y `/estimate/preview`: el frontend.
- `/ingestion/*`: el backend de negocio.
- `/embeddings/ingest`: `scripts/query_examples.py`, con un token de servicio.
- `/search`: solo Swagger, Postman o un script. Ningún cliente de negocio la usa.

---

## 2. Trace anotado de `02_ambiguous.txt`

Preparación desde una base vacía. En `.env` (sin publicar valores) hacen falta `LITELLM_API_KEY`, `LITELLM_BASE_URL`,
`PSEUDONYM_HASH_SALT` e `INGESTION_SERVICE_TOKEN`, y `AUTH_MODE=off` en local; con `AUTH_MODE=jwt`, se exporta `ESTIMATOR_JWT`.
La ingesta offline registra el corpus en esa base y `query_examples.py` lo indexa (127 presupuestos, 1214 chunks):

```bash
docker compose up -d estimator-postgres
```

```bash
uv run alembic upgrade head
```

```bash
uv run python -m app.ingestion.run historical_budgets
```

```bash
uv run python scripts/query_examples.py
```

Un único comando hace los tres pasos y guarda la salida cruda en
[`experiments/s09-trace/02_ambiguous.json`](experiments/s09-trace/02_ambiguous.json). Es solo un cliente: monta la app en el mismo
proceso, o va por red si se define `ESTIMATOR_BASE_URL`, y no cambia el servicio. Si Presidio no está disponible, o la búsqueda
recortada no devuelve resultados, falla sin sobrescribir el JSON.

```bash
uv run python scripts/trace_s09.py examples/transcripts/02_ambiguous.txt \
  --output experiments/s09-trace/02_ambiguous.json --probe-k 50
```

### Paso 1 — Embeber la transcripción completa

El script hace lo mismo que `/search` antes de embeber: tacha la PII con Presidio (`redact_pii`) y llama a
`llm_client.embed_many` con el modelo configurado en local. En esta corrida, en proceso, ese modelo coincide con el del índice
(`metadata.index.model` de los resultados). Si se va por red con `ESTIMATOR_BASE_URL`, el script no comprueba que coincidan.

```bash
jq '.step1_embedding' experiments/s09-trace/02_ambiguous.json
```

```json
{
  "pii_engine": "presidio",
  "pii_entities": ["PERSON"],
  "chars": 2854,
  "model": "openrouter/openai/text-embedding-3-small",
  "dimensions": 1536,
  "norm": 1.000247,
  "first_component": -0.007354736328125,
  "last_component": 0.01387786865234375,
  "input_tokens": 895,
  "cost_usd": null
}
```

> **Qué muestra el paso 1.** Una reunión de 5 minutos con cinco necesidades distintas (tienda online, puntos de fidelización,
> panel con gráficas, pago con tarjeta y correo de confirmación) queda reducida a **un solo vector** de 1536 componentes de
> norma ≈ 1. Ese vector es el "significado medio" de la conversación, incluida la charla ("mi mujer me dice que parezco del siglo
> pasado"). Presidio tachó a Rubén (`PERSON`).
>
> Dos detalles:
> - El proxy no informa del coste (`cost_usd: null`).
> - Al repetir la ejecución, la primera componente pasó de `-0.007434…` a `-0.007354…`. El proveedor no es determinista en la
>   4.ª cifra, y las distancias del paso 2 varían en la misma medida.

### Paso 2 — Búsqueda semántica (top-5)

**2a. La transcripción entera, tal cual:**

```bash
jq '.step2_search_full' experiments/s09-trace/02_ambiguous.json
```

```json
{
  "status": 422,
  "summary": "HTTP 422 error=validation_error",
  "body": {
    "error": "validation_error",
    "detail": "query: String should have at most 2000 characters"
  }
}
```

> **El sistema rechaza la entrada real.** El contrato de `/search` (`SearchRequest.query`, `max_length=2000`) está pensado para
> consultas cortas. La transcripción tiene 2854 caracteres.

**2b. Los primeros 2000 caracteres** (recorte en el cliente: `text[:2000]`). Se pierde todo lo que viene después de
`[00:03:40] … ¿Tenéis volumen previsto,`: España o Francia, el correo de confirmación y "decidme un número".

```bash
jq '.step2_search_first_chars.body | {k, search_time_ms, results: [.results[] | {chunk_id, document_id, chunk_type, distance,
  content, metadata: (.metadata | {title, sector, project_type, hours, level, component, authority})}]}' \
  experiments/s09-trace/02_ambiguous.json
```

Extracto de la respuesta de `POST /search`: `metadata` se reduce a los campos que se comentan y se omite `query`. La respuesta
íntegra se ve con `jq '.step2_search_first_chars.body' experiments/s09-trace/02_ambiguous.json`.

```json
{
  "k": 5,
  "search_time_ms": 579,
  "results": [
    {
      "chunk_id": 791,
      "document_id": 84,
      "chunk_type": "project",
      "distance": 0.42348987319761444,
      "content": "Portal web de click and collect.\nSector: retail. Tipo de proyecto: web.\n\nCliente: Tienda online con decenas de referencias activas.\nDesarrollo de una plataforma web para click and collect. Condicionante principal: sincronización de stock con tienda. El firmante actúa con DNI 99204279N.\nTecnologías: React, Angular, Shopify.\nFase Descubrimiento: Análisis y arquitectura (backend).\nFase Diseño: Diseño de interfaz y prototipos (ux_ui).\nFase Frontend: Maquetación e interfaz de usuario (frontend).\nFase Backend: API y lógica de negocio (backend), Gestión de usuarios y permisos (fullstack).\nFase Calidad: Pruebas funcionales y de aceptación (qa).\nFase Despliegue: Entornos y despliegue continuo (devops).\nFase Gestión: Gestión del proyecto (pm).\nRiesgos: Dependencia de un tercero para la integración; Picos de carga no previstos en producción; Retrasos en la entrega de accesos y credenciales por parte del cliente; Disponibilidad limitada del equipo del cliente para validaciones.\nSuposiciones: El cliente aporta los datos iniciales en CSV; Un solo idioma (español); No incluye hosting ni licencias de terceros.",
      "metadata": { "title": "Portal web de click and collect", "sector": "retail", "project_type": "web", "hours": 264.0, "level": "document", "component": null, "authority": "signed" }
    },
    {
      "chunk_id": 831,
      "document_id": 88,
      "chunk_type": "project",
      "distance": 0.4330887474447114,
      "content": "MVP de click and collect.\nSector: retail. Tipo de proyecto: mvp.\n\nCliente: Cadena de tiendas con decenas de locales.\nDesarrollo de un producto mínimo viable para validar click and collect. Condicionante principal: pagos con Redsys.\nTecnologías: Supabase, Stripe, Redsys.\nFase Definición: Definición del alcance mínimo (pm).\nFase Diseño: Prototipo de interfaz (ux_ui).\nFase Desarrollo: Desarrollo del núcleo (fullstack), Autenticación y cuentas (fullstack).\nFase Calidad: Pruebas básicas (qa).\nFase Despliegue: Despliegue inicial (devops).\nRiesgos: La calidad de los datos de origen es inferior a la esperada; Cambios normativos durante el proyecto; Picos de carga no previstos en producción; Dependencia de un tercero para la integración.\nSuposiciones: Las validaciones del cliente se resuelven en un máximo de 3 días laborables; El cliente aporta los datos iniciales en CSV; Las dudas funcionales se envían a cabezasregina17@example.test.",
      "metadata": { "title": "MVP de click and collect", "sector": "retail", "project_type": "mvp", "hours": 884.0, "level": "document", "component": null, "authority": "signed" }
    },
    {
      "chunk_id": 1007,
      "document_id": 106,
      "chunk_type": "project",
      "distance": 0.4405167776089377,
      "content": "Cuadro de mando de gestor de contenidos.\nSector: medios. Tipo de proyecto: datos_bi.\n\nCliente: Profesional autónomo del sector medios de comunicación con 8 clientes recurrentes.\nDesarrollo de un cuadro de mando para analizar gestor de contenidos. Condicionante principal: picos de tráfico en eventos.\nTecnologías: dbt, Snowflake, Stripe.\nFase Datos: Modelado del almacén de datos (backend), Pipelines de carga (ETL) (backend), Carga histórica (backend).\nFase Visualización: Cuadros de mando (frontend).\nFase Diseño: Diseño de visualizaciones (ux_ui).\nFase Calidad: Validación de datos (qa).\nFase Infraestructura: Infraestructura de datos (devops).\nFase Gestión: Gestión del proyecto (pm).\nRiesgos: Cambios normativos durante el proyecto; Retrasos en la entrega de accesos y credenciales por parte del cliente.\nSuposiciones: Un solo idioma (español); Una única divisa (EUR); Las validaciones del cliente se resuelven en un máximo de 3 días laborables.",
      "metadata": { "title": "Cuadro de mando de gestor de contenidos", "sector": "medios", "project_type": "datos_bi", "hours": 272.0, "level": "document", "component": null, "authority": "signed" }
    },
    {
      "chunk_id": 839,
      "document_id": 88,
      "chunk_type": "budget_component",
      "distance": 0.44151139381290494,
      "content": "MVP de click and collect.\nSector: retail. Tipo de proyecto: mvp.\n\nSuposiciones: Las validaciones del cliente se resuelven en un máximo de 3 días laborables; El cliente aporta los datos iniciales en CSV; Las dudas funcionales se envían a cabezasregina17@example.test.",
      "metadata": { "title": "MVP de click and collect", "sector": "retail", "project_type": "mvp", "hours": 884.0, "level": "part", "component": "Suposiciones", "authority": "signed" }
    },
    {
      "chunk_id": 1055,
      "document_id": 111,
      "chunk_type": "project",
      "distance": 0.45021524643505295,
      "content": "MVP de gestor de contenidos.\nSector: medios. Tipo de proyecto: mvp.\n\nCliente: Grupo editorial con decenas de cabeceras.\nDesarrollo de un producto mínimo viable para validar gestor de contenidos. Condicionante principal: picos de tráfico en eventos. Reunión inicial con Adriana Aroca Barco, responsable de sistemas.\nTecnologías: Vercel, TypeScript, Stripe.\nFase Definición: Definición del alcance mínimo (pm).\nFase Diseño: Prototipo de interfaz (ux_ui).\nFase Desarrollo: Autenticación y cuentas (fullstack).\nFase Calidad: Pruebas básicas (qa).\nRiesgos: Cambios normativos durante el proyecto; Dependencia de un tercero para la integración.\nSuposiciones: Un solo idioma (español); Las validaciones del cliente se resuelven en un máximo de 3 días laborables; El cliente aporta los datos iniciales en CSV.",
      "metadata": { "title": "MVP de gestor de contenidos", "sector": "medios", "project_type": "mvp", "hours": 80.0, "level": "document", "component": null, "authority": "signed" }
    }
  ]
}
```

> **Distancias muy juntas.** Las cinco caen entre 0.423 y 0.450, y el top-50 llega hasta 0.4975: 0.074 entre el 1.º y el 50.º.
> Es una observación, no una prueba de que no exista un umbral útil. Para saberlo hacen falta juicios de relevancia sobre muchas
> consultas (el golden set del fallo 3), no uno. `/search` devuelve hasta k chunks con embedding, sin umbral de distancia; puede
> devolver cero si no hay vectores.

### Paso 3 — Lectura de los chunks devueltos

Los chunks no traen importes en euros. El único dato de presupuesto es `metadata.hours`, que **no aparece en el texto**: el
generador no lo vería si solo recibiera `content`.

| # | chunk · doc | Presupuesto histórico | Sector | ¿Relevante para Casa Castaño? |
|---|---|---|---|---|
| 1 | 791 · 84 | 264 h (total) | retail | **Parcial.** Es venta online con stock sincronizado con la tienda física, lo que más se parece. Pero es *click and collect* (recoger en tienda), no envío a domicilio, y no tiene pagos, fidelización ni panel. |
| 2 | 831 · 88 | 884 h (total) | retail | **Parcial.** Aporta el pago con tarjeta (Redsys/Stripe). Es un MVP de cadena con decenas de locales, una escala que no es la de una tienda familiar. 884 h frente a las 264 h del n.º 1 para un dominio parecido: sin más contexto, el rango no sirve para estimar. |
| 3 | 1007 · 106 | 272 h (total) | medios | **Solo por la forma.** Se parece al "panel con gráficas", pero es un cuadro de mando con almacén de datos (dbt, Snowflake) para un medio de comunicación. Rubén necesita un panel de pedidos y stock dentro de la tienda, no un proyecto de BI. |
| 4 | 839 · 88 | 884 h (es el total del doc 88, no de esta parte) | retail | **No.** Es la sección "Suposiciones" del mismo presupuesto que el n.º 2 ("datos iniciales en CSV", un correo seudónimo). Entra por frases genéricas y repite el documento 88. |
| 5 | 1055 · 111 | 80 h (total) | medios | **No.** Es un MVP de gestor de contenidos para un grupo editorial. Coincide en palabras genéricas (MVP, Stripe, autenticación), no en necesidad. |

**Balance honesto:** de cinco resultados, dos sirven a medias, uno solo por la forma y dos no sirven. Ninguno cubre la
fidelización ni el correo de confirmación, y no hay ningún presupuesto de alimentación o gourmet, porque ese sector no existe en el
corpus. El sondeo del top-50 (`jq '.probe_top50' experiments/s09-trace/02_ambiguous.json`) muestra que el presupuesto
**"Integración de fidelización de clientes con ERP y CRM"** (retail, 616 h, chunk 1036) **no aparece entre los 50 primeros**, aunque
la fidelización sí está dentro de los 2000 caracteres buscados (`[00:01:09]`).

---

## 3. Diagnóstico: cinco fallos identificados

### Fallo 1 — La entrada real no cabe en la búsqueda
- **Problema observado:** `POST /search` con la transcripción completa responde `422 query: String should have at most 2000 characters`
  (paso 2a). Al recortarla a 2000 caracteres se pierden el mercado (España o Francia), el correo de confirmación y la petición de
  cifra (paso 2b).
- **Causa probable:** el contrato de `/search` se diseñó para consultas cortas escritas por una persona. La transcripción llega a
  otra puerta (`/sessions/{id}/estimate`, hasta 40 000 caracteres) que no busca en el histórico.
- **Propuesta de solución:** no subir el límite, sino transformar antes de buscar. Un paso previo convierte la transcripción en
  consultas cortas (una por necesidad), y cada una cabe en el contrato.

### Fallo 2 — Un único vector para varias necesidades
- **Problema observado:** la búsqueda del paso 2b usa un solo embedding para los 2000 caracteres, que todavía contienen cuatro
  necesidades (venta online, fidelización, panel y pago). El top-5 lo dominan *click and collect* y cuadros de mando (paso 3), y el
  presupuesto de fidelización (chunk 1036, 616 h) no aparece ni en el top-50, aunque Rubén pide "algo de puntos, o un club" dentro
  de ese texto. El correo y el mercado ni siquiera llegaron a la búsqueda (fallo 1).
- **Causa probable (hipótesis):** el embedding del recorte del paso 2b promedia sus cuatro temas. Lo que ocupa más texto (vender online,
  el panel) pesa más, y la fidelización, que ocupa una frase, se diluye. La charla también entra en el promedio. Se confirmaría
  buscando la frase de fidelización sola, lo que ya sería reformular y queda fuera de este ejercicio.
- **Propuesta de solución:** extraer antes una lista estructurada de requisitos (funcionalidad, sector y tipo de proyecto) y buscar
  por requisito, para luego unir los resultados.

### Fallo 3 — Ranking sin filtros ni umbral: entra ruido
- **Problema observado:**
  - los puestos 4 y 5 no son relevantes (paso 3);
  - las cinco distancias caen en 0.423–0.450 y nada en la respuesta indica cuáles descartar;
  - en el top-50 aparecen secciones "Suposiciones" de varios presupuestos (839, 533, 801, 455…) que entran por frases repetidas
    en todo el corpus ("El cliente aporta los datos iniciales en CSV").
- **Causa probable:** `/search` hace un k-NN puro sobre todos los chunks:
  - no filtra por metadatos (`sector`, `project_type`, `chunk_type`) aunque los tiene;
  - no aplica umbral de distancia;
  - indexa con el mismo peso las partes de plantilla (Suposiciones, Riesgos) que las fases con horas.
- **Propuesta de solución:**
  - filtrar por los metadatos que salgan de la extracción (fallo 2);
  - aplicar un umbral mínimo de similitud;
  - indexar solo la parte con valor de estimación, o bajar su peso.
  - Medirlo con `data/corpus/retrieval_golden.yaml`, que ya relaciona 155 transcripciones sintéticas con sus presupuestos
    relevantes.

### Fallo 4 — El mismo presupuesto ocupa varios puestos
- **Problema observado:** el documento 88 sale dos veces en el top-5 (831, su chunk entero, y 839, su sección "Suposiciones"). En el
  top-50, el documento 84 aparece 7 veces y el 88 cuatro.
- **Causa probable:** el ranking es por chunk y el índice guarda dos vistas de cada presupuesto (`whole-v1` y `structural-v1`). Nada
  agrupa por `document_id`, así que un presupuesto parecido gasta varios huecos del top-k.
- **Propuesta de solución:** agrupar por documento (el mejor chunk de cada uno) antes de cortar en k, y devolver documentos
  distintos con sus partes relevantes debajo.

### Fallo 5 — La recuperación no llega al generador, y las horas no están en el texto
- **Problema observado:** el flujo termina en una lista de chunks con distancias (sección 1). El generador
  (`/sessions/{id}/estimate`) sí acepta la transcripción, pero estima con los ejemplos fijos del prompt y nunca consulta el histórico.
  Además, las horas solo están en `metadata.hours`. En los chunks de documento o de "Suposiciones" ese número es el total del
  presupuesto (839 muestra 884 h), y no aparece en `content`.
- **Causa probable:** son dos islas construidas en sesiones distintas. La generación es CAG desde la sesión 2 (ADR 0006 y 0012),
  y `/search` se cerró en la sesión 8 como endpoint autónomo. No existe un paso de aumentación que convierta resultados en contexto.
- **Propuesta de solución:** un constructor de contexto entre la búsqueda y el generador existente. Escribiría en el texto cada
  precedente con su título, sector y las fases recuperadas con sus horas (del metadato de cada fase; el total del presupuesto,
  etiquetado aparte), sin aritmética del modelo. Lo marcaría como dato y no
  como instrucción, y lo citaría en la respuesta. Así el generador actual pasa a estimar con precedentes reales.

### Otros
- **Huecos del corpus:** no hay sector de alimentación ni tipo de proyecto `ecommerce`; los 127 presupuestos se reparten en 14
  sectores y 8 tipos. Para Casa Castaño el sistema debería decir "no tengo precedentes de este sector" en vez de devolver medios de
  comunicación.
- **Seudónimos en el contexto:** los chunks traen datos personales seudonimizados que parecen reales (DNI 99204279N, un correo
  `@example.test`, "Adriana Aroca Barco"). La ingesta los sustituyó bien, pero no aportan nada a la estimación y llegarían al prompt.
  Conviene quitarlos al construir el contexto.
- **No determinismo del proveedor:** dos ejecuciones dan vectores que difieren en la 4.ª cifra. Las comparaciones de ranking deben
  tolerarlo.
- **Coste no informado:** el proxy devuelve `cost_usd: null` para los embeddings, así que el coste de la búsqueda no queda en la
  traza.
- **La transcripción es ambigua por naturaleza:** no hay volumen, presupuesto ni mercado cerrado. Ninguna búsqueda lo resuelve;
  hace falta que la estimación declare supuestos y preguntas abiertas.

---

## 4. Propuesta de evolución arquitectónica

Misma arquitectura de tres capas. En verde y con ★, lo **nuevo**; lo demás ya existe (sección 1). No se añade ninguna ruta: la
transcripción sigue entrando por `POST /sessions/{session_id}/estimate`, que pasa a usar el histórico.

```mermaid
flowchart TB
    subgraph FE["① Frontend — web/"]
        UI["formulario + sesión<br/>★ muestra precedentes citados"]
    end
    subgraph BIZ["② Backend de negocio — business_backend/"]
        AUTH["auth.py · JWT"]
    end
    subgraph AI["③ Servicio IA — app/"]
        direction TB
        R1["POST /sessions/{id}/estimate"]
        EXT["★ Extractor de requisitos<br/>transcripción → [{need, sector, project_type}]<br/>+ supuestos y preguntas abiertas"]
        RET["★ Recuperación por requisito<br/>1 consulta corta por need · filtros por metadatos<br/>umbral · agrupar por document_id"]
        VS["services/vector_search.py · k-NN pgvector existente<br/>★ filtro por metadatos en el SQL, antes del límite k"]
        PG[("pgvector · chunks")]
        CTX["★ Constructor de contexto<br/>fases recuperadas con sus horas · total aparte<br/>sin PII · citados · como dato"]
        SVC["services/llm_service.py<br/>guardrails · prompt (CAG) · postprocessor · critic/boss"]
        EVAL["★ Eval de recuperación<br/>retrieval_golden.yaml (155 transcripciones)"]
        R1 --> EXT --> RET --> VS --> PG
        RET --> CTX --> SVC
        R1 --> SVC
        EVAL -. mide .-> RET
    end
    LLM["LiteLLM"]
    UI -- JWT --> R1
    UI --> AUTH
    EXT --> LLM
    SVC --> LLM

    classDef new fill:#e6f4ea,stroke:#1e8e3e,stroke-width:2px
    class EXT,RET,CTX,EVAL new
```

> El **extractor de requisitos** (una llamada al modelo) convierte la transcripción en una lista estructurada:
> necesidades (tienda online, fidelización, panel, pagos, correo), sector y tipo si se deducen, y supuestos y preguntas abiertas.
> La **recuperación por requisito** lanza una consulta corta por necesidad contra `vector_search`, que filtra por metadatos en el
> SQL antes del límite (★); aplica un umbral, agrupa por `document_id` y devuelve precedentes distintos, o "sin precedentes". El
> **constructor de contexto** los escribe como texto citable (fases con sus horas, total aparte, sin PII) y los da al generador, que ya
> pone tarifas, formato y revisión. La **eval de recuperación** mide cada cambio con el golden set que ya existe. Fluye:
> transcripción → requisitos → precedentes con distancia → contexto → estimación citada. **La pieza más crítica es el
> extractor de requisitos:** desbloquea los fallos 1, 2 y parte del 3, y sin él todo lo demás sigue buscando con el vector medio de
> una charla. Es la que construiría primero.
