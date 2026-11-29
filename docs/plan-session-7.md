# Plan de la sesión 7 (aprobado: versión recomendada)

Construido por bloques de material, como en la sesión 6. Ya están los cuatro artículos, el ejercicio previo y el código del
directo. Aprobada la versión recomendada de §5, con la normalización (b) (D-7.11). D-7.14 sigue en «no».

**Forma de trabajo.** El director decide y revisa; cada paso se delega con un brief cerrado (archivos,
criterio de hecho, verificación). Antes de cada commit: `check_structure`, ruff, pytest y revisión externa.

**Fuentes.**
- Enunciado del ejercicio previo y rama `session_07` del curso (solo contexto: **no se entrega**, sin rama `session-07/pre-exercise`).
- Material local fuera de git: `memory/16`, `memory/17`, `memory/videos/s7.md` y `referencia/` (fichas `03-recuperacion` y `04-como-se-si-funciona`).
- Lo medido sobre el corpus ya ingerido (§2, 2026-11-29, `data/ingestion/documents`).

| Bloque | Estado |
|---|---|
| 1 · Ejercicio previo: pipeline mínimo de embeddings | Analizado (§1) |
| 2 · Nuestro punto de partida, medido | Hecho (§2) |
| 3.1 · Artículo 1: del texto a la geometría semántica | Analizado (§3.1) |
| 3.2 · Rama `session_07_live`: patrones de código | Analizada (§3.2); normalización propuesta (§3.3) |
| 3.4 · Artículo 2: selección de modelos | Analizado y medido (§3.4) |
| 3.5 · Artículo 3: estrategias de chunking | Analizado y medido (§3.5) |
| 3.6 · Artículo 4: chunkers del proyecto y material local | Analizado y medido (§3.6) |
| 3.7 · Enfoque propio y cómo se defiende | Hecho (§3.7) |
| 4–7 · Decisiones, versión recomendada, fases y experimentos | Propuesta final |

---

## 1 · Qué pide el ejercicio previo y qué tomamos

Presupuesto JSON → un chunk por componente con cabecera del padre → `text-embedding-3-small` (1536) en
lotes de 100 → vectores por HTTP, sin persistir. Cierra con `compare.py` (coseno con la biblioteca
estándar) sobre tres parejas. Fuera: otros troceados, comparar modelos, contexto con LLM, persistencia,
búsqueda y métricas. La persistencia llega en la sesión 8; las métricas formales, más tarde.

| El ejercicio | Aquí | Motivo |
|---|---|---|
| Módulo `app/embedding_pipeline/` con schemas, router y cliente propios | Schemas en `app/schemas/`, router en `app/routers/`, red solo en `llm_client.py`; troceado y métricas en un paquete puro (`app/rag/`, nombre provisional) | Reglas de `AGENTS.md` |
| `OpenAI` directo con `OPENAI_API_KEY` | `AsyncOpenAI` contra LiteLLM; `llm_client.embed` ya existe (de uno en uno) → falta el lote | Un único punto de salida, coste y trazas |
| Entrada: `Budget` con `components` | Entrada: nuestros `Document` (ya limpios y seudonimizados) | No se abre un segundo camino que salte PII y limpieza |
| Horas y año en el texto embebido | Solo en metadatos (ADR 0006 y 0007) | Es lo contrario del curso: **se mide** (E3) |
| `chunk_id = presupuesto::componente` | Igual en forma, sobre el `source_id` opaco | Trazable sin revelar numeración |
| `metadata: dict` | `ChunkMetadata` tipado | Un typo falla al validar, no al filtrar |
| `POST /embeddings/ingest` devuelve vectores | CLI primero; endpoint solo si el directo lo pide, en `/api/v2`, con token de servicio y sin devolver vectores | 1.561 vectores de 1536 por HTTP son decenas de MB y datos derivados confidenciales |
| Umbrales 0,6 / 0,4 | Margen entre parejas, además en español y con pares del dominio | El curso obtuvo 0,596 / 0,192 / 0,541: la pareja ambigua casi iguala a la buena |

Fallos de la referencia que no se copian:
- `zip(batch, vectors)` sin comprobar longitud ni `index`: si faltan vectores, se pierden chunks en silencio.
- Reintentos propios (1, 2, 4 s) encima de los del SDK: se multiplican. Aquí, un solo nivel.
- Sin guarda de 8.191 tokens por entrada ni tope de tokens por lote; tampoco detecta `chunk_id` repetidos.
- `total_estimated_hours` no se contrasta con la suma de componentes (en la muestra de 15/52 cuadra por suerte).
- Endpoint síncrono, sin autenticación, y errores del proveedor copiados al log (podrían llevar texto del corpus).
- El coste sale del recuento propio; mejor el `usage` de la API.

## 2 · Nuestro punto de partida, medido

### 2.1 Corpus (1.561 documentos, 95.641 tokens `cl100k_base`)

| Fuente | Docs | p50 / p95 / máx (tok) | Observación |
|---|---|---|---|
| Presupuestos | 185 (127 proyectos) | 256 / 285 / 321 | Cero huérfanos y obesos: **ya son buenos chunks**. Hay varias autoridades por proyecto (48 textos idénticos) |
| Transcripciones | 1.226 turnos (155 reuniones) | 33 / 54 / 62 | Un turno no es un chunk: 45 con < 20 tokens y 505 con texto repetido |
| Propuestas | 150 secciones (30 docs) | 40 / 75 / 97 | Sin `sector` ni `project_type` en ninguna; duplican al presupuesto |

