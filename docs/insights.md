# Insights para otros proyectos con LLMs

Prácticas aprendidas en las sesiones 2–6 del estimador, ordenadas por tema. Cada una sigue la
plantilla **principio · por qué · cuándo no**: el «cuándo no» es lo que la hace útil en otro
proyecto. Entre paréntesis, la sesión de origen; «vídeo N» es la grabación de esa sesión (detalle en `memory/videos/`). Es una lista de comprobación rápida: cada
elemento se mantiene en dos líneas.

## Contexto y prompt

- **Lleva el contexto en la llamada cuando el corpus cabe y es estable** (2). Por qué: evita
  montar retrieval cuando no aporta. Cuándo no: corpus grande o cambiante; ahí, RAG.
- **Menos es más: anonimiza y precalcula fuera del modelo** (2). Por qué: el modelo no es fiable
  con la aritmética y cada token cuesta. Cuándo no: cuando el cálculo es el juicio que se pide.
- **Orden fijo del prefijo** (2). Por qué: habilita la caché del proveedor entre peticiones.
  Cuándo no: si el proveedor no cachea, el orden importa solo para la legibilidad.
- **Mide coste y tokens cacheados al elegir formato y detalle** (2). Por qué: la calidad no
  siempre mejora con más texto. Cuándo no: no hay excepción; se mide antes de decidir.
- **El prompt es un artefacto versionado fuera del código** (4). Por qué: se lee y se compara
  como un documento, y una versión publicada no se edita: la nueva es otra carpeta con su hash.
  Cuándo no: prototipos de un día.
- **Lo que cambia en cada petición va después del último punto de caché y fuera del hash de
  versión** (5). Por qué: si no, la caché se rompe en cada turno y la versión deja de identificar
  la plantilla. Cuándo no: si el proveedor no cachea y la versión no se usa para comparar.
- **Parciales `include` desde la primera variante** (5). Por qué: plantillas que comparten el
  80 % divergen en semanas si se copian. Cuándo no: con una sola plantilla.
- **`max_tokens` acota los tokens de salida (no la entrada ni la longitud deseada)** (vídeo 1–2). Pide la longitud en el prompt (en
  palabras, algo menos de lo deseado) y normaliza el motivo de parada por proveedor. Cuándo no: nunca.
- **Barre el número de ejemplos antes de fijarlo** (vídeo 2). Por qué: de 0 a 1–3 ejemplos el score subió de
  0,37 a 0,62; con 5 la latencia se triplicó. Cuándo no: sin ejemplos en el prompt.
- **Prompt en inglés, salida en el idioma del usuario; dato en el formato más barato** (vídeo 1). Por qué:
  menos tokens (Markdown/CSV < JSON compacto < XML). Cuándo no: matices léxicos del idioma local.
- **En un prompt largo, una fase de chequeo al final** (vídeo 6). Por qué: corrige instrucciones del centro
  que el modelo ignoraba (*lost in the middle*). Cuándo no: prompts cortos.

## Contexto dinámico

- **Lo que llega de fuera es dato, no programa** (5). Por qué: concatenarlo sin delimitar es una
  vía de inyección; las etiquetas de bloque dentro del dato se neutralizan. Cuándo no: nunca; lo
  que varía es cuánto se sanea.
- **Cada fuente de contexto tiene su bloque en el presupuesto y su span** (5). Por qué: sin
  medir por fuente no se sabe qué recortar ni qué es lento. Cuándo no: con una sola fuente
  estable basta el total.
- **Un adjunto se paga una vez** (5). Por qué: reenviar un documento en cada turno multiplica el
  coste; el historial guarda la referencia y lo importante pasa a la memoria. Cuándo no: si cada
  turno necesita el texto literal (revisión de un contrato cláusula a cláusula).
- **Acota los adjuntos antes de que lleguen al prompt; trunca con aviso** (5). Por qué: los
  topes de bytes protegen el proceso, el de texto protege el prompt, y truncar con aviso sirve
  más al usuario que rechazar. Cuándo no: documentos donde perder el final cambia la respuesta.
- **Los servicios del negocio se consultan por contrato HTTP, nunca por su BBDD** (5). Por qué:
  evita acoplar esquemas, credenciales amplias y lógica duplicada. Cuándo no: el almacén propio
  del servicio IA (vectores, cachés) sí vive a su lado.
