# Plan de la sesión 6 (borrador por fases)

Este documento se construye por bloques. Cada bloque del material de la sesión aporta una
fase de contexto, y el plan definitivo se cierra cuando estén todas. Hasta entonces, el
§ Candidatos es provisional y no se implementa nada.

**Forma de trabajo.**
- El agente principal hace de director: lee, cruza lo medido, decide y escribe el plan.
- La implementación se delega por pasos a modelos más baratos, cada paso con un brief
  cerrado: archivos que toca, criterio de hecho y comandos de verificación.
- El director revisa cada entrega contra el plan antes de darla por buena (diff, tests,
  `check_structure`, ruff y una revisión externa antes del commit).
- Toda buena práctica que salga se anota en `docs/insights.md` con la plantilla
  principio · por qué · cuándo no.

**Fuentes.**
- Lo medido: `evals/stress/REPORT.md` (dos corridas) y `docs/plan-pre-session-6.md`.
- La referencia del curso: rama `session_06_live` de `lidr-ai-engineering`, solo para ideas.

---

## Fase 1 · El techo del CAG y la decisión de arquitectura

Material: artículo de apertura del Módulo 3. Ideas clave:
- El techo del CAG son cuatro restricciones.
- El dato manda sobre la arquitectura.
- RAG son dos pipelines, offline y online.
- La decisión CAG/RAG/híbrido se toma con un árbol de cuatro ejes.
- Antes de construir hay que auditar las fuentes.

### 1.1 Las cuatro restricciones con nuestros números

El artículo pide rellenar `CAGViability` con números reales. Con lo medido en
pre-session-6 (actor `claude-sonnet-5.5`, tier `developer`):

| Restricción | ¿Se cumple? | Evidencia |
|---|---|---|
| `fits_in_context_window` | **Sí**, hoy y con 400 estimaciones | Con 400 estimaciones el corpus completo son 108 k tokens. El proveedor aceptó 230 k. Nuestra guarda corta a 116 k (`MODEL_CONTEXT_WINDOW=128000`) |
| `cost_per_query_acceptable` | **No**, al crecer el corpus | En frío, de 0,053 USD con 5 estimaciones a 0,544 USD con 400 (×10,3). La caché del prefijo solo entró en 7 de 18 llamadas calientes |
| `latency_acceptable` | **No**, pero no por el contexto | 38–48 s planos de 14 k a 230 k tokens de entrada. La marca la salida (8–16 k tokens del tier `developer`) |
| `quality_holds_with_load` | **Sí** para recuperar; **no** con los topes de producción | Sin topes: 9 de 9 requisitos con 230 k tokens y la aguja en 37 de 38 llamadas. Con topes (7 ejemplos por orden de lista), el pertinente queda fuera en silencio desde 25 estimaciones |

`is_viable()` da `False`, como predice el artículo ("casi nunca falla solo uno"). Pero los
motivos no son los que el artículo da por típicos.

### 1.2 Dónde nuestros datos matizan el artículo

| El artículo dice | Lo que medimos | Qué hacemos con ello |
|---|---|---|
| La latencia crece con el contexto ("100 K tokens llevan varios segundos") | Plana frente a la entrada; la sigue `tokens_out` (r = 0,55 en la primera corrida) | El objetivo de < 3 s del pipeline online no se alcanza con RAG mientras la salida sea de 8–16 k tokens. La latencia es un problema de salida, aparte |
| *Lost in the middle* degrada contextos largos | No apareció con `claude-sonnet-5.5`: recall en todas las posiciones | Lo que parecía "perdido en el medio" era nuestro código: el truncado del adjunto y la selección por orden. Es una cota optimista: aguja con palabra única y un modelo fuerte. Se vuelve a medir con datos reales cuando existan |
| El contexto "no cabe" es la restricción binaria | Cabe; el límite es elegir qué entra y pagarlo | El argumento para RAG es **selección + coste**, no capacidad |
| RAG puede salir más caro que CAG si el corpus cabe | Contrafactual de ~0,05 USD por turno con 5 ejemplos recuperados | Es una estimación sin el coste de embeddings, la BBDD vectorial ni la operación. Hay que medirlo antes de defenderlo ante nadie |
| — | El 30–45 % de los turnos `developer` truncan la salida | RAG no lo arregla. Es un frente propio de la sesión 6 o posterior; no se mezcla con la migración |

### 1.3 El árbol de decisión aplicado al estimador

| Eje | Valor hoy | Valor proyectado | Empuja a |
|---|---|---|---|
| Volumen (`context_usage`) | 6 estimaciones en `examples.py`, por debajo del tope de 6 k tokens del bloque: < 5 % de 128 k | Cientos de presupuestos al año; con 400 ya es el 84 % de 128 k | RAG para el histórico |
| Frecuencia de actualización | Estática (datos en código) | Semanal o mensual (cierres comerciales) | RAG (`update_frequency_days < 7`) |
| Trazabilidad | Parcial: el modelo cita la referencia en las suposiciones si se le pide, sin id estructurado | Crítica: el comercial defiende la cifra con precedentes | RAG con metadatos por fragmento |
| Sensibilidad | Alta: cliente, margen y horas reales en el backend de negocio; anonimización en el preprocesamiento | Igual o más, y con control de acceso por tier o equipo | RAG con filtros por metadatos |

`recommend_architecture` sale `PURE_RAG` por la trazabilidad. El artículo matiza que el
sistema final es **híbrido: RAG además de CAG**, y nuestro caso lo confirma.

**Qué se queda en CAG** (pequeño, estable y necesario en cada llamada):
- Tarifas (`RATE_CARD`).
- Rol, formato, restricciones y alcance del prompt.
- Plantillas por tier y glosario de roles y tecnologías.
- Las reglas de redondeo y de vigencia.

**Qué pasa a RAG:**
- El histórico de estimaciones y presupuestos firmados.
- Las transcripciones de reuniones pasadas.
- Los pliegos y adjuntos largos: en lugar de truncar a 40.000 caracteres, se recuperan sus fragmentos pertinentes.

**Qué no cambia:** la memoria de sesión (ADR 0002). Son hechos del proyecto en curso, no
corpus, y ya no se recorta.

### 1.4 Offline frente a online en nuestra arquitectura

El artículo separa el pipeline de indexación (offline, minutos u horas, por eventos) del de
consulta (online, síncrono). En el estimador:

- **Hoy todo es online.** `generate_estimation` carga el contexto, lo formatea y llama al modelo en la misma petición. No hay nada que indexar.
- **Ya existe un retrieval embrionario**, y está en el backend de negocio:
  - `find_similar_projects` (`business_backend/rules.py`) puntúa por Jaccard de tecnologías y alcance (0,6 / 0,4) y devuelve 5 proyectos.
  - Es léxico, solo para el tier `developer`, y va como herramienta, no como contexto.
  - AGENTS.md fija que "qué es un proyecto similar" lo decide el backend. Esto condiciona dónde vive la recuperación (decisión abierta D-6.2).
- **Hay dos fuentes del mismo concepto**, y esto es el primer hallazgo de auditoría:
  - `app/context/examples.py`: 6 estimaciones con ruido a propósito, que el CAG mete en el prompt.
  - La tabla `projects` del backend: horas estimadas y reales, margen y riesgos materializados, que solo ve la herramienta.
  - Tienen esquemas distintos y nadie garantiza que sean coherentes.
- **El pipeline offline** tendría su propia entrada:
  - Un endpoint o job de ingesta, asíncrono y con estado consultable.
  - Ese job no puede bloquear `/sessions`. Con un solo worker (AGENTS.md), una ingesta en proceso competiría con las consultas, y esto obliga a decidir el proceso o el worker de la ingesta.

### 1.5 Lo que hace la referencia del curso en `session_06_live`

Esto es solo inspiración; no hay que buscar paridad. La sesión 6 de LIDR **no toca
embeddings ni BBDD vectorial**. Construye la base del pipeline offline:

- **Catálogo de fuentes como código.**
  - `data/catalog/catalog.yaml` está validado con Pydantic.
  - Cada fuente lleva owner, formato, volumen, refresco declarado frente a observado, calidad en 4 ejes (completitud, consistencia, actualidad y fiabilidad), sensibilidad, linaje y una decisión `include`/`review`/`exclude` con su motivo.
  - Viene con un inspector que extrae los datos observables de cada fuente.
- **Ingesta por capas:**
  - loaders (sistema de ficheros);
  - parsers con protocolo y registro (presupuesto JSON, transcripción TXT con dos formatos);
  - limpieza con una política de validación;
  - pseudonimización de PII con reconocedores propios y un almacén de correspondencias;
  - un orquestador.
- **Persistencia:** Postgres con Alembic, repositorios de jobs y de correspondencias, y un router `ingestion` con jobs consultables.
- **Datos semilla con defectos a propósito:**
  - dos versiones del mismo presupuesto;
  - monedas EUR y eur mezcladas;
  - una transcripción con formato heredado;
  - una hoja de tarifas obsoleta que se excluye.
- **Un test de arquitectura** que comprueba la separación de capas.

Encaja con el cierre del artículo: antes de elegir embeddings, se audita lo que hay en la mesa.

### 1.6 Candidatos para la sesión 6 (provisional)

Ordenados por lo que desbloquean. La fase 2 los sustituye (§2.7).

1. **`CAG_LIMITS.md`**:
   - Es el entregable que el artículo da por hecho.
   - Lleva las cuatro restricciones con sus números (§1.1), los matices (§1.2) y el árbol aplicado (§1.3), con enlaces a `REPORT.md`.
   - Es poco trabajo y cierra pre-session-6 con el vocabulario del módulo.
2. **ADR 0006 · Híbrido CAG + RAG**: qué se queda en CAG, qué pasa a RAG y por qué, con el árbol y los números. Es una decisión cara de revertir, así que lleva ADR.
3. **Auditoría y catálogo de fuentes**:
   - Inventario real: `examples.py`, la tabla `projects` del backend, `data/transcripciones/`, los adjuntos de sesión y el golden dataset (fuente de evaluación, no de corpus).
   - Lleva calidad, sensibilidad, decisión y motivo.
   - Incluye resolver la doble fuente del histórico (§1.4).
4. **Ingesta offline sin embeddings**:
   - Parsers, limpieza y validación, pseudonimización reutilizando Presidio y el guardrail actual.
   - Jobs con estado, en un proceso aparte del de consulta.
5. **Medir el coste real de RAG** (para la fase de embeddings): el contrafactual de 0,05 USD se completa con embeddings, almacenamiento y la recuperación.
6. **Frente aparte, salida truncada del tier `developer`**:
   - No es RAG, pero sigue rompiendo el 30 % de los turnos.
   - Hay que decidir si entra en la sesión 6 o en otra.

### 1.7 Decisiones abiertas

- **D-6.1** ¿La sesión 6 se limita a auditoría e ingesta, como la referencia, o adelanta la recuperación?
- **D-6.2** ¿Dónde vive el corpus y la recuperación?
  - En `app/`: el servicio IA indexa y recupera.
  - En `business_backend/`: el backend decide qué es similar, como hoy.
  - Mixto: el backend es dueño del dato y de los permisos, y `app/` del índice.
  - Esto condiciona el control de acceso por tier o equipo.