Vectorizar todo cuesta **≈ 0,002 USD** (a 0,02 USD/M). El coste de RAG no está en los embeddings: está en
el contexto que se inyecta y en la salida. No se optimizan dimensiones ni modelo por coste.

### 2.2 Cinco problemas que hay que resolver antes o durante

1. **«Un componente = un chunk» no encaja tal cual.** Nuestro equivalente es la fase (1.023), pero solo hay
   **50 textos de fase distintos**: sin cabecera son duplicados y con ella solo discrimina la cabecera. Además,
   el `Document` guarda horas por fase, no por tarea. Es un límite del corpus sintético, no del método.
2. **El golden tiene techo.** 220 de 249 relevantes están indexados; 122 de 150 consultas los tienen todos y
   **17 no tienen ninguno** (cuarentena o descarte).
3. **El golden mide encontrar lo conocido.** El relevante principal es el propio proyecto, con las mismas
   palabras; en producción aún no existiría. De los 99 relacionados, 47 son posteriores y se eligieron al azar:
   144 de 198 proyectos del mismo sector y tipo no están marcados. Solo hay 5 consultas sin cobertura.
   La transcripción de la consulta está también en el corpus.
4. **Nombres reales de cliente en el texto.** 29 de 150 secciones de propuestas y 28 de 1.226 turnos conservan la razón social
   que en presupuestos se minimiza (aquí son ficticias). Se vectorizarían y saldrían hacia el proveedor.
   La sesión 6 dio cero fugas porque comprobaba personas, contactos y códigos, no organizaciones.
5. **Referencias cruzadas rotas.** Las 30 referencias `ref-…` de las propuestas no casan con ningún presupuesto.
   Causa probable, por confirmar: el id opaco incluye el nombre de la fuente.

Menores: `count_tokens` usa `o200k_base` y 3-small usa `cl100k_base`; `encoding_for_model` no reconoce el
alias `openrouter/openai/…`; el golden usa `BUDGET-…` y el índice `ref-…`, así que la eval necesita la sal.

### 2.3 Hipótesis que traemos de fuera (x-rag-lab)

Híbrida 0,77 frente a 0,67 vectorial y 0,79 BM25; con reranker, 0,91. Orden de inversión: híbrida → troceo →
reranker → modelo mayor → LLM en la consulta. Son otro corpus y otro modelo (ventana de 128 tokens): aquí no
hay truncado, así que el tamaño pesará menos. Se comprueba, no se da por hecho.

## 3 · Aprendizajes de la sesión

### 3.1 Artículo 1 · Embeddings: del texto a la geometría

| Idea | Qué cambia aquí |
|---|---|
| Importan direcciones y distancias relativas; la «similitud» depende de los positivos del entrenamiento | El corpus es español con jerga técnica inglesa: la prueba de cordura se hace **en español y mezclado**, no solo en inglés |
| Coseno, producto escalar y euclídea ordenan igual con norma 1; la métrica la fija el modelo | Una función, coseno. La norma 1 se **comprueba** sobre los vectores del proxy, no se supone |
| Las funciones lanzan error con dimensiones distintas o norma cero | Nuestro `_cosine` (`app/state/semantic_cache.py`) devuelve 0,0: no da falsos aciertos, pero una caché con otra dimensión fallaría siempre en silencio. Se unifica en un módulo puro; la caché lo registra y degrada |
| Parejas: otras palabras · mismo dominio y otra función · solape ambiguo | Se suma a F3 el **negativo difícil** que no traía el ejercicio previo. Seis parejas más sus equivalentes en español |
| Números, fechas y códigos no se buscan por vector | Contradice el propio ejercicio, que mete horas y año en el texto. Refuerza ADR 0006 como opción base de E3 |
| Palabras raras exactas: BM25 | El curso deja la híbrida para la **sesión 10** y las métricas para la **11** |
| 0,2–0,5 entre ajenos es normal; calibrar con pares propios | E5. El umbral 0,92 de la caché semántica tampoco está calibrado con pares: se anota |
| El modelo importa mucho más que la métrica | Se decide con el artículo 2; D-7.9 queda como provisional |

Matiz: el artículo explica el suelo de 0,2–0,5 por la maldición de la dimensionalidad. Con vectores aleatorios de
1.536 dimensiones el coseno rondaría 0 (± 0,03); el suelo se debe a idioma y dominio comunes. La regla práctica no cambia.

Ajuste de alcance: BM25 se mantiene **solo como línea base de evaluación** (E0). La fusión RRF pasa a la sesión 10 y
NDCG a la 11; aquí bastan hit@k, recall@k y MRR porque el golden ya existe.

### 3.2 Rama `session_07_live` · patrones

La rama reorganiza el servicio en `foundation / domain / generation (cag, rag, agentic, conversation) / ingestion / api`,
con un conductor, un `dependencies.py` que cablea y un `ARCHITECTURE.md` como contrato.