- **Las herramientas, solo con motivo** (5). Por qué: cada una añade latencia y tokens; si no se
  ofrece ninguna, no hay llamada. Cuándo no: asistentes de investigación, donde buscar es la tarea.

## Memoria y conversación

- **Historial y memoria son estructuras distintas** (5). Por qué: el historial responde «¿qué se
  dijo?» y la memoria «¿qué sabemos?»; la memoria sobrevive al recorte y es auditable. Cuándo no:
  conversaciones de un solo turno.
- **Con memoria aparte, la ventana deslizante simple basta** (5). Por qué: lo que importa ya no
  depende de los turnos viejos. Cuándo no: cuando los matices literales importan (negociación,
  soporte legal); ahí, resumen o anclas.
- **Pide al extractor un delta y fusiona en código** (5). Por qué: un descuido del modelo no
  borra hechos y cada cambio queda registrado. Cuándo no: si los hechos son pocos y se pueden
  reextraer enteros cada turno sin riesgo.
- **La llamada auxiliar no tumba la principal y su gasto se suma** (5). Por qué: si el extractor
  falla, la estimación sigue; si no se suma su coste, el coste real queda oculto. Cuándo no: si
  la auxiliar es imprescindible para responder.
- **Olvidar es diseño: revisión, caducidad y reset viven en tres sitios** (5). Por qué: sin
  políticas explícitas, los hechos viejos contaminan decisiones nuevas. Cuándo no: sesiones
  efímeras sin estado.
- **El `system` se re-renderiza cada turno; no se guarda en el historial** (vídeo 5). Por qué: congelado,
  no ve la memoria nueva. Cuándo no: system sin partes dinámicas.
- **Las anclas las detecta un prompt, no un diccionario** (vídeo 5). Por qué: "no queremos Azure" no lo
  atrapa una lista de palabras. Cuándo no: volumen alto con latencia crítica; ahí, heurística.

## Contratos, perfiles y seguridad

- **Entrada tipada en lugar de texto libre que reescribe instrucciones** (4). Por qué: mismo
  formulario, mismo system prompt. Cuándo no: asistentes conversacionales abiertos.
- **Salida con schema como contrato, validada en entrada y salida** (4). Por qué: un error de
  forma se detecta antes de que llegue al usuario. Cuándo no: texto libre que solo lee una persona.
- **Un perfil cambia la estructura de la salida, no solo el tono** (5). Por qué: si el schema es
  el mismo, la adaptación es cosmética. Cuándo no: perfiles que solo difieren en idioma o registro.
- **El perfil lo decide el servidor y viaja firmado; el cliente nunca lo elige en el cuerpo** (5).
  Por qué: si no, cualquiera pide el modo más caro. Cuándo no: preferencias puramente visuales.
- **Separa el schema del modelo del schema que ve el cliente** (5). Por qué: el modelo aporta
  juicio y tareas; el código calcula totales y rangos. Cuándo no: salidas sin cifras derivadas.
- **Cada guardrail declara qué hace al fallar; registrar antes de bloquear** (4). Por qué: evita
  falsos positivos en producción. Cuándo no: datos personales, que se tachan siempre.
- **Tacha en un único punto lo que se guarda** (5). Por qué: la vista, el historial y las cachés
  deben salir del mismo objeto ya filtrado; filtrar cada copia deja huecos. Cuándo no: no hay
  excepción.
- **Modela el coste antes de construir y empieza por el modelo más barato** (vídeo 1). Por qué: el mismo
  escenario cuesta ~213 USD/mes con un mini y ~5.000 con Sonnet. Cuándo no: la calidad mínima exige el grande.
- **Modelo fijo por función; nada de elegir modelo por petición** (vídeo 2). Por qué: el mismo prompt no se
  comporta igual entre familias. Los locales sirven para la fontanería, no para validar calidad.
- **Un agregador unifica la llamada pero oculta parámetros que no aplican** (vídeo 1). Por qué: la
  temperatura en Claude reciente no hace nada y no avisa. Cuándo no: un solo proveedor.
- **Guarda con cada consumo la versión de precio aplicada** (vídeo 1). Por qué: los precios bajan y el coste
  pasado recalculado miente. Cuándo no: sin informes de coste histórico.

## Fiabilidad y cachés

- **Reserva de modelo ante fallos transitorios: un reintento con otro modelo** (3). Por qué: un
  bucle opaco multiplica coste y latencia. Cuándo no: errores de validación, que se reparan.