- **D-6.3** ¿Postgres (y luego pgvector) o seguimos con SQLite y memoria del proceso hasta la sesión de vectores?
- **D-6.4** ¿Se ataca la salida truncada en la sesión 6?

### 1.8 Reparto previsto del trabajo

| Tipo de paso | Quién |
|---|---|
| Plan, ADR, catálogo (juicio sobre calidad y sensibilidad), revisión de cada entrega | Director (modelo más capaz) |
| Parsers, limpieza, repositorios, endpoint de jobs, tests a partir de un brief cerrado | Modelo más barato, con un brief por paso y en su propio worktree si toca archivos compartidos |
| Búsquedas y lecturas amplias (inventario de datos, referencias) | Subagente de exploración |
| Revisión antes del commit | `review-external` (GPT-Sol o Qwen) |

---

## Fase 2 · Auditoría e inventario de datos

Material: artículo "Auditoría e inventario de datos empresariales". Ideas clave:
- La auditoría **es** el trabajo, no un trámite previo.
- El censo se hace con un script que extrae hechos, y las opiniones se rellenan aparte.
- La calidad se valora en cuatro dimensiones (completitud, consistencia, actualidad y fiabilidad), que no se promedian: basta con que una baje de 3 para que la fuente no esté lista para RAG.
- El linaje responde de qué documento viene un dato, cuándo se generó y con qué autoridad.
- La *context erosion* es la pérdida de esos metadatos al pasar el dato de sistema en sistema.
- El catálogo es un YAML versionado en el repo con un loader tipado, y de él sale un informe de auditoría en CI.
- Excluir una fuente, dejando escrito el motivo, es disciplina y no desidia.

### 2.1 Los tres modos de fallo, buscados en nuestro repo

He hecho la auditoría a mano sobre el código actual, como haría el inspector. Los tres
modos de fallo del artículo ya están presentes:

| Modo de fallo | Dónde está | Evidencia |
|---|---|---|
| **Mezcla silenciosa de versiones** | `inv-2024` en `examples.py` y `p-108` en la tabla `projects` del backend | El alcance es el mismo, casi palabra por palabra: stock por almacén, roles de operario y supervisor, alertas de rotura y panel de métricas. Las horas no: 175 en el ejemplo del CAG frente a 480 estimadas y 505 reales en el backend (×2,7–2,9). El cliente se escribe "Logística Norte SL" en un sitio y "Logística Norte" en el otro. Ningún metadato dice cuál es la propuesta, cuál la firmada y cuál la real |
| | `erp-2024` (Distribuciones Sol, 125 h) frente a `p-103` (Distribuciones Norte, 300/390 h) | Mismo tipo de proyecto (pedidos contra un ERP) con clientes distintos. Puede ser otro proyecto o el mismo con el nombre mal escrito; hay que revisarlo |
| **Fuentes podridas** | `web-2017` en `examples.py`, con la nota "Tarifas de 2017, no reutilizar" | La excluye en cada petición el filtro `CONTEXT_MAX_AGE_YEARS=4`. Es una exclusión correcta, pero vive en el código y no está escrita en ningún catálogo |
| | `RATE_CARD` en `examples.py` | Es el mismo caso que la hoja de tarifas del artículo: no tiene fecha de vigencia, ni owner, ni versión. Además, `prepare()` recalcula el coste de **todos** los proyectos históricos con las tarifas de hoy, así que el coste de un proyecto de 2024 no es el que se presupuestó. Es una decisión razonable (normalizar a tarifas vigentes), pero nadie la ha escrito |
| **Gaps invisibles** | La cobertura del histórico | Sectores cubiertos: SaaS, móvil, integración, interno, e-commerce y web. El stress test preguntó por estiba portuaria y el sistema estimó sin decir que no tenía precedentes. Ninguna fuente declara qué cubre |

Hay otros dos hallazgos que el artículo no menciona:
- **La limpieza vive en el camino online.** La conversión de días a horas (×8), la coma decimal, los alias de rol y la anonimización ocurren en `prepare()` en **cada petición**. Con RAG se tiene que hacer una vez, en la ingesta, antes de vectorizar. Si no, el índice se construye con el ruido.
- **Riesgo de contaminación por el golden dataset.** `evals/golden_dataset.yaml` describe transcripciones y la estimación que se espera para cada una. Si alguna vez entra en el corpus, las evals medirían memoria, no estimación. Tiene que quedar excluido de forma explícita.

### 2.2 Censo de fuentes (hechos)

El artículo solo inspecciona sistemas de ficheros. Las nuestras son de cinco tipos, así que
el inspector necesita un adaptador por tipo:
- módulo Python: cuenta registros y lee la fecha del último commit;
- tabla SQLite: filas y fechas;
- directorio: el `FilesystemSourceFacts` del artículo;
- API HTTP: volumen y tiempo de respuesta;
- fuente en tiempo de ejecución: no se inspecciona y se declara a mano.

| Nombre lógico | Dónde vive | Formato y acceso | Volumen | Último cambio (git) |
|---|---|---|---|---|
| `historical_estimates_cag` | `app/context/examples.py` (`ESTIMATION_EXAMPLES`) | Diccionarios Python, import | 6 registros con 19 campos | 2026-10-22, 1 commit |
| `rate_card` | `app/context/examples.py` (`RATE_CARD`) | Diccionario Python, import | 7 roles | 2026-10-22, 1 commit |
| `completed_projects` | `business_backend/db.py`, tabla `projects` (SQLite) | Fila de BBDD; `app/` accede por `POST /api/internal/similar_projects` | 9 filas (8 `completed`, 1 `cancelled`) | 2026-11-14, 1 commit |
| `demo_transcripts` | `data/transcripciones/*.md` y `data/transcripcion_reunion.md` | Markdown, ficheros | 6 ficheros, unos 3 KB | 2026-10-22, 1 commit |
| `golden_dataset` | `evals/golden_dataset.yaml` | YAML, ficheros | 12 casos | 2026-11-16, 1 commit |
| `session_attachments` | Subidos en `/sessions`, en memoria del proceso | PDF y texto, en tiempo de ejecución | Variable (hasta 40.000 caracteres por turno) | No aplica |
| `web_search` | Tavily, por herramienta | API externa, en tiempo de ejecución | Variable | No aplica |

**Periodicidad declarada frente a observada.**
- Ninguna fuente declara periodicidad.
- Todas tienen un único commit: son datos de demostración sembrados una vez.
- Según el artículo, eso es una fuente abandonada que parece viva. En nuestro caso es honesto, porque son semillas, pero el catálogo tiene que decirlo.
- Para medir esta pareja en serio hacen falta datos que cambien. La referencia LIDR siembra a propósito dos versiones de un presupuesto, y es una idea que conviene copiar (§2.6).

### 2.3 Valoración de calidad y decisión (opinión, del director)

Escala 1–5. Una dimensión por debajo de 3 deja la fuente fuera de RAG, sin promediar.

| Fuente | Compl. | Consist. | Actual. | Fiab. | ¿Lista para RAG? | Capa | Decisión |
|---|---:|---:|---:|---:|---|---|---|
| `historical_estimates_cag` | 4 | 2 (días y horas, coma decimal, alias de rol, cliente persona física) | 3 (incluye 2017) | 2 (contradice al backend, sin autoridad) | No | CAG hoy, RAG mañana | **review**: limpiar y reconciliar con `completed_projects` |
| `rate_card` | 5 | 5 | ? (sin fecha) | 3 (sin owner) | No aplica: va en CAG | CAG | **include** en CAG, a condición de registrar `valid_from` y owner |
| `completed_projects` | 4 | 4 | 4 | 4 (tiene horas reales: es la más autoritativa) | Sí | RAG (vía backend) | **include**: candidata a fuente de verdad del histórico |
| `demo_transcripts` | 3 | 3 | 4 | 2 (inventadas, sin estimación cerrada) | No | Ninguna | **exclude**: son entradas de prueba, no conocimiento |
| `golden_dataset` | 5 | 5 | 5 | 5 | No aplica | Ninguna | **exclude**: es para evaluar; indexarlo contaminaría las evals |
| `session_attachments` | — | — | — | — | No aplica | RAG efímero por sesión (decisión abierta) | **review**: hoy se truncan; con RAG podrían trocearse y recuperarse dentro de la sesión |
| `web_search` | — | — | — | 2 (externa) | No | Herramienta, no corpus | **exclude** del corpus; sigue como herramienta |

Leída en conjunto, el corpus de RAG para la primera versión sale casi vacío. Solo
`completed_projects` está lista, con 8 proyectos.

Lo que justifica RAG no es el volumen de hoy (fase 1), sino el proyectado. Hay que
**sembrar un corpus realista** con defectos a propósito para que la auditoría, la ingesta y
el RAG tengan algo que hacer. El generador del stress test (`build_corpus.py`) ya produce
cientos de estimaciones, aunque son limpias y sintéticas.

### 2.4 Linaje y autoridad

Las tres preguntas del artículo (de qué documento viene, cuándo y con qué autoridad) no
tienen respuesta en ninguna fuente:

- **Origen:** los ejemplos llevan `internal_id` (`PRJ-1044`) y los proyectos del backend su `id` (`p-108`), pero ninguno apunta al otro.
- **Fecha:** existe (`created_at` y `year`), pero es la de creación de la estimación, no la de firma ni la de cierre.
- **Autoridad:** no existe. Es lo que explica la contradicción de `inv-2024` con `p-108`: no sabemos si se comparan una propuesta inicial y unas horas reales.

Propuesta para el catálogo y, después, para los metadatos de cada fragmento:
- `authority`: `draft` | `proposal` | `signed` | `actual`;
- `source_id`: la clave estable en el origen;
- `valid_from`.

La reconciliación de `inv-2024` con `p-108` se registra como un caso de linaje.

**Context erosion en nuestra propia arquitectura.**
- Al entrar en el prompt, el ejemplo pierde el `client_name`, que se anonimiza a propósito, y el `internal_id`.
- El modelo cita "un proyecto de inventario", pero el comercial no puede volver al registro.
- Para la trazabilidad (fase 1, eje 3), el fragmento tiene que llevar un `source_id` citable y no sensible.

### 2.5 El catálogo en nuestro repo

El artículo y la referencia coinciden en un YAML versionado con loader Pydantic. Lo adapto a
nuestras convenciones (AGENTS.md):

| Pieza | Dónde | Notas |
|---|---|---|
| Catálogo | `data/catalog/catalog.yaml` | Datos, sin lógica |
| Modelos Pydantic | `app/schemas/catalog.py` | Pydantic va en `app/schemas/` |
| Loader y validación | `app/ingestion/catalog.py` | Primer módulo del pipeline offline; `app/` no importa `business_backend` |
| Inspector de hechos | `python -m app.ingestion.inspect` | Un adaptador por tipo de fuente (§2.2). Escribe los hechos y no toca las opiniones |
| Informe de auditoría | `docs/data-audit.md`, generado | Un test comprueba que el fichero coincide con lo que genera el catálogo, para que no se quede viejo |

**Campos que añadimos a los del artículo:**
- `layer` (`cag` | `rag` | `eval` | `runtime` | `none`): la fase 1 decidió un sistema híbrido, y el catálogo tiene que decir a qué capa va cada fuente, no solo si entra.
- `authority` y `source_id_field`: el linaje por registro (§2.4).
- `coverage`: sectores y tipos de proyecto que cubre la fuente. Es la base para detectar gaps invisibles: si la petición cae fuera de la cobertura, el sistema lo dice en lugar de inventar.
- `owners` como roles y no como emails personales: "comercial" y "finanzas".