| Patrón | Lo tomamos | Cómo |
|---|---|---|
| Tabla «puede / no puede importar» por capa | **Sí** | Con test de imports; la referencia no lo tiene y la incumple (4 imports de `foundation` hacia dominio y generación, un ciclo con `conversation`) |
| CAG, RAG y agéntico se encuentran solo en el conductor | **Sí** | RAG no importa `state/` ni el crítico; entrará como paso de `llm_service` cuando toque |
| «¿Dónde va mi código nuevo?» | **Sí** | `AGENTS.md` ya hace de guía por archivo; se añade la tabla de capas a `docs/architecture.md` |
| `Chunker` + registro por nombre + render único | **Sí** | `app/rag/chunking/{base,registry,structural,…}` |
| `embedding/`, `analysis/` separados del troceado | **Sí** | `analysis` puro: coseno, percentiles, comparador |
| `dependencies.py` como cableado | **Solo para lo nuevo** | Hoy hay estado global en seis módulos; se migra al tocarlo |
| `dimensions` como parámetro; estrategia cara que se declara | **Sí** | Las de pago, nunca por omisión |
| Trocear una vez y medir p50/p95, huérfanos, obesos | **Sí** | Con **la misma cabecera** para todas y sumando embeddings |
| Carpetas vacías reservadas para la sesión 8 | No | Se crean con su código |
| Coste en atributo del chunker; `chunk_id` sin estrategia; fallo LLM tragado; metadatos `dict` | No | Resultado con coste y degradados; huella con estrategia y versión; metadatos tipados |
| Endpoint `/compare` sin autenticación y «vacío = todas» | No | CLI; si hay endpoint, con token y lista explícita |
| LangChain y NLTK para trocear | De momento no | Estructural y jerárquica no los necesitan; la recursiva son pocas líneas |

### 3.3 Normalización de nuestro código (propuesta)

Medido con un grafo de imports: 13.700 líneas, **4 ciclos entre paquetes** y un archivo de 1.304 líneas.

| Problema | Detalle | Arreglo |
|---|---|---|
| `services ↔ state`, y `attachments` y `security` → `services` | Solo por `services/errors.py` | Bajar los errores a un módulo base |
| `context ↔ ingestion` | El camino online importa la ingesta por `cleaning/normalize` (no arrastra pandas: comprobado); la ingesta importa `context/examples` por tarifas y roles | Reglas de negocio puras y tarifas en un módulo neutro |
| `observability ↔ services` y la ingesta → `services` | La detección de PII vive dentro de `guardrails.py` | Separar detector (base) de política (guardrails) |
| `config ↔ observability` | Import diferido | Configurar Langfuse desde `main` |
| `services/llm_service.py` | Prepara, cachea, genera, transmite, revisa y mide | Partir por etapas y dejar el conductor fino |
| `docs/decisions/README.md` | Índice sin ADR 0006 ni 0007 | Completarlo |

Dos caminos:
- **(a) Migración completa** al árbol de la referencia: afecta a los 93 archivos de `app/`, a los imports de 61 de tests, evals
  y scripts, y a la lista de `check_structure`. Paridad visual con el curso; ningún cambio de comportamiento, revisión difícil y los ciclos siguen.
- **(b) Contrato con test, cortar los 4 ciclos y código nuevo ya en capas.** Lo antiguo se mueve al tocarlo.

**Recomendación: (b)**, en commits sin cambio de comportamiento y antes de F1. Partir `llm_service.py`, aparte, al final
o en otra rama: es lo más delicado y RAG no se conecta aún.

### 3.4 Artículo 2 · Selección de modelos

**Ideas.** Cinco ejes (dimensiones, idioma, dominio, hosting y coste, licencia); MTEB solo como filtro grueso; el
troceado puede variar el resultado tanto o más que el modelo (Vectara, NAACL 2025, citado por el artículo); Matryoshka con `dimensions` o
recorte más renormalización; elegir con datos propios. El curso fija `text-embedding-3-small` a 1536.

**Los ejes en nuestro caso** (1 irrelevante, 5 restricción dura):

| Eje | Curso | Aquí | Por qué cambia |
|---|---|---|---|
| Dimensiones | 2 | 1 | 1.561 documentos a 1536 floats de 4 bytes ocupan ≈ 10 MB |
| Idioma | 3 | 4 | Todo el corpus y las consultas en español con jerga inglesa; el curso cruza español e inglés |
| Dominio | 2 | 3 | Presupuestos generados con plantilla: frases casi iguales, hace falta discriminar dentro del dominio |
| Hosting y coste | 3 | 2 | ≈ 0,002 USD por índice completo; ya hay proxy |
| Licencia y privacidad | 1 («no hay datos sensibles») | **3 hoy, 5 con datos reales** | El catálogo marca el corpus como `confidential`; ADR 0007 obliga a revisarlo |

**Medición propia** (2026-11-29, proxy LiteLLM → OpenRouter, 23 textos del curso y sus traducciones, ningún dato del
corpus). Coseno; *margen* = cercana − negativo difícil (pareja 1 frente a 2 del artículo 1):

| Modelo | Dims | ES cercana | ES difícil | **Margen ES** | Margen EN | Margen ES→EN | ES genérica |
|---|---|---|---|---|---|---|---|
| 3-small | 1536 | 0,600 | 0,325 | **0,275** | 0,364 | 0,393 | 0,564 |
| 3-small | 768 | 0,602 | 0,337 | 0,265 | 0,356 | 0,359 | 0,559 |
| 3-small | 256 | 0,603 | 0,350 | 0,253 | 0,360 | 0,309 | 0,540 |
| 3-large | 3072 | 0,570 | 0,295 | 0,275 | 0,314 | 0,459 | 0,581 |
| bge-m3 | 1024 | 0,615 | 0,468 | 0,147 | 0,151 | 0,162 | 0,598 |
| qwen3-embedding-8b | 4096 | 0,882 | 0,610 | 0,272 | 0,187 | 0,257 | 0,778 |
| gemini-embedding-001 | 3072 | 0,803 | 0,653 | 0,150 | 0,151 | 0,193 | 0,782 |

*Margen ES→EN*: pareja A cruzada frente a la difícil cruzada; las dos parejas no comparten texto, es solo orientativo.