- **Caché exacta de respuestas idénticas** (3). Por qué: ahorra llamadas cuando nada cambió.
  Cuándo no: respuestas con datos que caducan (resultados de herramientas).
- **La clave de caché incluye todo lo que cambia la respuesta** (5). Por qué: memoria, adjuntos,
  versión o modo de revisión fuera de la clave sirven la respuesta de otro contexto. Cuándo no:
  no hay excepción.
- **Caché semántica con la versión en la clave y escrita solo tras validar** (4). Por qué: un
  acierto no sirve basura ni mezcla variantes. Cuándo no: con contexto dinámico o revisión.
- **Streaming del contenido visible, no del JSON crudo** (3). Por qué: el usuario ve progreso sin
  romper el contrato. Cuándo no: clientes máquina, que esperan el objeto completo.
- **Un cliente HTTP asíncrono queda atado a su bucle** (5). Por qué: mezclar bucles (scripts con
  varios `asyncio.run`, un framework de evals con el suyo) rompe con errores poco claros; o un
  bucle compartido, o un cliente por bucle. Cuándo no: código síncrono.
- **Tres cachés distintas: exacta, semántica y de prefijo del proveedor** (vídeo 3). Por qué: la de prefijo
  reutiliza la entrada, no la respuesta; escribir cuesta 1,25–2,5× y leer 5–10 %. TTL largo solo si se reutiliza.
- **Caché semántica: grupo determinista y coseno dentro; el umbral es de producto** (vídeo 4). Por qué: 0,85
  equilibrado, 0,80 agresivo; registra `similarity` y `threshold`. Cuándo no: respuestas que caducan.
- **Forzar un modelo concreto se salta el fallback; un test por modelo** (vídeo 3). Por qué: el alias con dos
  despliegues es lo que da la reserva. Cuándo no: un solo despliegue.

## Evaluación

- **Con LLMs se testean propiedades, no igualdades** (5). Por qué: la igualdad da falsos
  negativos masivos y, relajada, falsos positivos silenciosos. Cuándo no: las partes
  deterministas, que siguen con tests clásicos.
- **Pirámide: muchas comprobaciones deterministas, algunas estadísticas y pocas con juez** (5).
  Por qué: coste, velocidad y no depender de un único punto de fallo. Cuándo no: no hay
  excepción; lo que se comprueba con código no va al juez.
- **Separa los tests del código de las evaluaciones del sistema** (5). Por qué: una suite rápida
  y fiable se corre; una lenta y cara, no. Cuándo no: prototipos sin CI.
- **Las propiedades como funciones puras sirven a la vez para la suite y para producción** (5).
  Por qué: una definición, dos usos, sin coste extra. Cuándo no: propiedades que necesitan el
  caso esperado (solo offline).
- **El juez se calibra con veredictos humanos y es de otra familia que el generador** (5). Por
  qué: el juez también se equivoca y su umbral no es universal. Cuándo no: criterios binarios y
  verificables, que no necesitan juez.
- **El golden dataset lleva sus criterios de éxito y se revisa cada trimestre** (5). Por qué:
  una lista de entradas sin criterios no evalúa nada y el tráfico real cambia. Mientras un caso
  sea borrador, sus umbrales avisan pero no bloquean. Cuándo no: no hay excepción.
- **Presupuestos de latencia y coste como tests, no dashboards** (pre-6). Por qué: un umbral cumple
  o no por escenario y un coste desconocido no cumple. Cuándo no: sin SLA acordado.
- **Atribuye cada pérdida a su causa antes de culpar a la memoria** (pre-6). Por qué: un 502 por
  salida truncada saltaba el extractor y la sesión seguía con el estado viejo. Cuándo no: un turno.
- **Lee las curvas contra la variable que empuja** (pre-6). Por qué: latencia y coste siguieron a
  `tokens_out` (r = 0,55 y 0,87), no a `tokens_in`. Cuándo no: salida corta y fija.
- **Comprueba que tus topes no acotan el contexto; mide en tokens** (pre-6). Por qué: la primera
  corrida no pasó de 37 k tokens por los topes. Cuándo no: si el tope es lo medido.
- **El límite del CAG es selección y coste, no capacidad** (pre-6). Por qué: cupieron 230 k tokens,
  pero el tope por orden dejó fuera el ejemplo pertinente. Cuándo no: corpus pequeño y estable.
- **Mide la caché del prefijo, no la supongas** (pre-6). Por qué: es 6,5 veces más barata a 108 k
  tokens, pero se sirvió en 7 de 18 llamadas. Cuándo no: acierto garantizado.