**El catálogo como contrato:**
- La ingesta solo itera `included_sources()`.
- El CAG lee la capa `cag` y deja de importar `examples.py` a ciegas.
- Un test comprueba que ninguna fuente con `layer: eval` llega al índice.

### 2.6 Lo que tomamos de la referencia `session_06_live`

Su `catalog.yaml` ya usa `include`/`review`/`exclude`, calidad en cuatro ejes y sensibilidad,
y sus semillas traen defectos a propósito. De ahí copiamos dos ideas:

- **Semillas con defectos conocidos y su test.** Cada defecto sembrado lleva un test que comprueba que la auditoría o la limpieza lo detecta:
  - dos versiones del mismo presupuesto;
  - moneda escrita de formas distintas;
  - transcripción con formato heredado;
  - tarifas caducadas.
- **Separar los hechos de las opiniones.** El inspector escribe en el catálogo solo los hechos que se pueden medir, y nunca toca calidad, sensibilidad ni decisión.

### 2.7 Candidatos para la sesión 6 (sustituye a §1.6)

1. **`CAG_LIMITS.md` y ADR 0006 (sistema híbrido)**. Cierran la fase 1.
2. **Catálogo de fuentes**: modelos, loader, YAML con las 7 fuentes de §2.2 y las decisiones de §2.3, e informe generado con su test.
3. **Inspector de hechos** con adaptadores para módulo Python, SQLite y directorio. La API y las fuentes en tiempo de ejecución se declaran a mano.
4. **Reconciliar el histórico**:
   - Decidir la fuente de verdad (D-6.5).
   - Resolver la contradicción entre `inv-2024` y `p-108`.
   - Añadir `authority`, `source_id` y `valid_from`.
   - Añadir fecha de vigencia y owner a `RATE_CARD`.
5. **Semillas realistas con defectos a propósito**, cada una con su test de detección. Así el corpus tiene volumen y la auditoría, algo que encontrar.
6. **Mover la limpieza del camino online a la ingesta** (unidades, decimales, roles y anonimización), sin cambiar todavía el CAG. Depende de la fase siguiente si llega a la ingesta completa.
7. Pendientes que siguen de la fase 1: medir el coste real de RAG y, como frente aparte, la salida truncada.

### 2.8 Decisiones abiertas (se añaden a §1.7)

- **D-6.5** ¿Cuál es la fuente de verdad del histórico?
  - `completed_projects` del backend, que tiene horas reales y dueño claro;
  - los ejemplos del CAG;
  - una fuente nueva de presupuestos en JSON, como en la referencia, que el backend expone.
  - Mi recomendación es la primera, o la tercera expuesta por el backend, de modo que `examples.py` pase a ser solo una semilla de demostración.
- **D-6.6** ¿Los adjuntos de sesión forman parte del RAG (índice efímero por sesión) o siguen truncados? Afecta a §1.3.
- **D-6.7** ¿El informe de auditoría se comprueba en CI (test de coincidencia) o se regenera a mano?

### 2.9 Reparto previsto

| Paso | Quién |
|---|---|
| Valoraciones de calidad, decisiones del catálogo, reconciliación de `inv-2024` con `p-108` y ADR | Director |
| Modelos Pydantic, loader, inspector por adaptador, generador del informe y test de coincidencia | Modelo más barato, con un brief por pieza |
| Semillas con defectos y sus tests | Modelo más barato. El director fija la lista de defectos y lo que debe detectar cada test |

---

## Fase 3 · Pipeline de extracción multiformato

Material: artículo "Pipeline de extracción multi-formato". Ideas clave:
- Antes de elegir parsers se fija el **contrato de salida**: un `Document` canónico, con `content` y `metadata` planos y un `extra` como válvula de escape.
- El subsistema `ingest/` tiene tres capas:
  - **loaders** ("cómo llego al fichero");
  - **parsers** ("qué hay dentro", con una representación intermedia propia);
  - **normalizers** ("cómo lo convierto en `Document`").
- Hay una estrategia por formato:
  - JSON se renderiza a markdown con el esquema conocido;
  - en las transcripciones se detecta el formato y se trocea por turnos, con hablante y hora;
  - XLSX solo si es tabla pura;
  - DOCX se trocea por secciones;
  - PDF va con `pypdf` por defecto, y con `unstructured` `hi_res` solo si hay tablas o escaneo, decidido por fuente en el catálogo.
- Los metadatos llegan de tres orígenes: catálogo, parser y pipeline. El orquestador aplica el catálogo **después** del parser, para que un parser no pueda falsear la fuente.
- La pérdida de estructura se decide a propósito, no por descuido.

### 3.1 Formatos reales del estimador frente a los del artículo

El artículo habla de cinco familias (JSON, TXT, XLSX, DOCX y PDF). Con el catálogo de §2.3,
las nuestras son menos y distintas:

| Fuente (§2.2) | Formato físico | Capa | ¿Necesita parser offline? |
|---|---|---|---|
| `completed_projects` | Filas SQLite, servidas como JSON por HTTP | RAG | **Sí**. Es la primera fuente del corpus |
| `historical_estimates_cag` | Diccionarios Python (equivale a JSON) | CAG hoy y, tras D-6.5, semilla | Sí, si se reconcilia con el backend: el mismo parser de presupuestos JSON |
| `rate_card` | Diccionario Python | CAG | No: se inyecta tal cual. El caso XLSX del artículo no existe aquí |
| `demo_transcripts` | Markdown **con front matter YAML de etiquetas de evaluación** (`expected_hours_min`/`max`, `expected_estimable`) | Ninguna | No. Es un hallazgo: estos ficheros mezclan contenido y etiquetas de test, así que indexarlos filtraría las respuestas esperadas. Refuerza el `exclude` de §2.3 |
| `golden_dataset` | YAML | `eval` | No |
| `session_attachments` | PDF y DOCX | Runtime (D-6.6) | **Ya existe un parser online**: `app/attachments/extractor.py` (camino B, ADR 0001), con `pypdf` y `python-docx`, marca de página y rechazo de escaneos sin OCR |

Conclusión con la regla del artículo ("menos de 5–6 formatos predecibles, parsers nativos"):
- **Parsers nativos, sin `unstructured`.** Hay como mucho tres formatos: JSON, PDF y DOCX.
- El ADR 0001 ya descartó el OCR, y la extracción actual coincide con la recomendación del artículo: `pypdf` para texto digital y `python-docx`.
- `unstructured` queda como opción documentada si aparecen pliegos con tablas que importen. Hoy no tenemos evidencia: los pliegos del stress test eran sintéticos y sin tablas.

### 3.2 Contrato `Document` para el estimador

Partimos del artículo y de la referencia (`app/ingestion/documents/models.py` de
`session_06_live`, que añade un `id` determinista y `source_version`). Lo ajustamos con lo
decidido en las fases 1 y 2:

| Campo | Origen | Por qué |
|---|---|---|
| `id` | Orquestador: `fuente:source_id:parte` | Determinista, para que reindexar sea un *upsert* y no duplique (idea de la referencia) |
| `content` | Parser | Texto que se **indexa** (§3.3) |
| `source_name`, `source_location`, `layer`, `access_level`, `contains_pii` | Catálogo | Aplicados después del parser (defensa en profundidad) |
| `catalog_version` | Catálogo | Saber con qué decisiones se ingirió |
| `source_id`, `authority`, `valid_from` | Parser, con el campo que declara el catálogo | Linaje de §2.4: citable, no sensible |
| `title`, `section_title`, `page_number`, `sector` | Parser | Estructura y cobertura (§2.5) |
| `ingested_at`, `parser_name`, `parser_version` | Pipeline | Reproducibilidad: si cambia el parser, se sabe qué reindexar |
| `extra` | Parser | Válvula de escape (hablante, hora, campos de plantilla) |

Conforme a AGENTS.md, el modelo Pydantic va en `app/schemas/ingestion.py`, y `extra="forbid"`
en todo salvo en `extra`.

### 3.3 Lo que se indexa no es lo que se inyecta

El artículo recomienda renderizar el JSON a markdown estructurado. Ya tenemos ese renderer
(`preprocessing._render_markdown`), pero es el del **prompt**:
- lleva tarifas y costes recalculados con las tarifas vigentes;
- tiene niveles de detalle;
- y un orden pensado para la caché del prefijo.

Usarlo para indexar metería cifras de hoy en el espacio vectorial y lo ataría a decisiones
de presentación. La decisión es:
- **`content` indexable**: título, sector, perfil de cliente anonimizado, alcance, tareas por fase y rol, riesgos y suposiciones. En prosa breve y sin importes.
- **Las cifras** (horas por fase, duración, horas reales) van en metadatos, para filtrar o mostrar, no para el embedding.
- **Lo que entra en el prompt** después de recuperar sigue saliendo de `preprocessing` a partir del `source_id`. El CAG conserva su formato y su caché, y RAG solo decide **qué** ejemplos entran.

Así el cambio de CAG a sistema híbrido es mínimo: `build_context_block` deja de elegir "los 7
primeros" y recibe los `source_id` recuperados.

### 3.4 Capas y ubicación

| Capa | Módulos | Notas |
|---|---|---|
| Loaders | `app/ingestion/loaders/http.py` (backend de negocio), `python_module.py` (semillas), `filesystem.py` (pliegos, si D-6.6 lo pide) | El loader HTTP necesita en el backend un **endpoint de exportación**, por ejemplo `GET /api/internal/projects?status=completed` con token de servicio. Hoy solo existe `similar_projects`, que devuelve los 5 primeros con campos filtrados. Qué campos salen (nunca el margen) lo decide el backend |
| Parsers | `budget_json.py` (proyecto y estimación con esquema conocido), `pdf.py` y `docx.py` | Los de PDF y DOCX **reutilizan** el extractor de `app/attachments/` refactorizado para devolver páginas o secciones, no una copia. El camino online sigue concatenando con su presupuesto de caracteres |
| Normalizer | Una función `to_document(intermedio, fuente, ejecución)` | Con tres formatos no hacen falta varias clases. Se mantiene como capa aparte por la testabilidad que argumenta el artículo |
| Orquestador | `app/ingestion/orchestrator.py` | Itera `included_sources()`, aplica el catálogo después del parser y nunca procesa `review`/`exclude` |
| Registro | Un parser por formato, con error si se registran dos | Como la referencia |

La referencia junta parser y normalizer: sus parsers ya devuelven `Document`. Nosotros los
separamos, porque los parsers de PDF y DOCX vienen de un extractor que ya tiene sus propios
tests con su representación intermedia.

### 3.5 Pérdida de estructura aceptada (decisión escrita)

Para un RAG de estimación, se pierde a propósito:
- las imágenes y los comentarios de DOCX;
- las anotaciones y el layout de PDF;
- el formato de las tablas de PDF.

Esto último es un riesgo: un pliego con requisitos en tabla los perdería con `pypdf`.

El catálogo de cada fuente de PDF declara su clase: `digital`, `digital_con_tablas` o
`escaneado` (este se rechaza, ADR 0001). La estrategia se elige por fuente, no por documento.

### 3.6 Lo que el artículo deja para después y conviene no olvidar