Qué se saca:
1. Se reproducen los números del curso (0,596 / 0,192 / 0,541): el proxy no altera el modelo.
2. **Los umbrales no se trasladan**: 0,65 es «ajena difícil» en gemini y «casi idéntica» en 3-small. Todos separan en la dirección correcta.
3. **Margen no es calidad**: cada modelo tiene su escala y hay una pareja por caso. Decide el orden sobre el golden (E6), no esta tabla.
4. **3-large no mejora el margen en español** de esta pareja (0,275 en los dos); sí en la pareja A y en la cruzada.
5. **Matryoshka pierde poco**: 0,275 → 0,265 → 0,253. `dimensions` funciona a través del proxy y cortar en local da lo mismo (coseno 1,000) **si se renormaliza**: sin hacerlo, el producto escalar da 0,128 en vez de 0,581. El coseno no se altera: lo que se rompe es todo lo que asume norma 1.
6. **Los años no se distinguen**: «2024» y «2023» de la misma app dan 0,951; mismo año y otro proyecto, 0,590. Es la prueba de que el año va a filtro.
7. Norma entre 0,9995 y 1,0006 (no exacta): la aserción lleva tolerancia 1e-3.
8. Latencia en serie 362–575 ms por texto; 23 en lote, entre 0,55 y 2,7 s. El lote compensa.
9. bge-m3 y qwen3 están en el mismo proxy: **se puede medir un modelo de pesos abiertos sin montar GPU** y saber qué costaría salir de la API.

Qué no seguimos del artículo: MiniLM local (arrastra PyTorch y x-rag-lab ya midió un MiniLM multilingüe: 0,72 frente a 0,89 de E5 large);
Batch API (descuento irrelevante a 0,002 USD). Los precios y MTEB de mayo de 2026 no se copian al repo sin verificarlos.
Dos fuentes chocan sobre qué importa más: el artículo, el troceado; en x-rag-lab el modelo dio +17 puntos y la
híbrida +8, pero partía de un modelo que truncaba a 128 tokens. Aquí nada se trunca: se espera menos efecto del modelo.

### 3.5 Artículo 3 · Estrategias de chunking

**Ideas.** Cuatro familias (mecánicas, estructurales, semánticas y contextuales, estas como complemento); la unidad
depende de **qué necesita recuperar el RAG**; recursiva 400–512 con 10–20 % como punto de partida; si hay
estructura, usarla; padre–hijo es arquitectura de recuperación y no se introduce hasta que la plana funcione;
**estrategia distinta por tipo de documento**; medir antes de comprometer.

#### Medido en local, sin API (127 proyectos, mayor autoridad; BM25 con la transcripción como consulta)

| Unidad | Chunks | Textos distintos | p50 | < 20 tok | Propio hit@1 / hit@5 | Otros relevantes recall@5 |
|---|---|---|---|---|---|---|
| Proyecto entero | 127 | 127 | 259 | 0 | **0,99 / 1,00** | 0,61 |
| Fija o recursiva 512 | 127 | 127 | 259 | 0 | 0,99 / 1,00 | 0,61 |
| Fija 128/20 | 350 | 350 | 128 | 0 | 0,99 / 1,00 | 0,62 |
| Recursiva 128 | 337 | 320 | 110 | 0 | 0,99 / 1,00 | 0,62 |
| Frases | 2.319 | 561 | 14 | 2.109 | 0,63 / 1,00 | 0,48 |
| Fase **sin** cabecera | 706 | 48 | 16 | 581 | 0,01 / 0,04 | 0,03 |
| Fase **con** cabecera | 706 | 603 | 41 | 0 | 0,41 / 0,67 | 0,15 |
| Padre–hijo | 833 | 730 | 42 | 0 | 0,99 / 1,00 | 0,55 |

133 consultas evaluables (127 con el principal indexado; 62 con otros relevantes). Puntuación por proyecto = su mejor chunk.

Cuatro conclusiones que cambian el plan:
1. **El golden está saturado.** Con BM25 y sin partir nada, el propio proyecto sale siempre entre los 5 primeros.
   Ningún embedding, modelo ni troceado puede mejorarlo: los experimentos previstos **no tendrían poder** con él.
2. **A 400–512 tokens no hay nada que trocear.** El presupuesto mayor tiene 321 tokens, la reunión entera 319 y los contratos con texto
   156–247. Fija, recursiva y «proyecto» dan **los mismos chunks**. Comparar estrategias exige documentos largos.
3. **La cabecera manda**: hit@5 de 0,04 a 0,67 solo por añadirla. Es la versión medible de la ganancia estructural que cita el artículo.
4. **El proyecto entero no es aquí el «promedio difuso» que advierte el artículo**: es corto y monotemático. Pero eso
   vale para «proyectos parecidos»; para «¿cuánto costó una autenticación?» la unidad es la fase. Son **dos tareas**, y con
   48 textos de fase distintos, la segunda se resuelve mejor agregando horas con SQL que buscando por vector.

#### Catálogo del artículo frente a las clases de `session_07_live`

El artículo dice doce y lista trece. La rama implementa **ocho**, todas detrás de `Chunker`: se portan a nuestro contrato
(`Document` → `ChunkingResult`), con render y cabecera únicos. Las otras cinco quedan explicadas (la segmentación por temas se añade en §3.6).