- **Observabilidad desde el día uno** (3). Por qué: sin trazas ni scores no se itera con datos.
  Cuándo no: no hay excepción.
- **Promete la precisión que permite la madurez del dato** (vídeo 2, 6). Por qué: ~60 % con documentos sin
  tratar, ~80 % con catálogo, limpieza y PII, más un estado "a revisar". Cuándo no: datos ya curados.

## Orquestación y calidad

- **Cuando el fallo es de verificación, separa generar de evaluar** (5). Por qué: el mismo modelo
  en la misma llamada defiende lo que acaba de escribir. Cuándo no: tareas simples o ya
  cubiertas por comprobaciones deterministas.
- **Evaluar y decidir son roles distintos; el que decide puede ser código** (5). Por qué: rompe
  los bucles y la aceptación temprana, y es demostrable. Cuándo no: si la decisión requiere un
  juicio que no cabe en reglas.
- **Feedback estructurado (categoría, severidad y campo), nunca prosa** (5). Por qué: quien
  decide no tiene que interpretar texto. Cuándo no: feedback destinado solo a una persona.
- **Siempre con tope de iteraciones; al agotarse, lo mejor con los avisos a la vista** (5). Por
  qué: coste y latencia acotados. Cuándo no: procesos sin presupuesto de latencia, que aun así
  necesitan un tope de coste.
- **Los patrones caros solo en los caminos críticos, y midiendo si compensan** (5). Por qué:
  triplicar las llamadas en todo arruina coste y experiencia. Cuándo no: si el coste del error
  domina en todos los caminos.
- **Mide la latencia real antes de prometerla** (5). Por qué: el plan suponía < 25 s y la primera
  medición dio ~105 s: el tamaño de la salida manda más que el número de llamadas. Cuándo no:
  no hay excepción.
- **Una responsabilidad por llamada y cuenta las llamadas por turno** (vídeo 5). Por qué: varias funciones en
  un prompt se rompen entre sí; de 1 (monolito) a 3–7 con revisión. Cuándo no: tareas triviales.
- **Encadenar llamadas no es un agente** (vídeo 5). Por qué: agente es un bucle que razona, actúa y se
  evalúa; lo demás es un motor por fases. Cuándo no: no hay excepción.
- **Actor-Critic-Boss: mejora poca y el crítico pequeño inventa fallos** (vídeo 5). Por qué: 5/8 → 6/8 casos
  con 3–7 llamadas; un mini quemó tres rondas por un error inexistente. Cuándo no: error muy caro.

## Arquitectura: CAG, RAG e híbrido

- **Evalúa el CAG con cuatro restricciones, como código** (6). Por qué: fallan por separado;
  cupieron 230 k y fallaron coste y selección. Cuándo no: sin SLA.
- **Antes de culpar a *lost in the middle*, mira si el modelo vio el dato** (6). Por qué: lo quitó
  nuestro truncado. Cuándo no: contexto ya controlado.
- **Defiende RAG con tus números y etiqueta el contrafactual de coste** (6). Por qué: aquí mandaba
  la salida, y «0,05 USD» ignora embeddings e índice. Cuándo no: sistema ya medido.
- **El CAG no muere, cambia de papel** (6). Por qué: lo pequeño y estable (tarifas, reglas) sigue en
  el prompt; lo grande o cambiante, a RAG. Cuándo no: lo «estático» cambia cada semana.
- **Separa el pipeline offline (indexar) del online (consultar)** (6). Por qué: mezclarlos bloquea
  al usuario durante la ingesta. Cuándo no: pocos documentos cargados al arrancar.
- **Audita las fuentes antes de elegir embeddings** (6). Por qué: ningún reranker arregla ruido ni
  duplicados; el histórico estaba en dos sitios. Cuándo no: nunca.
- **Audita: el script mide hechos, una persona valora, y no se promedia** (6). Por qué: una
  dimensión baja veta la fuente. Cuándo no: para priorizar arreglos sí vale una puntuación.
- **Compara la periodicidad declarada con la observada** (6). Por qué: una fuente «mensual» sin
  cambios en siete meses está abandonada; las nuestras son semillas. Cuándo no: históricos cerrados.
- **Un concepto en dos fuentes exige fuente de verdad y resolución de entidades** (6). Por qué: 175
  h frente a 480/505 h; el id no lo detecta. Cuándo no: copias derivadas con origen declarado.