El cierre del artículo anticipa la limpieza:
- fechas en tres formatos;
- monedas escritas de formas distintas;
- clientes con variantes de nombre;
- duplicados divergentes;
- `None` donde el extractor no encontró datos.

Nuestro `inv-2024` frente a `p-108` (§2.1) y la conversión de días a horas (×8) que hoy está
en `prepare()` son exactamente eso. Se diseñan en la fase de limpieza, y el parser de
presupuestos **no** limpia: entrega lo que encuentra y marca lo que falta.

### 3.7 Candidatos para la sesión 6 (sustituye a §2.7)

1. `CAG_LIMITS.md` y ADR 0006 (sistema híbrido).
2. Catálogo, inspector e informe de auditoría (§2.5), con los campos que pide el `Document` (`authority`, `source_id_field`, clase de PDF).
3. **Contrato `Document`** (`app/schemas/ingestion.py`) y **orquestador** que respeta el catálogo, con un test de que un parser no puede falsear `source_name`.
4. **Exportación de proyectos en el backend de negocio**, loader HTTP y parser `budget_json` con el `content` indexable de §3.3.
5. **Refactor del extractor de adjuntos** para que devuelva páginas o secciones y sirva a los dos caminos, sin cambiar el comportamiento online (los tests actuales deben seguir verdes).
6. Semillas con defectos y reconciliación del histórico (§2.7, puntos 4 y 5).
7. Limpieza en la ingesta: depende de la fase siguiente.
8. Pendientes de las fases anteriores: el coste real de RAG y la salida truncada como frente aparte.

### 3.8 Decisiones abiertas (se añaden)

- **D-6.8** ¿Se separa el `content` indexable del texto del prompt (§3.3)? Recomendado: sí.
- **D-6.9** ¿El backend expone un endpoint de exportación para la ingesta? La alternativa es que `app/` lea su BBDD, y eso lo prohíbe AGENTS.md.
- **D-6.10** ¿Los pliegos (`session_attachments`) entran en esta sesión como índice efímero por sesión, o se quedan para otra (D-6.6)?

### 3.9 Reparto previsto

| Paso | Quién |
|---|---|
| Contrato `Document`, decisión de §3.3 y reglas del orquestador | Director |
| Endpoint de exportación, loaders, parser `budget_json`, normalizer, registro y sus tests | Modelo más barato, con un brief por pieza que fija el `Document` esperado para cada caso de prueba |
| Refactor del extractor | Modelo más barato, con la condición de que los tests actuales de adjuntos pasen sin cambiarlos |

---

## Fase 4 · Limpieza, normalización y validación

Material: artículo "Limpieza, normalización y validación de datos". Ideas clave:
- Pydantic garantiza el **contrato de forma**; hace falta además un **contrato de contenido** antes del embedding.
- Hay cuatro familias de suciedad:
  - heterogeneidad de formato;
  - duplicados divergentes;
  - nulos disfrazados;
  - valores fuera de rango.
- La limpieza es **un módulo aparte**, entre el parser y el normalizer, y no se reparte entre el troceado, los embeddings y la recuperación.
- Primero se **limpia** con coerciones permisivas, que no deciden nada. Después se **valida** con un esquema estricto, con Pandera, `lazy=True` (todos los errores a la vez) y reglas entre columnas.
- Una política explícita de **reparar / cuarentena / descartar**, con un informe por ejecución.
- El contrato es estricto desde el primer día; lo que se relaja en desarrollo es la política.
- Se normaliza con bisturí, no con motosierra.

### 4.1 Las cuatro familias en nuestros datos

| Familia | Dónde aparece hoy | Cómo se trata hoy |
|---|---|---|
| **Heterogeneidad** | Días y horas mezclados (`reservas-2025`); coma decimal; roles con alias (`front`, `full stack`); el cliente "Logística Norte SL" frente a "Logística Norte" | `prepare()` la normaliza **en cada petición del CAG**, sin registro. El factor de 8 horas por día es una regla de negocio que no figura en ninguna parte |
| **Duplicados divergentes** | `inv-2024` frente a `p-108` (§2.1): mismo alcance, 175 h frente a 480/505 h | Nada. Y **no** es el caso del artículo: no comparten id, así que deduplicar por hash de `budget_id` no lo detecta. Hace falta una **resolución de entidades entre fuentes** (cliente normalizado más similitud de alcance) que mande el caso a cuarentena |
| **Nulos disfrazados** | `materialized_risks: []` en `p-104` (¿no hubo riesgos o no se registraron?); `margin_pct: 0.0` en `p-109` (cancelado); los `None` opcionales de `HistoricalEstimate` | Nada: una lista vacía se lee como "sin riesgos" |
| **Fuera de rango** | `p-109`: 2.400 h estimadas y 1.100 reales porque se canceló. No está fuera de rango, pero solo es válido si se lee junto con `status` | El backend filtra `status = completed` en `similar_projects`. Es la regla correcta, pero vive en una consulta SQL, no en un contrato |

Hay tres huecos de contrato más en el código actual:
- **`HistoricalEstimate` tiene `extra="ignore"`.** Una columna nueva o mal escrita desaparece en silencio, que es lo contrario del `strict=True` del artículo.
- **`canonical_role()` deja pasar los roles desconocidos.** Un rol fuera de `RATE_CARD` acaba con `rate_eur=None` y el coste se suma como 0 (`sum(task.cost_eur or 0 ...)` en `prepare()`), sin aviso. Es un nulo disfrazado que fabrica el propio código.
- **No hay reglas entre campos** para `duration_weeks_min <= duration_weeks_max`, ni para la proporción entre horas reales y estimadas.

### 4.2 Herramienta: Pydantic por registro o Pandera por tabla

El artículo y la referencia usan pandas y Pandera. Nuestro caso tiene dos diferencias:
- Los registros son **anidados**: un proyecto tiene una lista de tareas y una de equipo. Pandera valida tablas planas, y la referencia ya tiene que mantener un esquema paralelo para las fases.
- Ya validamos todo con Pydantic v2. Hoy no dependemos de pandas ni de Pandera.

| Opción | A favor | En contra |
|---|---|---|
| **Pydantic estricto por registro** (`extra="forbid"`, `model_validator` para las reglas entre campos, `ValidationError.errors()` para enrutar) | Encaja con datos anidados; no añade dependencias; es la misma herramienta que el resto del servicio; los errores ya vienen todos juntos y tipados | No da un informe por columna listo para usar; hay que escribir el enrutado por tipo de error |
| **Pandera sobre una vista plana** | Paridad con el curso; los informes por columna salen solos; las reglas entre columnas son declarativas | Añade pandas y Pandera; hay que aplanar las tareas; son dos esquemas para un mismo registro |