| Estrategia | En la rama | Aquí | Tipo de documento donde tiene sentido | Motivo |
|---|---|---|---|---|
| Estructural | Sí | **Base** | Presupuestos, propuestas | Entidad del negocio con cabecera |
| Recursiva | Sí | **Se porta** | Documentos largos (memorias, pliegos) | Referencia a batir; sin LangChain |
| Fija | Sí | **Se porta** | Línea base | El recorte del artículo añade una cola repetida si el final ya estaba cubierto; la clase de la rama lo evita |
| Ventana de frases | Sí | **Se porta** | Contratos, pliegos | Aquí 91 % de huérfanos; útil para enseñar la trampa |
| Jerárquica | Sí | **Se porta, sin recuperación padre–hijo** | Documentos largos | El artículo pide que la plana funcione antes |
| Semántica | Sí | **Se porta, de pago, no por omisión** | Documentos multitema sin estructura | Plantillas repetidas: peor caso según el propio artículo |
| Proposicional | Sí | Se porta, de pago | Contratos, legal | Solo en B (en C, si D-7.14) |
| Contextual (Anthropic) | Sí | Se porta, de pago | Chunks que pierden sentido | Frente a nuestra cabecera estática, que cuesta 0 |
| Ventana deslizante | No | Parámetro `step` de la fija; **ventana de turnos** en reuniones | Transcripciones | Cubre la estrategia sin clase nueva |
| Clúster semántico | No | Solo explicada | Mesas redondas | Rompe la cita: el chunk no tiene lugar en el original |
| *Late chunking* | No | Solo explicada | Documentos largos | Requiere vectores por token. La API de embeddings de OpenAI no los expone, aunque el artículo lo sugiera |
| Agéntica | No | Solo explicada | Corpus muy heterogéneo | El tipo ya lo da el catálogo: elegir estrategia es una tabla |
| Dependiente de la consulta | No | Solo explicada | Manuales | Multiplica el índice; hay dos tareas conocidas, no N |

**Estrategia por tipo, como dato** (la agéntica sin agente): presupuesto → estructural; reunión → ventana de turnos por
hablante; propuesta → estructural por sección con cabecera; memoria, pliego o adjunto largo → recursiva.

Coste extrapolado desde la tabla del curso a nuestras 706 fases, en serie: contextual ≈ 1,65 USD y 40 min;
proposicional ≈ 0,09 USD y 34 min. Semántica: céntimos o menos. Se limitan a B (y a C, si D-7.14).

#### Corpus de evaluación

El corpus ingerido no basta para comparar estrategias. La solución está en §3.6: **hay material local real**, no hace falta fabricar documentos largos.

Reparos a las cifras del artículo (no se copian como propias): Chroma, Vecta, Azure y NAACL van citados sin verificar;
`LLMSemanticChunker` decide cortes y no genera proposiciones, aunque el artículo los junte; «un millón de llamadas» de la semántica son
entradas (la API admite lotes); el ejemplo de recursiva cuenta **caracteres**, no tokens; el prompt proposicional pide una lista y
exige `json_object` con una clave.

### 3.6 Artículo 4 · Chunkers del proyecto, y el material que ya teníamos

#### Corrección: sí hay base para experimentar

En §2 y §3.5 solo medí `data/ingestion/documents`, que es pequeño y de plantilla. En local hay bastante más:

| Corpus | Qué es | Tamaño | Etiquetas que ya trae | Límite |
|---|---|---|---|---|
| **A** · Histórico | Nuestros presupuestos ingeridos | 127 proyectos | Golden conocido (saturado) | Plantilla |
| **B** · Curso | `budgets_sample.json` y `test_queries.json` de `session_07_live`, por ruta local | 17 presupuestos, 60 componentes, uno de 1.391 tokens | 6 consultas | En inglés, sin relevancia marcada |
| **C** · Clases | Transcripciones de las 7 sesiones (`memory/_raw/videos`) | **163.000 tokens**, 16–32 mil cada una, 16.637 cues con tiempo | **467 consultas con minuto exacto**, de las notas de `memory/videos` | Voces y nombres de terceros: solo local |
| **D** · Licitaciones | ZIP de PLACSP (octubre de 2026) | **2.958 licitaciones TIC reales**, 2.943 títulos distintos, 352 con más de 400 palabras | **265 códigos CPV** puestos por personas | Licencia en `review`; los pliegos son enlaces, no textos |
| **E** · Adjuntos | PDF del stress test | Hasta 262.000 tokens | Requisitos plantados | Relleno repetido: 2.189 líneas distintas de 12.978 |

C es justo el caso del artículo 4: reuniones largas con temas que se interrumpen y vuelven. D es el caso «proyecto parecido» con textos y etiquetas reales.

**Medido sobre C** (BM25 local; acierto = el chunk cubre el minuto citado, ± 60 s; una consulta = 0,21 puntos):

| Tamaño/solape | Chunks | hit@1 | hit@5 | hit@20 | Tokens de contexto @5 |
|---|---|---|---|---|---|
| 64/0 | 2.804 | 0,52 | 0,74 | 0,84 | 320 |
| 128/20 | 1.509 | 0,57 | 0,77 | 0,87 | 640 |
| 256/40 | 752 | 0,63 | 0,82 | 0,89 | 1.280 |
| 512/80 | 376 | 0,69 | 0,86 | 0,91 | 2.560 |
| 1024/160 | 190 | 0,72 | 0,87 | 0,94 | 5.120 |
| 2048/320 | 96 | 0,72 | 0,90 | 0,96 | 10.240 |

Aquí el troceado **sí** se nota y hay margen. El acierto sube con el tamaño, como avisan las fichas; a contexto igual no:
5 chunks de 512 (0,86) empatan con 20 de 128 (0,87), ambos con 2.560 tokens. Las comparaciones se harán **a presupuesto de contexto fijo**.
Es una cota optimista: las notas se redactaron a partir de esas transcripciones.