- **Cada registro lleva su autoridad; «el último» solo entre la misma** (6). Por qué: propuesta y
  horas reales son hechos distintos, no versiones. Cuándo no: un solo tipo de documento.
- **El catálogo declara capa y cobertura de cada fuente** (6). Por qué: las evals no contaminan el
  índice y se ven los gaps (estiba sin precedentes). Cuándo no: una capa o corpus generalista.
- **Excluir una fuente es una decisión con motivo escrito** (6). Por qué: sin motivo, alguien la
  vuelve a añadir. Cuándo no: nunca.
- **Limpia una vez en la ingesta, no en cada petición** (6). Por qué: en RAG lo que no se limpia
  queda en el índice. Cuándo no: transformaciones que dependen de la petición.
- **Limpia, valida y enruta (reparar, cuarentena, descartar) en pasos separados; el informe es
  telemetría** (6). Por qué: se testean aislados. Cuándo no: pipelines desechables.
- **Forma y contenido son contratos distintos; estricto desde el día uno** (6). Por qué: «ACME
  Corp.» y «Acme Corp» pasan la forma. Cuándo no: origen que ya valida.
- **Siembra defectos conocidos con su test y revisa el front matter de las demos** (6). Por qué:
  semillas limpias no ejercitan nada y una llevaba las horas esperadas. Cuándo no: datos reales.
- **Contrato de ingesta: `Document` plano, catálogo tras el parser, ids deterministas** (6). Por
  qué: la cita sale de los metadatos y reindexar es *upsert*. Cuándo no: una fuente y un formato.
- **Parsers nativos y un solo extractor para online y offline** (6). Por qué: la librería universal
  cuesta latencia e imagen, y dos extractores divergen. Cuándo no: docenas de formatos.
- **Indexa el texto semántico e inyecta aparte; la clave de cruce no es el valor mostrado** (6). Por
  qué: importes ensucian vectores y pasar a minúsculas borra señal. Cuándo no: cita literal.
- **Escribe qué estructura se pierde en cada fuente** (6). Por qué: perder por descuido no se
  distingue de perder por diseño. Cuándo no: nunca.
- **Un valor por defecto puede ser un nulo disfrazado** (6). Por qué: un rol sin tarifa acababa en
  `None` y coste 0 sin aviso. Cuándo no: defaults documentados.
- **Define los invariantes de negocio una vez, para entrada y salida** (6). Por qué: definidos dos
  veces divergen. Cuándo no: reglas de un solo lado.
- **Con registros anidados, valida por registro antes de aplanar** (6). Por qué: Pandera exigiría
  dos esquemas; Pydantic estricto da el mismo informe. Cuándo no: corpus tabular.
- **Protege antes del embedding y minimiza antes de seudonimizar** (6). Por qué: el índice lo
  recupera cualquier consulta. Cuándo no: la identidad es el dato.
- **En vivo se tacha sin vuelta; el corpus pide consistencia y reversibilidad** (6). Por qué: el
  corpus se recupera y está sujeto al olvido. Cuándo no: corpus públicos o contrato irreversible.
- **La tabla de correspondencias vive fuera del índice; prueba el olvido antes de indexar** (6). Por
  qué: es dato personal y sin ella no se borra a nadie. Cuándo no: anonimización irreversible.
- **Tachar el token no basta: generaliza el contexto** (6). Por qué: sector, año y tamaño
  identifican sin nombre. Cuándo no: corpus grandes y homogéneos.
- **Cita con ids opacos** (6). Por qué: `PRJ-1044` revela numeración y volumen de proyectos. Cuándo
  no: ids ya públicos.
- **Canario al arrancar, alerta si el respaldo manda y CI de seguridad obligatorio** (6). Por qué:
  Presidio falló en español, solo actuaban regex y el job rojo se ignoró. Cuándo no: nunca.
- **Mide falsos positivos y pérdida de señal con tu vocabulario** (6). Por qué: spaCy tachó 18 de 94
  tecnologías. Cuándo no: falsos positivos baratos.
- **Comprueba la dependencia antes de arrancar: no todo fallo es una excepción** (6). Por qué: spaCy
  salía con `SystemExit`, que `except Exception` no captura. Cuándo no: dependencia imprescindible.

- **Guarda el HMAC del dato personal, no el dato** (6, en vivo). Mismo original, mismo seudónimo; el
  olvido recalcula el HMAC y borra. Cuándo no: si hay que revertir de verdad (entonces cifrado).