**Recomendación del director: Pydantic estricto (D-6.11).** El argumento del artículo ("Pydantic
valida una instancia y lanza excepción") se resuelve validando registro a registro y
enrutando por `error["type"]`: el resultado es el mismo que `lazy=True`.

Pandera solo tendría sentido si el corpus pasara a ser tabular de verdad, por ejemplo una
exportación plana del ERP. Si se elige por paridad con el curso, se aplica solo a la tabla
de proyectos del backend, que es plana.

### 4.3 Diseño de la capa en el estimador

```
loader → parser (intermedio, sin limpiar) → cleaning.clean() → cleaning.validate() → normalizer → Document
                                                     │                │
                                                 reparar        valid / quarantine / discard + informe
```

- **`app/ingestion/cleaning/`** contiene:
  - `clean.py`, con coerciones acotadas y sin efectos laterales;
  - `validate.py`, el enrutado según la política;
  - `policy.py`, la tabla de tipo de error → destino, como dato versionado.
- **Los esquemas de contenido** (`ProjectRecord`, `EstimateRecord`) van en `app/schemas/ingestion.py`, en modo estricto.
- **La limpieza deja de estar en `prepare()`.** `_parse_quantity`, la conversión de días a horas y `canonical_role` pasan a `cleaning`, y `preprocessing` las importa de ahí. Así hay **una sola implementación** para el CAG y para la ingesta, y el comportamiento del CAG no cambia (los tests actuales siguen verdes).
- **Las reglas de negocio se declaran en un solo sitio:**
  - 8 horas por día;
  - roles válidos = claves de `RATE_CARD`;
  - horas múltiplo de 5 (ya está en `properties.py`, para la salida);
  - `status == completed` para entrar en el corpus;
  - proporción entre horas reales y estimadas en [0,5; 3].

  Los mismos invariantes sirven para validar los datos de entrada y la salida del modelo (`app/evaluation/properties.py`). Si se definen dos veces, divergen.

### 4.4 Política de fallos aplicada

| Caso | Destino | Motivo |
|---|---|---|
| Días en lugar de horas, coma decimal, alias de rol, mayúsculas en moneda o tecnología | **Reparar** en `clean()` | Se recupera sin perder significado |
| Rol fuera de `RATE_CARD` tras aplicar los alias | **Cuarentena** | Puede ser un rol nuevo legítimo; lo decide una persona. Hoy produce coste 0 en silencio |
| Posible duplicado entre fuentes (`inv-2024` ~ `p-108`) | **Cuarentena** las dos, con el motivo `possible_duplicate:<otro_id>` | La regla "me quedo con el último" del artículo **no vale aquí**: estimación y horas reales no son versiones, sino autoridades distintas (§2.4). Es una decisión humana, y queda escrita en el catálogo |
| Mismo `source_id` y misma `authority` con contenido distinto | **Reparar**: se queda el más reciente por `valid_from` (regla del artículo) | Aquí sí son versiones |
| `materialized_risks: []` o un campo opcional vacío | **Válido**, pero se marca `field_unknown` en los metadatos | No se inventan riesgos, y la cita no presenta "sin riesgos" como un hecho |
| `status != completed` o proporción real/estimada fuera de [0,5; 3] | **Descartar** del corpus, con registro | No describe un proyecto terminado comparable |
| `source_id` con formato inválido, horas negativas, `duration_min > duration_max` | **Descartar** | Fallo estructural |
| Campo desconocido (`extra`) | **Descartar** el registro en el contrato estricto; en desarrollo, **cuarentena** | El contrato no se relaja; se relaja la política (artículo) |

**Dónde va la cuarentena.** Depende de D-6.3 (persistencia). Mientras no haya BBDD, cada
ejecución escribe en `data/ingestion/quarantine/<run_id>.jsonl` (sin versionar) el registro,
los motivos y la fuente.

**Informe por ejecución.** Recoge totales y desglose por tipo de fallo. Se emite como
evento de Langfuse (`ingestion_validated`), igual que `turn_observed` en las sesiones, para
alertar cuando una fuente empieza a degradarse.

### 4.5 Normalizar con bisturí: la clave no es lo que se muestra

- Para cruzar registros se calcula una clave normalizada aparte: `client_key`, en minúsculas, sin forma jurídica ("SL", "S.A.") y sin acentos.
- El campo que se muestra, `client_name`, **no se toca**. Además, se anonimiza antes del embedding (fase siguiente).
- Lo mismo con las tecnologías: `tech_key` para filtrar y deduplicar, y el nombre original para mostrar.
- Es el mismo principio que en §3.3: lo que se usa para buscar no es lo que se presenta.

### 4.6 Semillas con defectos (concreta §2.6)

Cada defecto lleva un test que comprueba **su destino** en la política:

| Defecto sembrado | Familia | Destino esperado |
|---|---|---|
| Tareas en días con coma decimal | Heterogeneidad | Reparado (horas) |
| "Logística Norte SL" y "LOGISTICA NORTE" | Heterogeneidad | Misma `client_key`, nombres originales intactos |
| `inv-2024` frente a `p-108` | Duplicado entre fuentes | Cuarentena con `possible_duplicate` |
| Dos versiones del mismo proyecto con la misma autoridad | Duplicado con versión | Se queda la última |
| `client_name: "TBD"`, riesgos `["N/A"]` | Nulo disfrazado | Cuarentena / `field_unknown` |
| Rol `"data scientist"` | Fuera del vocabulario | Cuarentena (hoy: coste 0 en silencio) |
| Horas negativas; proyecto cancelado con 0,0 de margen | Fuera de rango | Descartado |

### 4.7 Candidatos para la sesión 6 (sustituye a §3.7)

1. `CAG_LIMITS.md` y ADR 0006 (sistema híbrido).
2. Catálogo, inspector e informe de auditoría (§2.5).
3. Contrato `Document` y orquestador que respeta el catálogo (§3.2, §3.4).
4. **Capa de limpieza y validación** (§4.3–4.4):
   - esquemas estrictos;
   - `clean()`, `validate()` y una política como dato;
   - cuarentena en JSONL e informe como evento.
   - **Incluye mover la limpieza de `prepare()` a esta capa** sin cambiar el CAG, y cerrar los huecos de §4.1 (`extra="ignore"`, rol desconocido con coste 0, `min <= max`).
5. Exportación de proyectos en el backend, loader HTTP y parser `budget_json` (§3.7, punto 4).
6. Semillas con defectos y sus tests de destino (§4.6). Sustituye a la idea genérica de §2.7.
7. Refactor del extractor de adjuntos para dos caminos (§3.7, punto 5).
8. La PII antes del embedding, que anuncia el cierre del artículo: depende de la fase siguiente.
9. Pendientes: el coste real de RAG y la salida truncada como frente aparte.

**Primer recorte para que la sesión sea abordable:** los puntos 1, 2, 3, 4 y 6 bastan para tener un
corpus auditado y limpio, aunque todavía no esté indexado. El 5 y el 7 se pueden dejar para
la sesión de embeddings si hace falta.

### 4.8 Decisiones abiertas (se añaden)

- **D-6.11** ¿Pydantic estricto por registro (recomendado) o Pandera por paridad con el curso?
- **D-6.12** ¿Los posibles duplicados entre fuentes van siempre a cuarentena (recomendado) o se resuelven con una regla de precedencia por autoridad (`actual` > `signed` > `proposal`)?
- **D-6.13** ¿La cuarentena se guarda en JSONL local hasta que se decida la persistencia (D-6.3) o se adelanta una tabla?

### 4.9 Reparto previsto

| Paso | Quién |
|---|---|
| Política de fallos (tabla §4.4), invariantes de negocio y decisión sobre duplicados entre fuentes | Director |
| Esquemas, `clean()`, `validate()`, cuarentena, evento de informe | Modelo más barato. El brief incluye la tabla de destinos y un test por fila de §4.6 |
| Mover la limpieza desde `prepare()` | Modelo más barato. Condición: los tests de contexto y el `run_experiment.py --dry-run` no cambian su salida |

---

## Fase 5 · PII, anonimización y GDPR en la ingesta

Material: artículo "PII, anonimización y GDPR en el pipeline de ingest" y cierre del
Módulo 3. Ideas clave:
- El control de acceso no protege un RAG: lo que está en el espacio vectorial lo puede sacar cualquier consulta semántica. La protección tiene que ir **antes del embedding**.
- Hay tres modos de fuga:
  - **directa**: el nombre está en el fragmento;
  - **por agregación**: varias preguntas inocuas que se combinan;
  - **por inferencia**: el contexto que rodea al token tachado identifica igualmente.
- Del GDPR interesan cuatro conceptos: dato personal (también los identificadores indirectos), anonimización frente a seudonimización, derecho al olvido y minimización.
- Presidio con spaCy **en español configurado de forma explícita**, más reconocedores propios del dominio (ids de presupuesto, códigos de cliente) con un umbral según la especificidad, y un diccionario de nombres conocidos.
- Seudonimización consistente con Faker y una **tabla de correspondencias**: el mismo original da siempre el mismo seudónimo. La tabla se guarda cifrada y separada, junto con `source_name`.
- El derecho al olvido son cinco pasos, y solo es posible gracias a esa tabla.

### 5.1 Lo que ya anticipamos (sesiones 2–5)

Buena parte del artículo ya está construida, en el camino **online**:

| Concepto del artículo | Dónde lo tenemos | Desde |
|---|---|---|
| **Minimización** ("el sistema necesita patrones, no identidades") | `HistoricalEstimate` separa los campos administrativos (`client_name`, `internal_id`, `sales_rep_email`, `payment_terms`, `internal_notes`), que **no entran al prompt**. `anonymize()` cambia el nombre del cliente por "el cliente" y tacha emails y teléfonos del resumen | Sesión 2 |
| **Minimización en el origen, por contrato** | El backend de negocio devuelve "métricas agregadas. Ni cliente ni margen" (`business_backend/rules.py::public_metrics`). `app/` nunca abre su BBDD | Sesión 5 |
| **Detección con Presidio y reconocedores propios** | `guardrails.py`: Presidio en español, reconocedor propio de DNI/NIE, respaldo por regex (email, teléfono, IBAN, DNI, NIE), umbral `PII_SCORE_THRESHOLD` | Sesión 3 |
| **PII en todo lo que entra al modelo** | Políticas `pii_input`, `pii_output` y `dynamic_context_injection`: transcripción, adjuntos, nombre del archivo, resultados de herramientas y textos de la estimación | Sesiones 3 y 5 |
| **Lo que se guarda ya va tachado** | Historial, caché exacta y caché semántica guardan el borrador corregido y tachado (spec `tiers.md`) | Sesión 5 |
| **Las trazas no son una vía de fuga** | `observability._mask_trace_value` aplica el mismo filtro a lo que sale hacia Langfuse | Sesión 3 |
| **El documento no sale del proceso** | ADR 0001 (camino B): extracción local, sin enviar el PDF a terceros | Sesión 5 |
| **Control de acceso y propiedad** | El tier llega por JWT, nunca del cuerpo. Cada sesión pertenece a su `sub` (otro usuario recibe 404) | Sesión 5 |
| **Limitación del plazo de conservación** | Las sesiones se archivan a las 24 h y se purgan a las 72 h (`SESSION_*_HOURS`) | Sesión 5 |

En resumen: lo que el artículo construye para la ingesta, nosotros ya lo teníamos para el
tráfico en vivo. Lo que falta es aplicarlo al **corpus persistente**, donde las reglas
cambian (§5.3).

### 5.2 Hallazgo: Presidio no funciona en español (y nadie se ha enterado)

Es exactamente el primer aviso del artículo, y lo tenemos en producción. Comprobado hoy en
este entorno:

```
presidio_ready                                  ← el arranque dice que está listo
presidio_analyze_failed  reason="'es'"          ← cada análisis falla
redact_pii("El cliente Juan García (CEO de Acme Corp) escribió a juan@acme.com …")
→ ('El cliente Juan García (CEO de Acme Corp) escribió a <EMAIL> …', ['EMAIL'], 'regex')
```

- **Causa.**
  - `_presidio_engine()` crea `AnalyzerEngine(supported_languages=["es"])` **sin** `NlpEngineProvider`, así que Presidio carga su configuración por defecto, que solo trae el modelo inglés.
  - Además, `es_core_news_md` **no está instalado** (solo `en_core_web_lg`).
  - Arrancar, arranca. Pero cada `analyze(language="es")` falla y `redact_pii` vuelve a las regex.
- **Efecto.**
  - **Ningún nombre de persona ni de organización se tacha**, ni en la entrada, ni en la salida, ni en los adjuntos, ni en las trazas.
  - Solo se tachan emails, teléfonos, IBAN y DNI/NIE.
- **Por qué no lo vimos.**
  - **El job `presidio` de CI sí lo detectaba: está en rojo desde pre-session-05** (`assert 'regex' == 'presidio'` en `test_presidio_redacts_person_name`). Lo ignoramos porque el job principal salía en verde.
  - El evento del guardrail registra `engine="regex"` en cada turno, pero nada lo vigila.
  - En el stress test anotamos "Presidio no encontró el modelo en español" como una diferencia de entorno, no como un fallo.
- **Lo que lo hace peor.** El artículo avisa de que spaCy en español confunde palabras comunes con nombres ("Mar", "Sol", "Alba"). Nuestras semillas tienen clientes que se llaman **"Distribuciones Sol"** y **"Taller Alba"**. Al arreglarlo, hay que medir también los falsos positivos.

Este fallo no depende de RAG: afecta al servicio actual. Va el primero en el plan (§5.6, paso 0).

**Paso 0 hecho (2026-11-28).**
- **Configuración:**
  - `es_core_news_md` 3.8.0 pasa a ser dependencia bloqueada en `uv.lock`.
  - `NlpEngineProvider` explícito, con el modelo en `PRESIDIO_SPACY_MODEL`.
  - Canario al arrancar (`warm_up_pii` en el `lifespan`).
  - `/health` expone `pii` y responde `status: degraded` si el motor cae a regex.
  - Si falta el modelo, se degrada sin tumbar el arranque. Antes, spaCy salía con `SystemExit`.
  - Con Presidio activo, las regex pasan igualmente después, porque Presidio en español no trae todos los reconocedores de patrón.
- **Falsos positivos medidos:**
  - "Sol", "Alba" y "Mar" como clientes no se tachan.
  - Sí se tachaban **18 de 94 nombres de tecnología** como persona: Kafka, Docker, Go, Kubernetes, Stripe, Next.js… Habría borrado el stack de la transcripción. Se corrige con una lista de excepciones de tecnología, y la medición queda en 0 de 94.
  - **Falsos positivos residuales**, aceptados por ahora: palabras al inicio de frase con mayúscula ("Pide", "Contadme", "Tarifas"), 3 en las 12 transcripciones y ejemplos del repo. Cuesta una palabra y no un dato.
  - Sobre esos mismos textos no se escapó ningún nombre real ("Ana López" se tacha).
  - El umbral no ayuda: Presidio da a todas las entidades de spaCy la misma puntuación, 0,85. Se deja en 0,5.
- **Verificación:**
  - `docs/specs/privacidad.md` con 6 escenarios y sus tests.
  - El job `presidio` de CI deja de descargar el modelo (ya va en las dependencias) y comprueba que el arranque detecta nombres.

### 5.3 Lo que cambia al pasar del camino online al corpus

| Aspecto | Camino online (hoy) | Corpus persistente (sesión 6) |
|---|---|---|
| Operador | `replace` irreversible (`<PERSONA>`, `<EMAIL>`) | Según el campo (abajo) |
| ¿Hace falta revertir? | No: el texto se tacha y se descarta | Sí, para el derecho al olvido y para auditar |
| Consistencia entre documentos | No importa | Importa para el retrieval (artículo: −15–25 % con tokens genéricos) |
| Dónde vive la identidad | En ningún sitio | Tabla de correspondencias, **fuera del índice** |

**Recomendación del director: minimizar primero, seudonimizar solo el texto libre.**

1. **Los campos estructurados identificativos** (cliente, email del comercial, condiciones de pago, notas internas, margen) **no entran al corpus**. Es lo que ya hace el CAG y lo que ya devuelve el backend. Si no está, no se filtra ni hay que revertirlo. Minimización pura.
2. **El texto libre** (resumen de la reunión, suposiciones, riesgos y, más adelante, transcripciones y pliegos) se **seudonimiza de forma consistente** con Presidio en español y Faker `es_ES`, con tabla de correspondencias. Ahí los nombres aparecen sin estructura y la consistencia mantiene legible el fragmento.
3. **Contra la inferencia, se generaliza.**
   - `client_profile` ("SaaS B2B de logística, unos 200 almacenes") más el año, las horas y la tecnología pueden identificar al cliente.
   - Se generalizan las cifras ("cientos de almacenes") y se quitan los detalles geográficos.
   - Se comprueba que ninguna combinación de sector, año y tamaño corresponde a un único proyecto en el corpus, como una comprobación de k-anonimato mínima, con k ≥ 2.
4. **Los ids citables son opacos.**
   - `p-108` o `PRJ-1044` revelan la numeración interna, como los `BUDGET-YYYY-NNNN` del artículo.
   - El `source_id` del `Document` (§3.2) pasa a ser un id opaco y estable (`ref-…`, un hash con sal).
   - La correspondencia con el id real la tiene el backend, el dueño del dato.
5. **Tiers y agregación.** El backend decide qué campos ve cada tier, como ya hace con el margen. En el corpus, `access_level` en los metadatos permite filtrar por tier en la recuperación (sesión 7+).

### 5.4 Tabla de correspondencias y derecho al olvido

- **Dónde vive.** Del lado del dueño del dato:
  - en el backend de negocio, que ya guarda clientes y proyectos;
  - o en un almacén propio de la ingesta, separado del índice, con acceso restringido.

  Nunca en `app/state/` ni junto a los vectores. Esto se decide con D-6.2 y D-6.3, porque la tabla también es dato personal.
- **Qué guarda.**
  - el original (cifrado);
  - el seudónimo;
  - el tipo de entidad;
  - `first_seen_at`;
  - **las fuentes y los `source_id` donde aparece**. El artículo guarda solo la primera fuente; nosotros guardamos todas, para poder borrar sin recorrer el índice.
- **El procedimiento de olvido** se escribe y se prueba ahora, aunque el índice llegue en la sesión 7:
  1. Buscar el original y sus variantes en la tabla.
  2. Sacar los `source_id` afectados.
  3. Borrar esos documentos del corpus y, más adelante, del índice.
  4. Borrar las entradas de la tabla.
  5. Registrar la operación en un log de auditoría.

  Un test lo recorre de punta a punta con una persona sembrada.
- **Fuera del corpus quedan otros almacenes** donde puede haber datos personales y que entran en el procedimiento:
  - caché semántica en Redis;
  - trazas de Langfuse (ya enmascaradas);
  - sesiones (ya purgadas a las 72 h).

  Se documentan y se tratan en el mismo procedimiento.

### 5.5 Diseño en el pipeline

```
… → cleaning.validate() → pii.pseudonymize(si catalog.contains_pii) → normalizer → Document → (sesión 7: chunking)
```

- **Un solo motor.**
  - `app/ingestion/pii/` **reutiliza** el analizador de `guardrails.py`, una vez arreglado (§5.2), con una única factoría configurada para `es_core_news_md`.
  - Lo que cambia entre caminos es el operador: `replace` online y seudónimo consistente en el corpus.
  - Así no hay dos configuraciones de Presidio que diverjan.
- **Reconocedores del dominio**:
  - ids internos `PRJ-\d{4}` y `p-\d{3}` (umbral alto, 0,9);
  - DNI y NIE (ya existen);
  - un **diccionario de clientes** sacado del backend (los nombres de `projects.client_name`). Es la herramienta que el artículo propone para nombres sin patrón, y es la más fiable en nuestro caso.
- **Una lista de excepciones** para los falsos positivos conocidos ("Sol", "Alba", "Mar" cuando no son entidades), y el umbral se sube de 0,5 a 0,7 **después de medirlo** con un conjunto de frases de prueba con nombres reales y palabras trampa.
- **Las semillas con defectos (§4.6) añaden casos de PII:**
  - un nombre de persona en un resumen;
  - un email dentro de una suposición;
  - un código de cliente;
  - un perfil de cliente con detalle identificativo.

  Cada caso lleva su test de "no llega al `Document`".

### 5.6 Plan consolidado de la sesión 6 (sustituido por §7)

Con las cinco fases leídas, este es el plan que propongo. Usa las recomendaciones de cada
decisión abierta; si alguna cambia, se reordena.

| Paso | Qué | Fases | Quién | Criterio de hecho |
|---|---|---|---|---|
| **0 ✓** | **Arreglar Presidio en español** (hecho, §5.2): `NlpEngineProvider` explícito con `es_core_news_md` en las dependencias; comprobación al arrancar con una frase canario (si no detecta `PERSON`, el estado es `degraded`, se ve en `/health` y se registra como error); un job de CI que corra los tests `presidio`; medición de los falsos positivos con "Sol" y "Alba" | 5.2 | Modelo barato, con brief | `redact_pii` tacha "Juan García" con `engine="presidio"`; un test de arranque falla si el canario no se detecta |
| 1 | `CAG_LIMITS.md` y **ADR 0006** (sistema híbrido: qué se queda en CAG y qué pasa a RAG) | 1 | Director | Las cuatro restricciones con números enlazados a `REPORT.md` |
| 2 | **ADR 0007, datos y privacidad del corpus**: fuente de verdad (D-6.5), minimización y seudonimización (§5.3), ubicación de la tabla (D-6.2/6.3) y procedimiento de olvido | 2, 5 | Director | Decisiones D-6.x cerradas y escritas |
| 3 | **Catálogo**: modelos, loader, YAML con las 7 fuentes, `layer`, `authority`, `coverage` y clase de PDF; inspector de hechos; informe de auditoría generado con test de coincidencia | 2 | Modelo barato (el director fija las valoraciones) | El informe coincide con el catálogo; la fuente `eval` no puede llegar al corpus |
| 4 | **Contrato `Document`** y **orquestador** que respeta el catálogo y aplica sus metadatos después del parser | 3 | Modelo barato | Test: un parser no puede falsear `source_name` ni procesar `review` o `exclude` |
| 5 | **Limpieza y validación**: esquemas Pydantic estrictos, `clean()`, `validate()`, política como dato, cuarentena en JSONL, evento `ingestion_validated`; **mover la limpieza de `prepare()`** y cerrar los huecos de §4.1 | 4 | Modelo barato | Los tests de contexto y `run_experiment.py --dry-run` dan la misma salida; un test por fila de §4.4 |
| 6 | **Seudonimización del corpus**: factoría única de Presidio, reconocedores del dominio, diccionario de clientes, seudónimos consistentes, tabla de correspondencias con todas las fuentes, ids opacos, generalización de `client_profile` y comprobación de k ≥ 2 | 5 | Modelo barato. El director fija las reglas de generalización | Ningún nombre ni id interno de las semillas llega al `Document`; el mismo original da siempre el mismo seudónimo |
| 7 | **Derecho al olvido**, de punta a punta sobre el corpus, y log de auditoría | 5 | Modelo barato | Test: una persona sembrada desaparece del corpus y de la tabla, y queda el registro |
| 8 | **Semillas realistas con defectos** (§4.6 y §5.5) y sus tests de destino | 2, 4, 5 | Modelo barato | Cada defecto termina en el destino esperado |
| 9 | **Fuente del corpus**: endpoint de exportación en el backend, loader HTTP y parser `budget_json` con `content` indexable (§3.3) | 3 | Modelo barato | Una ejecución de ingesta sobre el backend sembrado produce `Document`s válidos |
| 10 | Cierre: `docs/architecture.md` (pipeline offline), specs, CHANGELOG y revisión externa antes de cada commit | — | Director | `check_structure`, ruff y pytest en verde |

**Fuera de la sesión 6**, con su motivo:
- El refactor del extractor de adjuntos (§3.4) y los pliegos como RAG (D-6.6/6.10): van con el chunking, en la sesión 7.
- Medir el coste real de RAG: necesita embeddings (sesión 7).
- La salida truncada del tier `developer`: es un frente propio y no es de datos. Se propone como tarea aparte.

**Orden y paralelismo.**
- El paso 0 es independiente y urgente.
- Los pasos 1 y 2 los hace el director antes de delegar.
- Los pasos 3 y 4 van antes que el 5 y el 6.
- El 7 depende del 6, y el 8 se escribe junto con el 5 y el 6.
- El 9 puede ir en paralelo a partir del 4, porque toca `business_backend/` y no los mismos ficheros.

### 5.7 Decisiones que hay que cerrar antes de implementar

Recomendaciones del director, entre paréntesis:

- D-6.1 alcance (auditoría, ingesta, limpieza y PII, sin embeddings);
- D-6.2 dónde vive el corpus (el backend es dueño del dato y de la tabla, `app/` de la ingesta);
- D-6.3 persistencia (SQLite y JSONL hasta la sesión de vectores);
- D-6.4 salida truncada (fuera, como tarea aparte);
- D-6.5 fuente de verdad (`completed_projects`);
- D-6.6/6.10 adjuntos (sesión 7);
- D-6.7 informe de auditoría (test en CI);
- D-6.8 indexado frente a prompt (separados);
- D-6.9 endpoint de exportación (sí);
- D-6.11 Pydantic estricto;
- D-6.12 duplicados (cuarentena);
- D-6.13 cuarentena (JSONL);
- **D-6.14** campos estructurados identificativos (minimizar, no seudonimizar);
- **D-6.15** dónde vive la tabla de correspondencias (con el dueño del dato, fuera del índice).

---

## Fase 6 · Lo que se construyó en directo (`session_06_live`)

Exploración delegada a un subagente (Sonnet), que leyó la rama con `git show` sin ejecutar
nada. La rama añade 69 ficheros respecto a `session_06`. Resumen con lo que adoptamos y lo
que evitamos.

### 6.1 Qué construye la referencia

| Pieza | Cómo es | Para nosotros |
|---|---|---|
| **API de ingesta** | `POST /api/v1/ingestion/runs {source_name}` → 202 con `job_id`; `GET /api/v1/ingestion/jobs/{id}` con `pending → running → completed / failed`. Trabajo en `BackgroundTasks`, con sesión de BBDD propia. 404 si la fuente no existe; 400 `source_not_included` con decisión y motivo | **Adoptar.** Es la separación offline/online de la fase 1 en forma de contrato. El backend (Rails en la referencia, `business_backend` aquí) dispara la ingesta y consulta el estado |
| **Doble puerta del catálogo** | El router y el orquestador comprueban los dos que la fuente es `include` | **Adoptar** |
| **Catálogo** | YAML validado con Pydantic (`extra=forbid`); `name` en snake_case; una decisión distinta de `include` exige motivo; nombres únicos; `included_sources()` y `find()`; se valida al arrancar | **Adoptar** y ampliar con `layer`, `authority`, `coverage` (§2.5) |
| **`architecture.py`** | CLI con `CAGViability` (cuatro booleanos, `failing_constraints()`) y `recommend_architecture` (CAG / Hybrid / RAG). El perfil "Proyecto 2" sale RAG | **Adaptar** para `CAG_LIMITS.md`: con **nuestros** números medidos, no con sus reglas genéricas. Su latencia cuenta tokens ≤ 100 k, y nosotros medimos que la marca la salida (§1.2) |
| **Seudonimización** | `HMAC-SHA256(sal, original)` como clave, con restricción única `(entity_type, hash)` e `INSERT … ON CONFLICT DO NOTHING` y relectura. **No guarda el original.** Reemplaza de derecha a izquierda. `MappingStore` como Protocol (Postgres y memoria) | **Adoptar** (cambia §5.4, abajo) |
| **Limpieza y validación** | pandas y Pandera `strict`, `lazy=True`, enrutado por nombre de check (descartar gana a cuarentena) e informe JSON | La idea sí; la herramienta, según D-6.11 |
| **Persistencia** | Postgres 16 con **pgvector** (preparado para la sesión 7), Alembic al arrancar el contenedor, tablas `ingestion_jobs` y `pseudonym_mappings` | Decisión D-6.3 (abajo) |
| **`preflight_s06.py`** | 8 comprobaciones antes de empezar: versiones de paquetes, spaCy que detecta "Laura Fernández", catálogo válido, `/health`, tablas en Postgres | **Adoptar.** Habría detectado el fallo de Presidio en el minuto uno |
| **Semillas con defectos** | Moneda en minúsculas, fecha española, `TBD` / `N/A`, importe negativo, dos versiones del mismo presupuesto, transcripción heredada con PII, tarifa caducada | Ya previsto en §4.6 y §5.5 |

### 6.2 Huecos de la referencia que no copiamos

El subagente los encontró al leer el código. Pasan a ser **criterios de aceptación** de nuestro plan:

1. **La regla entre columnas está documentada pero no implementada** (`sum(phases) == total`). Nosotros: cada regla de la política tiene su test.
2. **La tabla de correspondencias se describe como "reversible" y no lo es**: solo guarda el hash. Nosotros: lo decimos con claridad (§6.3).
3. **Los generadores de ids sin semilla pueden colisionar.** Nosotros: el seudónimo se deriva del propio HMAC, de forma determinista, y la unicidad tiene test.
4. **La limpieza y la PII no están conectadas al orquestador**: son módulos y scripts de demostración. Nosotros: un test de punta a punta, del loader al `Document` limpio y seudonimizado.
5. **La cuarentena no se guarda.** Nosotros: JSONL o tabla (D-6.13).
6. **`forget` no tiene API ni script.** Nosotros: procedimiento ejecutable y probado (paso 7).
7. **No hay deduplicación de `Document` en la ingesta**: dos versiones del mismo presupuesto dan ids distintos. Nosotros: id determinista por `source_id` y autoridad (§3.2).
8. **El arranque registra el catálogo inválido como error, pero sigue.** Nosotros: un catálogo inválido es fallo de arranque del job de ingesta, y no del servicio de consulta.

### 6.3 Cambio en el diseño de la tabla de correspondencias (sustituye a §5.4, "Qué guarda")

El HMAC con sal permite **consistencia y derecho al olvido sin guardar el dato personal**:
- **Consistencia:** el mismo original da el mismo HMAC, luego el mismo seudónimo.
- **Olvido:** se calcula el HMAC del nombre del solicitante y sus variantes, se buscan sus seudónimos y los `source_id` donde aparecen, y se borran. No hace falta revertir nada.
- **La tabla guarda** `entity_type`, `hmac`, `pseudonym`, `sources[]` y `first_seen_at`. **No guarda el original.** Ya no hay que cifrarlo, porque no está, aunque la sal sí es un secreto.
- **Rotar la sal** deja huérfanas todas las correspondencias. Es un "olvidar todo" de emergencia, y además rompe la consistencia del corpus, que habría que reindexar. Se documenta y no se usa como mecanismo normal.
- **Seudónimo determinista:** Faker sembrado con el propio HMAC, para que no haya colisiones aleatorias ni dependencia del orden de llegada.

### 6.4 Lo que esto cambia en el plan consolidado (§5.6)

- **Paso 0b (nuevo, del director):** `scripts/preflight_s06.py`. Comprueba:
  - las dependencias;
  - que spaCy en español detecte un nombre;
  - el catálogo;
  - `/health` con `pii.engine = presidio`;
  - la persistencia elegida.
- **Paso 4:** el orquestador se expone como API asíncrona: `POST /api/v2/ingestion/runs` → 202 y `GET /api/v2/ingestion/jobs/{id}`.
  - Va en v2 porque es un contrato nuevo y aditivo.
  - Lleva la doble puerta del catálogo y un estado de job que se puede consultar.
  - `business_backend` añade un cliente que dispara la ingesta, con el mismo papel que el cliente Rails de la referencia.
- **Paso 6:** la tabla de correspondencias usa HMAC (§6.3) y `MappingStore` como Protocol con implementación en memoria para los tests.
- **Paso 7:** `forget` es un script ejecutable (`python -m app.ingestion.forget --name …`) con log de auditoría, y no solo un método.
- **Paso 10:** los ocho huecos de §6.2 se comprueban como criterios de aceptación en la revisión final.

### 6.5 Decisiones nuevas o reformuladas

- **D-6.3 (reformulada) Persistencia de la ingesta y, después, del índice.**
  - **(a) Postgres 16 con pgvector y Alembic**, como la referencia. Paridad con el curso y lista para la sesión 7, a cambio de un servicio más.
  - **(b) Redis Stack**, que ya tenemos para la caché semántica (`redisvl`): sirve como almacén vectorial sin servicio nuevo, pero es débil para las tablas de jobs y correspondencias.
  - **(c) SQLite y JSONL** ahora, y decidir el almacén vectorial en la sesión 7.
  - **Recomendación del director: (a).** La sesión 7 la va a necesitar y el curso la usa. La tabla de correspondencias pide restricciones únicas y transacciones, que SQLite tiene pero Redis no.
- **D-6.16 ¿Quién dispara la ingesta?**
  - El backend de negocio por HTTP, como la referencia (recomendado).
  - Un CLI o job programado.
  - Las dos cosas.

---

## 7 · Plan final de la sesión 6

Rama `session-6`. El director decide y revisa; cada paso marcado como "delegado" va a un
modelo más barato con un brief cerrado (archivos, criterio de hecho, comandos de
verificación) y vuelve con una revisión externa antes del commit.

| # | Paso | Quién | Criterio de hecho |
|---|---|---|---|
| 0 ✓ | Presidio en español: modelo, canario, `/health`, excepciones de tecnología | Hecho | §5.2 |
| 1 | `scripts/preflight_s06.py` (§6.4) | Delegado | Falla si spaCy no detecta un nombre, si el catálogo no valida o si la BBDD no responde |
| 2 | `CAG_LIMITS.md` con nuestros números, una CLI `architecture` adaptada y el **ADR 0006** (sistema híbrido) | Director | Las cuatro restricciones medidas; se actualiza la frase de AGENTS.md "No hay base de datos ni retrieval" |
| 3 | **ADR 0007, datos y privacidad**: fuente de verdad, minimización, HMAC, olvido, persistencia | Director | D-6.x cerradas |
| 4 | Persistencia según D-6.3: servicio, migración inicial con las tablas `ingestion_jobs` y `pseudonym_mappings`, y `MappingStore`/`JobsRepository` como Protocol | Delegado | Los tests usan la versión en memoria; la migración sube y baja |
| 5 | Catálogo: modelos, loader, YAML con 7 fuentes y `layer`/`authority`/`coverage`, inspector e informe con test de coincidencia | Delegado; las valoraciones las fija el director | La fuente `eval` nunca llega al corpus |
| 6 | `Document`, orquestador y API `POST /api/v2/ingestion/runs` (202) y `GET /api/v2/ingestion/jobs/{id}`, con doble puerta del catálogo | Delegado | Un parser no puede falsear `source_name`; `review` y `exclude` dan 400 |
| 7 | Limpieza y validación, absorbiendo la de `prepare()` | Delegado | El CAG no cambia su salida; un test por fila de §4.4; la cuarentena se guarda |
| 8 | Seudonimización: HMAC, seudónimo determinista, reconocedores del dominio, diccionario de clientes, ids opacos, generalización y k ≥ 2 | Delegado; reglas del director | Ninguna PII de las semillas llega al `Document`; sin colisiones |
| 9 | Olvido: `python -m app.ingestion.forget` con log de auditoría | Delegado | Una persona sembrada desaparece del corpus y de la tabla |
| 10 | Semillas con defectos (§4.6, §5.5) y test de punta a punta del pipeline conectado | Delegado | Cada defecto acaba en su destino |
| 11 | Exportación en el backend, loader HTTP, parser `budget_json` y cliente en el backend que dispara la ingesta | Delegado | Una ejecución real sobre el backend sembrado produce `Document`s |
| 12 | Cierre: arquitectura, specs, CHANGELOG, insights, `memory/`, los ocho criterios de §6.2 y revisión externa | Director | `check_structure`, ruff y pytest en verde, y los jobs `presidio` y principal de CI en verde |

**Paralelismo:**
- Los pasos 2 y 3 van primero, porque fijan lo que se delega.
- Después van el 1 y el 4.
- El 5, el 6 y el 11 van en paralelo, porque tocan ficheros distintos.
- El 7, el 8 y el 10 van tras el 6.
- El 9 va tras el 8.

**Fuera:** se dejan para la sesión 7 los embeddings, el chunking, los pliegos como RAG y el refactor del extractor. La salida truncada es una tarea aparte.

### 7.1 Decisiones cerradas con el usuario (2026-11-28)

- **D-6.1 Alcance:** hasta el corpus limpio. Entran auditoría, catálogo, ingesta, limpieza, PII y olvido. Los embeddings van a la sesión 7.
- **D-6.3 Persistencia:** **Postgres 16 con pgvector**, Alembic y un servicio propio en `docker-compose.yml`, con nombre y volumen distintos de cualquier otro Postgres (lección de la referencia con `include:`).
- **D-6.11 Validación: las dos herramientas, cada una en su nivel.** El usuario preguntó si hacían falta ambas; la evaluación del director es que sí, porque validan cosas distintas:

  | Nivel | Herramienta | Qué valida | Ejemplos nuestros |
  |---|---|---|---|
  | **Registro** (forma y reglas internas, anidado) | Pydantic estricto | Que un proyecto o presupuesto sea coherente consigo mismo | `extra="forbid"`; tareas con rol de `RATE_CARD`; `duration_min <= max`; horas ≥ 0; `authority` válida |
  | **Conjunto de datos** (entre filas, sobre la vista plana) | Pandera, `lazy=True` | Lo que solo se ve mirando todas las filas | `source_id` único por autoridad; proporción entre horas reales y estimadas en rango; huecos de cobertura por sector; valores atípicos de horas por tipo de proyecto; posibles duplicados entre fuentes por `client_key` |

  - Pydantic se queda en el camino online y en la ingesta.
  - **pandas y Pandera solo entran en la ingesta offline**, nunca en el camino de consulta, así que no pesan en la latencia.
  - Cada fallo, de cualquiera de los dos, se enruta por la misma política (§4.4).
- **D-6.5 Fuente de verdad:** el usuario pidió el corpus más conveniente según el curso, útil para las sesiones siguientes, con la mayor diversidad posible y con datasets públicos si existen. Diseño en §7.2.

### 7.2 Corpus de la sesión 6 (decisión del director sobre D-6.5)

**Lo que hay publicado.** Búsqueda delegada a un subagente (Sonnet), con las licencias aún por
confirmar en origen:
- **No existe ningún dataset público de presupuestos de agencia con partidas ni de reuniones de toma de requisitos en español.** Esa parte hay que sintetizarla.
- **Sí hay datos reales útiles:**
  - las licitaciones de la Plataforma de Contratación del Sector Público (PLACSP): ATOM/XML CODICE en ZIP mensuales, en español, con importes, CPV y enlaces a pliegos;
  - PROMISE (Desharnais, Maxwell, China) con esfuerzo en horas, solo numérico;
  - el corpus AMI (CC BY 4.0) de reuniones de diseño de producto, en inglés;
  - PURE, 79 documentos de requisitos en PDF, con copyright probablemente retenido.

**Diseño: un corpus mixto, real donde existe y sintético donde no, con cada fuente en el catálogo:**

| Fuente (nombre lógico) | Origen | Formato | Volumen objetivo | Capa / decisión | Por qué |
|---|---|---|---|---|---|
| `historical_budgets` | **Sintético**, generador determinista calibrado con las distribuciones de horas de PROMISE | JSON | unos 150 proyectos y unos 220 ficheros con versiones (`draft` → `proposal` → `signed` → `actual`) | RAG · include | Fuente de verdad del histórico. El backend de negocio la carga en `projects` y la expone (D-6.9) |
| `meeting_transcripts` | **Sintético**, cada una **emparejada** con un presupuesto | TXT etiquetado `[hh:mm:ss] Hablante:` y heredado sin etiquetas | unos 150 | RAG · review → include tras limpiar | Mismo dominio que la entrada real del estimador, con PII sembrada |
| `proposals_docx` | **Sintético**, con secciones Alcance, Entregables, Cronograma y Riesgos | DOCX | unos 30 | RAG · include | Formato DOCX por secciones (fase 3) |
| `signed_contracts_pdf` | **Sintético**, con reportlab | PDF digital, uno con tablas | unos 10 | RAG · review | Estrategia por clase de PDF; PII contractual |
| `rate_cards` | **Sintético**, versiones 2023, 2024 y 2025 | XLSX | 3 | **CAG** · include la vigente y exclude las caducadas con motivo | El caso de la tarifa caducada del artículo, con `valid_from` |
| `public_tenders` | **Real**: PLACSP, CPV 72*, una muestra de 1–2 meses | XML CODICE → JSON, más algunos pliegos en PDF | unos 200 anuncios y unos 20 pliegos | RAG · review (licencia) | Texto real en español, importes reales y PDFs reales para el troceado de la sesión 7. **Antes de usarlo, el paso de ingesta comprueba el aviso legal (Ley 37/2007).** Los datos brutos no se versionan; solo una muestra pequeña para tests |
| `effort_benchmarks` | **Real**: PROMISE Desharnais, Maxwell y China | CSV | unos 600 proyectos | none · exclude ("solo calibración") | Calibra el generador; no aporta texto que recuperar |
| `historical_estimates_cag` | `examples.py` | Python | 6 | CAG · semilla de demostración | Se queda como ejemplo estable del CAG (D-6.5) |
| `golden_dataset`, `demo_transcripts` | Repo | YAML, MD | 12 y 6 | eval · exclude | Contaminación (§2.1, §3.1) |
| AMI, PURE | Real | XML, PDF | — | No entran en el catálogo de esta sesión | AMI está en inglés y solo sirve como referencia de estilo. PURE tiene copyright dudoso y se valora en la sesión 7 solo para uso local |

**Diversidad buscada** (la fija el director y la aplica el generador):
- **Sectores:** 14, cada uno con al menos 5 proyectos, más 2 sectores sin cobertura para medir los huecos invisibles:
  - logística, salud, educación, banca, seguros, retail/e-commerce, industria, energía;
  - administración pública, turismo, legal, agro, medios, ONG.
- **Tipos de proyecto:** web, móvil, integración con ERP o CRM, datos/BI, IA/ML, migración a la nube, mantenimiento evolutivo, MVP.
- **Tamaños:** de 40 h a 4.000 h, con una distribución de cola larga calibrada con PROMISE.
- **Equipo:** de 1 a 8 personas.
- **Duración:** de 2 a 40 semanas.
- **Desviaciones:** horas reales frente a estimadas, con estimaciones a la baja frecuentes y riesgos materializados coherentes con la desviación.
- **Estados:** completados, cancelados (se descartan) y en curso (fuera del corpus).
- **Clientes:** empresas con variantes de nombre, autónomos (persona física, PII) y administraciones.

**Defectos sembrados, con su test** (§4.6, §5.5 y los de la referencia):
- moneda `eur`/`€`/`EUR`;
- fechas `15/03/2024`, `2024-03-15` y `Mar 15 2024`;
- `TBD`/`N/A`;
- importe negativo (nota de crédito);
- versiones con la misma y con distinta autoridad;
- el mismo proyecto en el CAG y en el backend;
- un rol fuera de la tabla de tarifas;
- días frente a horas;
- PII en el texto libre (nombres, emails, teléfonos, DNI, códigos de cliente);
- un perfil de cliente identificable por inferencia;
- un PDF escaneado (se rechaza);
- una tarifa caducada.

**Añadidos que sirven más adelante:**
- **Pares transcripción → presupuestos relevantes.** Cada transcripción sintética lleva los ids de los 1–3 proyectos que deberían recuperarse, porque se generó a partir de ellos. Es el **golden set de recuperación** para las evals de la sesión 7 y del Módulo 4 (recall@k y MRR), y sale gratis al generar.
- **Consultas fuera de cobertura** (los 2 sectores vacíos), cuya respuesta correcta es "sin precedentes".
- **Personas sembradas** para el test de olvido.

**Cómo se genera:**
- `scripts/seed_corpus.py`, determinista y con semilla.
- Plantillas y Faker `es_ES` por defecto, sin coste.
- Ampliar `evals/stress/fixtures/build_corpus.py` en lugar de duplicarlo.
- Se versiona lo generado que es pequeño (JSON, TXT y DOCX); los PDF y XLSX se regeneran, igual que los pliegos del stress test.
- **Opción de pago, desactivada por defecto:** enriquecer el texto libre (resúmenes y transcripciones) con el LLM y un esquema, con tope de coste. Solo con el visto bueno del usuario.

**Cambios en el plan final (§7):**
- **El paso 10** pasa a ser "generador del corpus, con defectos y pares de recuperación".
- **Paso 10b (nuevo, delegado): muestreo de PLACSP.** Descarga de 1–2 meses, filtro CPV 72*, conversión a JSON con la fuente del catálogo, comprobación del aviso legal y de la PII de contactos.
- **El paso 11** carga `historical_budgets` (versiones `signed` y `actual`) en el backend de negocio.

### 7.3 Contrato del corpus y del pipeline (lo fija el director; lo siguen los briefs)

**Disposición en disco** (`INGESTION_DATA_ROOT=data/corpus`):

```
data/catalog/catalog.yaml                 # catálogo (versionado)
data/corpus/historical_budgets/*.json     # BUDGET-YYYY-NNNN[-vN].json (crudo, con defectos)
data/corpus/meeting_transcripts/*.txt     # TR-YYYY-NNNN.txt (etiquetado o heredado)
data/corpus/proposals_docx/*.docx         # regenerable, no versionado
data/corpus/signed_contracts_pdf/*.pdf    # regenerable, no versionado
data/corpus/rate_cards/rate_card_YYYY.xlsx# regenerable, no versionado
data/corpus/public_tenders/sample/*.json  # muestra PLACSP pequeña (versionada si la licencia lo permite)
data/corpus/effort_benchmarks/            # PROMISE, solo calibración (no versionado)
data/corpus/manifest.json                 # semilla, recuentos, defectos sembrados y dónde
data/corpus/retrieval_golden.yaml         # transcripción → presupuestos relevantes; consultas sin cobertura
data/corpus/seeded_people.yaml            # personas sembradas para el test de olvido
data/ingestion/quarantine/<run_id>.jsonl  # no versionado
```

**Presupuesto crudo (JSON)**: lo que exporta el "CRM"; los defectos viven aquí.

```json
{
  "budget_id": "BUDGET-2024-0042", "version": 2, "authority": "signed",
  "status": "completed",
  "client": {"name": "Logística Norte SL", "code": "CLI-0042", "kind": "company",
             "contact_name": "Laura Fernández", "contact_email": "laura@lognorte.test"},
  "client_profile": "Operador logístico con varios almacenes en el norte",
  "sector": "logistica", "project_type": "web",
  "title": "Plataforma de inventario multi-almacén",
  "summary": "texto libre, puede llevar PII",
  "currency": "EUR | eur | €", "signed_at": "2024-03-15 | 15/03/2024 | Mar 15 2024",
  "technologies": ["React", "Node.js", "PostgreSQL"],
  "phases": [{"name": "Diseño", "tasks": [{"name": "…", "role": "ux | front | Back-End…",
              "quantity": 40 | "7,5", "unit": "hours | days"}]}],
  "team": [{"role": "fullstack", "count": 2, "dedication": 1}],
  "duration_weeks": {"min": 6, "max": 8},
  "total_amount": 26400 | "26400" | -500,
  "estimated_hours": 480,
  "assumptions": ["…"], "risks": ["…"], "materialized_risks": ["…"] | [] | ["N/A"] | null,
  "margin_pct": 0.18, "payment_terms": "30 días", "internal_notes": "…",
  "related_transcript_ids": ["TR-2024-0042"]
}
```

`estimated_hours` y `materialized_risks` solo en `actual`. Los campos `client.*` (salvo `kind`),
`margin_pct`, `payment_terms` e `internal_notes` **se minimizan** al limpiar.

**Transcripción (TXT)**:
- **Formato etiquetado:** `[hh:mm:ss] Nombre Apellido (rol): texto`.
- **Formato heredado:** párrafos sin etiquetas.
- **Cabecera:** primera línea `# TR-YYYY-NNNN · <sector> · <fecha>`, sin las etiquetas de evaluación.

**Pipeline** (`app/ingestion/`):

```
loaders/ (filesystem, http)  →  parsers/ (budget_json, transcript_txt, docx, pdf, xlsx_rate_card, placsp)
  → cleaning.clean_records()  → cleaning.validate() [Pydantic por registro + Pandera por conjunto]
  → normalizer.to_documents() → pii.Pseudonymizer.apply() → Document[]   (+ cuarentena, informe)
```

**Interfaces que comparten los pasos:**
- `app.ingestion.cleaning.clean_and_validate(records: list[dict], source: CatalogSource) -> ValidationOutcome(valid: list[BudgetRecord | dict], quarantined: list[Rejected], discarded: list[Rejected], report: dict)`.
- `app.ingestion.pii.Pseudonymizer(store: MappingStore, salt: str).apply(text, *, source_id) -> PseudonymResult(text, entities)`.
- `MappingStore` y `JobsRepository` son `Protocol`, con implementación en memoria (tests) y en Postgres.