**Medido sobre D** (BM25 solo con el título, 400 consultas): de los 5 primeros, el 17 % comparte un CPV específico;
al azar, el 3 %. Margen amplio para que lo semántico demuestre algo. El CPV es una etiqueta ruidosa: se usa para comparar, no como verdad.

#### Qué pide el artículo y qué tomamos

| Idea | Aquí |
|---|---|
| Dos chunkers especializados con interfaz común, no uno con condicionales | **Sí.** Se añade `TopicSegmentationChunker`, que la rama del directo **no** trae: son **nueve** estrategias |
| Enrutar por `document_type` en el cuerpo | Enruta el **catálogo** por `source_name`: el cliente no elige el tratamiento |
| Cabecera dentro del texto, metadatos fuera, ids trazables | **Sí**, los tres |
| Regla: lo que cambia el significado va al texto; lo discreto, a metadatos | **Sí.** El artículo pone año, complejidad y horas en metadatos y su propio ejemplo los embebe: E3 lo zanja |
| Cabecera de reunión con cliente y participantes | **No.** Sector, tipo de proyecto y fase; personas y cliente, fuera (ADR 0007) |
| Segmentar con MiniLM local y umbral 0,55 | Con 3-small en lotes: segmentar las 7 clases cuesta ≈ 0,003 USD y evita PyTorch y un modelo inglés sobre español. Umbral por **percentil**, no fijo |
| Comparar cada intervención solo con la anterior | Ventanas de varios turnos: «sí, claro» baja la similitud sin cambiar de tema. Mínimo y máximo de tokens por bloque |
| «Componente anormalmente largo: ¿se parte o se acepta?» | Hasta 800 tokens se acepta; por encima se marca y se parte con recursiva **repitiendo la cabecera**; más de 8.191, error |

Línea base gratuita para la segmentación: *TextTiling* (cohesión léxica por ventanas), sin ningún modelo.

Fallos que no se copian: `IngestRouter` pasa un documento donde `JSONStructuralChunker` espera una lista; la interfaz base
(`dict | str`) no coincide con ninguna de las dos clases; `KeyError` opaco; saltos de línea escapados dos veces;
nada genera el título «Topic block» que muestra el ejemplo.

### 3.7 Enfoque propio y cómo se defiende

Regla: **cubrir cada tema del curso con una pieza ejecutable y separarse solo con un dato o una restricción escrita.**

| Tema | Cómo lo cubrimos | Nos separamos en | Defensa en una frase |
|---|---|---|---|
| Qué es un embedding y métricas | `compare.py` y módulo puro de similitud con las tres métricas y su equivalencia como test | Error en vez de 0 ante dimensiones distintas | Un fallo silencioso es peor que uno ruidoso |
| Prueba de cordura | Mismas parejas, más español y negativos difíciles | Margen, no umbral fijo | El curso ya obtuvo 0,596 donde esperaba > 0,6 |
| Elección de modelo | Los cinco ejes puntuados y la tabla medida | Nada en la elección: 3-small a 1536 | Mejor margen/coste, ya integrado; cambiar cuesta 0,002 USD |
| Matryoshka | 1536 / 768 / 256 medidos, y el error de no renormalizar como test | No se adopta | 10 MB no justifican perder margen |
| Privacidad y licencia | Pesos abiertos medidos por el proxy (bge-m3 o qwen3) | Plan de salida escrito | Si un contrato prohíbe la API, ya sabemos qué se pierde |
| Un componente = un chunk | Se implementa y se mide como variante (E2) | Base: proyecto entero | Solo hay 50 textos de fase distintos |
| Números en el texto | Variante medida (E3) | Base: en metadatos | 2024 frente a 2023 da 0,951 |
| Endpoint `/embeddings/ingest` | CLI; endpoint opcional con token | No devuelve vectores | Son datos derivados confidenciales y decenas de MB |
| Arquitectura por capas | Contrato con test y conductor único | Sin mover carpetas en bloque | Su propio contrato se incumple porque nadie lo prueba |
| Catálogo de estrategias | Las 8 de la rama y la segmentación por temas, medidas; las 4 restantes explicadas con su motivo | Render y cabecera únicos; las de pago no salen por omisión | Comparar con cabeceras distintas mide la cabecera |
| Estrategia por tipo de documento | Tabla como dato sobre el catálogo | Sin agente que decida | El tipo ya se conoce |
| Transcripciones | Segmentación por temas con 3-small y *TextTiling* como base | Ni MiniLM ni umbral 0,55 | El umbral es de otro modelo e idioma; 0,003 USD no justifican PyTorch |
| Enrutado por tipo | Lo decide el catálogo | Sin `document_type` del cliente | Un cliente no debe elegir cómo se trata un dato confidencial |
| Medir antes de elegir | Cuatro corpus y BM25 como línea base | El golden actual solo sirve de humo | BM25 ya acierta el 100 %: no puede discriminar |

## 4 · Decisiones

Recomendación del director. Solo las marcadas ★ necesitan tu respuesta.