- **Publica en el corpus solo lo que puedas olvidar** (6). Por qué: una demo sin tabla, una sal pública o un olvido que
  no ve la instantánea dejan documentos imposibles de localizar. Cuándo no: corpus sin PII.
- **Seudonimiza también claves y etiquetas, contra un vocabulario cerrado** (6). Por qué: un nombre de fase lleva un email y
  «mvp» aislado parece un nombre; una etiqueta con PII se descarta, no se inventa. Cuándo no: campos generados por código.
- **La ingesta responde 202 con `job_id` y estado consultable** (6, en vivo). Por qué: el backend la
  dispara y no espera; la consulta online nunca carga con ella. Cuándo no: cargas de segundos.
- **El catálogo se comprueba en la API y en el orquestador** (6, en vivo). Por qué: una fuente
  `exclude` no entra aunque alguien llame al orquestador directamente. Cuándo no: nunca.
- **Almacenes detrás de un `Protocol`, con versión en memoria para tests** (6, en vivo). Por qué: la
  PII y los jobs se prueban sin BBDD. Cuándo no: lógica que depende del motor (transacciones).
- **Un `preflight` antes de empezar: dependencias, modelo que detecta un nombre, catálogo, BBDD** (6, en
  vivo). Por qué: el fallo de Presidio se habría visto en el minuto uno. Cuándo no: nunca.
- **Lee la referencia como código, no como verdad** (6, en vivo). Por qué: documentaba una regla entre
  columnas sin implementarla y llamaba "reversible" a un hash. Cuándo no: nunca.

- **Corpus mixto: datos reales donde existen y sintéticos calibrados donde no** (6). Por qué: no hay
  presupuestos ni reuniones públicas en español; licitaciones, sí. Cuándo no: datos propios.
- **Al generar datos sintéticos, genera también el golden de recuperación** (6). Cada transcripción
  sabe de qué proyectos salió: recall@k gratis. Cuándo no: corpus reales sin etiquetas.

- **Los tests de BBDD van contra una BBDD `_test` y se niegan a vaciar otra** (6). Por qué: la suite
  hacía TRUNCATE en desarrollo y borró la tabla de correspondencias real. Cuándo no: nunca.
- **Un desacuerdo entre generador y política es un `xfail` con motivo, no un ajuste silencioso** (6).
  Por qué: los 25 xfail destaparon reglas demasiado amplias. Cuándo no: fallos reales, que se arreglan.
- **Mismo cliente y tipo con meses de diferencia es un encargo recurrente, no un duplicado** (6).
  Por qué: sin ventana temporal, 80 de 225 presupuestos iban a cuarentena. Cuándo no: datos sin fecha.
- **Si un servidor bloquea la descarga automática, no se esquiva: se documenta el paso manual** (6).
  Por qué: el WAF es una decisión del dueño del dato. Cuándo no: nunca.
- **Fija el contrato antes de repartir el trabajo entre agentes en paralelo** (6). Por qué: siete
  subagentes encajaron porque el director escribió esquemas e interfaces. Cuándo no: un solo agente.

- **Vectoriza la descripción y enlaza el original por metadato; cifras y fechas a filtros** (vídeo 6–7). Por
  qué: el vector no entiende números y una similitud alta no garantiza un fragmento útil. Cuándo no: texto corto.
- **Chunking por defecto recursivo de 400–512 tokens con 10–20 % de solapamiento, y medido** (vídeo 7). Mide
  p50/p95, huérfanos y obesos; las estrategias con LLM cuestan mucho para +0,04 de coseno.
- **Un modelo de embeddings y una dimensión por índice** (vídeo 7). Por qué: pgvector rechaza otra dimensión, pero
  dos modelos con la misma no dan error y sus cosenos no significan nada. Matryoshka reduce bytes: vuelve a medir el umbral.

## Forma de trabajo con agentes

- **El agente más capaz dirige y delega la implementación con briefs cerrados** (6). Por qué: el
  juicio caro va donde cambia la decisión. Cuándo no: cambios de pocas líneas.
- **Antes de construir lo que propone el material, inventaría lo que ya tienes** (6). Por qué: la
  capa de PII ya existía y Presidio llevaba tiempo roto. Cuándo no: proyectos nuevos.
- **Planifica por fases y no implementes hasta cerrar el plan** (6). Por qué: cada bloque nuevo
  reordena candidatos y obliga a deshacer. Cuándo no: paso independiente que desbloquea.