| Id | Decisión | Recomendación |
|---|---|---|
| D-7.1 | Unidad del índice | Según la tarea: proyecto entero para «parecidos»; fase con cabecera para «componentes». Horas por tarea: agregación SQL, no vector |
| D-7.2 | Varias autoridades | Un chunk por proyecto, el de mayor autoridad; las demás, enlazadas |
| D-7.3 | Reuniones | Segmentación por temas; si la reunión cabe en 512 tokens, un solo chunk. Fuera del índice de la eval |
| D-7.4 | Propuestas | Fuera hasta cerrar F0 (razón social, sector y enlace) |
| D-7.5 | Estrategias | Nueve: las ocho de la rama más segmentación por temas. Semántica, proposicional y contextual, solo con lista explícita |
| D-7.6 | Persistencia | En memoria y caché local de vectores por huella, incluida en el olvido. pgvector, sesión 8 |
| D-7.7 ★ | Golden de analogía propio | Deja de bloquear gracias a C y D. 20–30 consultas sobre A revisadas por ti, al final; si no puedes, se declara el hueco |
| D-7.8 | Salida al proveedor | A seudonimizado tras F0; consulta limpia de PII; D, texto público |
| D-7.9 | Modelo | `text-embedding-3-small` a 1536; identidad del índice = modelo + dimensión + versión del troceador |
| D-7.10 | Conexión con `/sessions` | No en esta sesión |
| D-7.11 ★ | Normalización | Camino (b): test de capas, cortar 4 ciclos, sin mover carpetas en bloque |
| D-7.12 | Paquete | `app/rag/` con `chunking/`, `embedding/`, `analysis/` |
| D-7.13 | Corpus | A, B, C y D; E solo como carga. Ni textos ni vectores de B, C y D se versionan: solo scripts y métricas agregadas. C y D, capa `eval`, nunca al índice del producto |
| D-7.14 ★ | ¿C puede salir a la API de embeddings? | Son grabaciones de terceros con nombres. **Por defecto no**: BM25, *TextTiling* y estrategias mecánicas en local. Con tu visto bueno, tras tachar nombres con Presidio; si no, modelo local |

## 5 · Versión recomendada

| | Mínima | **Recomendada** | Completa |
|---|---|---|---|
| Código | Estructural, embedder, `compare.py` | Nueve estrategias, embedder por lotes, comparador, evaluador | + endpoint, reranker, RRF, `/sessions` |
| Orden del código | Igual que hoy | Test de capas y 4 ciclos cortados | Migración al árbol del curso |
| Evaluación | Sanity check | C y D con línea base; A como humo; B para la tabla del curso | + golden de analogía grande y generación |
| Cubre el temario | Artículos 1, 2 y parte del 4 | **Los cuatro y el directo** | Adelanta las sesiones 8, 10 y 11 |
| Defensa | «Cumple el enunciado» | «Cada decisión tiene un número propio» | Difícil de terminar y de revisar |
| Gasto estimado en API | < 0,01 USD | < 1 USD | Sin estimar |

**Recomiendo la intermedia.** Cubre todo el temario con piezas ejecutables y no pisa lo que el curso enseña después.

### Estado

**F0 hecha.** Reingesta: mismos 1.561 ids; 0 nombres de cliente (72 comprobados, incluidos dos sin presupuesto) en las tres fuentes;
las 30 referencias de las propuestas usan ya el id del presupuesto; 26 propuestas enlazan y heredan sector y tipo, y 4 no,
porque su presupuesto está en cuarentena o descartado (no se hereda de un dato no publicado);
155/155 reuniones se reconstruyen. Se cerró además una fuga de personas: cuatro autónomos en mayúsculas.

**FN hecha.** Cero ciclos en el contrato, sin excepciones (`tests/test_layers.py`, ADR 0008). Bajaron `errors`, `domain` y
`privacy`; un solo acceso a Langfuse. El ADR de troceado y modelo pasa a ser el 0009.

**F1 hecha.** Siete estrategias sin red (la deslizante es `step` de la fija; la ventana de turnos, `block_window`). Medido sobre A:
`structural` da 1.087 chunks con 373 cuerpos distintos y 581 huérfanos (< 20 tokens sin cabecera); fija, recursiva y ventana de
bloques a 512 dan lo mismo que `whole`. Al medir apareció otro defecto del corpus, ya corregido: Presidio tomaba «mvp» o «Conector» por
personas y ponía un nombre falso en la cabecera de 40 presupuestos.

**F2 hecha.** `embed_many` por lotes, emparejado por `index`, con dimensión y norma comprobadas y sin reintentos propios; caché de
vectores sin texto, incluida en el olvido. Comprobado contra el proxy real con textos de ejemplo.

**F3 hecha.** Siete configuraciones de modelo sobre 22 parejas. Con negativos del dominio, 3-small a 1536 sigue siendo la elección: 3-large no
gana en las difíciles y bge-m3 invierte dos. Informe: `docs/embedding-sanity-check.md`. Gasto: < 0,001 USD (estimado; el proxy no lo informa).

**F4 hecha.** 467 preguntas sobre las clases y 400 sobre las licitaciones, con línea base BM25. A presupuesto de contexto fijo el resultado
de §3.6 se invierte: en las clases, con 1.280 tokens, recursiva de 64 acierta 0,861 y la de 512, 0,807; con 2.560, 0,895 y 0,861. El chunk
grande solo parecía mejor porque gastaba más. Las clases con buscador vectorial se rechazan en el código (D-7.14).

**F5 hecha.** Doce estrategias en el registro (ocho gratuitas). Sobre la muestra del curso se reproduce su tabla: proposicional da 406 chunks de 60
componentes con 388 huérfanos; contextual, 60 chunks de 106 tokens. Con `gpt-4o-mini`, 0,006 USD cada una; con el modelo principal, 0,25 y
0,17 USD por lo mismo (×37). **Gasto acumulado: ≈ 0,85 USD**, casi todo de lanzar dos veces esa prueba con el modelo principal por omisión; de
ahí el tope por dinero. Segmentación por palabras frente a recursiva en las clases: empate (0,857 y 0,861 a 2.560 tokens).

**F6 hecha**, salvo el golden de analogía (D-7.7, sin respuesta: hueco declarado). E1–E7 en [`experiments-session-7.md`](experiments-session-7.md);
ADR 0009; `docs/session-7.md`; `scripts/preflight_s07.py`. Tres cosas que no se esperaban: 3-large a 1536 mejora a 3-small en licitaciones (decisión
pendiente); la cabecera **no** ayuda a la vectorial en el golden débil de A; y el SDK de Langfuse trazaba también el cliente «sin trazas» (corregido).

### Fases

| Fase | Qué | Criterio de hecho |
|---|---|---|
| **F0 · Corpus apto** (hecha, 2026-11-29) | Razón social en reuniones y propuestas; enlace propuesta → presupuesto; sector en propuestas; reuniones reagrupables desde los turnos. Reingesta | 0 razones sociales en la salida; 30/30 referencias con el id del presupuesto; olvido y tests en verde |
| **FN · Normalización** (hecha, 2026-11-29) | Test de capas (sin excepciones); cortar los 4 ciclos; tabla de capas en `docs/architecture.md`; índice de ADR | Cero ciclos; mismos tests sin cambiar aserciones; commits sin cambio de comportamiento |
| **F1 · Contratos y troceado sin red** (hecha, 2026-11-29) | `Chunk`, `ChunkMetadata`, `ChunkingResult`; `Chunker`, registro, enrutado por catálogo; estructural, fija (con `step`), recursiva, ventana de frases, jerárquica; política de chunks largos; `cl100k_base`; spec viva | Puro y determinista; misma cabecera para todas; ids únicos con estrategia y versión; tests sin red |
| **F2 · Embedder** (hecha, 2026-11-29) | `llm_client.embed_many`: lotes por nº y tokens, emparejado por `index`, dimensión y norma comprobadas, coste por `usage`, un solo nivel de reintentos, log sin texto; caché por huella y su borrado en el olvido; coseno único que lanza error | Tests con cliente falso: desorden, faltantes, dimensión, 429, > 8.191; el olvido borra los vectores |
| **F3 · Similitud y modelos** (hecha, 2026-11-29) | `scripts/compare.py`; parejas en inglés, español y cruzadas; tabla de modelos y Matryoshka de §3.4 reproducible; `docs/embedding-sanity-check.md` | Margen positivo frente al negativo difícil; norma ± 1e-3 |
| **F4 · Evaluador** (hecha, 2026-11-29) | Cargadores locales de C y D; BM25; hit@k y MRR a presupuesto de contexto fijo, precisión@5 por CPV; huella de corpus, preguntas y k; línea base y aviso | Reproduce §3.6; romper algo a propósito dispara el aviso |
| **F5 · Estrategias con modelo** (hecha, 2026-11-29) | Segmentación por temas (con *TextTiling* de base), semántica, proposicional, contextual; degradados contados; nada de pago por omisión | Coste y fallos en el resultado; tabla del directo reproducida sobre B |
| **F6 · Experimentos y cierre** (hecha salvo D-7.7, 2026-11-29) | E1–E7; ADR 0009; registro rápido; `AGENTS.md`, CHANGELOG, preflight; golden de analogía si D-7.7 | Cada decisión de §4 con su número; revisión externa sin críticos; CI en verde |

Dependencias: F0 y FN primero (independientes entre sí) → F1 → F2 → F3; F4 tras F1; F5 tras F2 y F4; F6 al final.
Cada fase es un commit o más, con su revisión externa.

## 6 · Experimentos

| Id | Pregunta | Corpus | Variantes |
|---|---|---|---|
| E1 | ¿Aporta la vectorial sobre BM25? | D (y C si D-7.14) | BM25 · vectorial · qué preguntas gana cada una |
| E2 | ¿Qué estrategia? | B y C | Las nueve: p50/p95, huérfanos, obesos, coste completo; recuperación a contexto fijo |
| E3 | ¿Cifras en el texto? | A y B | Con y sin año y horas |
| E4 | ¿Cabecera? | A y B | Sin cabecera · estática · contextual con LLM |
| E5 | ¿Umbral de abstención? | D | Pares del mismo CPV y de CPV ajeno; solape de distribuciones |
| E6 | ¿Modelo y dimensiones? | D | 3-small a 1536 y 256, 3-large, un modelo de pesos abiertos |
| E7 | ¿Segmentar por temas mejora al corte fijo? | C | Recursiva 512 · *TextTiling* · temas con embeddings |

Cuidados: tras cambiar de unidad se compara por proyecto o por minuto, nunca por chunk; una diferencia menor que unas pocas
consultas es ruido; si gana lo trivial, se escribe; las cifras no se generalizan fuera de cada corpus.

## 7 · Riesgos

- **Terceros en C.** Ni texto ni vectores salen del equipo sin D-7.14; a git, solo métricas.
- **Golden derivado.** Las consultas de C vienen de notas hechas con las propias transcripciones: compara estrategias, no mide calidad absoluta.
- **Deriva de alcance.** Persistencia (8), híbrida y reranker (10) y métricas formales (11) no se adelantan.
- **Índice obsoleto u olvido incompleto.** Huella por chunk, y toda copia nueva entra en `forget`.
- Arrastrados de la sesión 6, sin mezclar: salida truncada de `developer`, PLACSP en `review`,
  `APP_ENV: ci` en las evals, tarifa obsoleta en ejecuciones vacías y mín./máx. de tarifas XLSX.
