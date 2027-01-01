# Insights del curso

Lo que se va aprendiendo en la formación, convertido en buenas prácticas reutilizables en otros proyectos con LLMs. Cada una
sigue la plantilla **principio · por qué · cuándo no**: el «cuándo no» es lo que la hace útil fuera de aquí. Entre paréntesis,
la sesión de la que sale («vídeo N»: la clase grabada; «medido»: comprobado con números en este proyecto).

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
- **Un agregador unifica la llamada pero puede ocultar parámetros que no aplican** (vídeo 1). Por qué: un
  parámetro sin efecto no avisa (el profesor lo dijo de la temperatura en Claude, sin comprobarlo). Cuándo no: un solo proveedor.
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

- **Una transcripción no es una consulta: extrae antes una ficha** (9). Por qué: el vector de un texto largo es la media de sus
  temas y de la charla; la ficha da un texto corto para buscar y campos para filtrar. Cuándo no: preguntas ya cortas y claras.
- **Escribe la consulta con la forma y el vocabulario de lo que hay en el índice** (9). Por qué: el embedding compara textos, y dos
  con la misma estructura se acercan. Cuándo no: usuarios que ya escriben con los términos del corpus.
- **Top-K sin umbral siempre devuelve K** (9). Por qué: aunque nada se parezca, entrega ruido como si fuera evidencia. El umbral se
  calibra con el corpus propio, no se copia. Cuándo no: búsqueda para explorar, donde decide una persona.
- **Sin evidencia, no llames al generador** (9). Por qué: con el contexto vacío el modelo inventa; «no tengo precedentes» es una
  respuesta válida. Cuándo no: tareas creativas, donde el contexto solo inspira.
- **Una cita es un id que el código comprueba** (9). Por qué: el modelo puede inventar fuentes con aspecto correcto. Que el id exista
  no prueba que la fuente diga eso. Cuándo no: si no se enseñan fuentes a nadie.

## Fuentes y catálogo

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
- **El catálogo se comprueba en la API y en el orquestador** (6, en vivo). Por qué: una fuente
  `exclude` no entra aunque alguien llame al orquestador directamente. Cuándo no: nunca.
- **Corpus mixto: datos reales donde existen y sintéticos calibrados donde no** (6). Por qué: no hay
  presupuestos ni reuniones públicas en español; licitaciones, sí. Cuándo no: datos propios.

## Limpieza e ingesta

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
- **La ingesta responde 202 con `job_id` y estado consultable** (6, en vivo). Por qué: el backend la
  dispara y no espera; la consulta online nunca carga con ella. Cuándo no: cargas de segundos.
- **Almacenes detrás de un `Protocol`, con versión en memoria para tests** (6, en vivo). Por qué: la
  PII y los jobs se prueban sin BBDD. Cuándo no: lógica que depende del motor (transacciones).
- **Un `preflight` antes de empezar: dependencias, modelo que detecta un nombre, catálogo, BBDD** (6, en
  vivo). Por qué: el fallo de Presidio se habría visto en el minuto uno. Cuándo no: nunca.
- **Mismo cliente y tipo con meses de diferencia es un encargo recurrente, no un duplicado** (6).
  Por qué: sin ventana temporal, 80 de 225 presupuestos iban a cuarentena. Cuándo no: datos sin fecha.

## Privacidad y olvido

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
- **Guarda el HMAC del dato personal, no el dato** (6, en vivo). Mismo original, mismo seudónimo; el
  olvido recalcula el HMAC y borra. Cuándo no: si hay que revertir de verdad (entonces cifrado).
- **Publica en el corpus solo lo que puedas olvidar** (6). Por qué: una demo sin tabla, una sal pública o un olvido que
  no ve la instantánea dejan documentos imposibles de localizar. Cuándo no: corpus sin PII.
- **Seudonimiza también claves y etiquetas, contra un vocabulario cerrado** (6). Por qué: un nombre de fase lleva un email y
  «mvp» aislado parece un nombre; una etiqueta con PII se descarta, no se inventa. Cuándo no: campos generados por código.
- **Quitar el campo no quita el dato: busca el valor en la prosa** (7). Por qué: el cliente estaba minimizado y seguía en
  propuestas y reuniones. Cuándo no: nunca; el propio campo da el directorio para buscarlo.
- **Mide también lo que el detector tacha de más, y mira dónde cae** (7). Por qué: eran pocos casos, pero ponían un nombre
  falso en la cabecera, que es lo que más pesa al buscar. Cuándo no: nunca.
- **«Cero fugas» solo vale para lo que se buscó** (7). Por qué: se comprobaron personas y códigos, no organizaciones ni
  mayúsculas. Cuándo no: nunca; escribe qué tipos cubre la comprobación.
- **Un mismo objeto, un solo id opaco entre fuentes** (7). Por qué: con el nombre de la fuente en la sal, la propuesta y su
  presupuesto dejaron de enlazar. Cuándo no: cuando el enlace en sí es sensible.
- **Olvida los vectores por original y antes que los documentos** (7). Por qué: un texto anterior del mismo original pudo llevar
  el dato, y si se cae a mitad el reintento aún sabe a quién afecta. Cuándo no: índices sin caché.
- **Los vectores y su caché son dato derivado: entran en el olvido** (7). Por qué: borrar el texto y dejar el vector
  no es borrar. Cuándo no: corpus sin datos personales.

## Troceado y embeddings

- **Vectoriza la descripción y enlaza el original por metadato; cifras y fechas a filtros** (vídeo 6–7). Por
  qué: el vector no entiende números y una similitud alta no garantiza un fragmento útil. Cuándo no: texto corto.
- **Chunking por defecto recursivo de 400–512 tokens con 10–20 % de solapamiento, y medido** (vídeo 7). Mide
  p50/p95, huérfanos y obesos; las estrategias con LLM cuestan mucho para +0,04 de coseno.
- **Un modelo de embeddings y una dimensión por índice** (vídeo 7). Por qué: pgvector rechaza otra dimensión, pero
  dos modelos con la misma no dan error y sus cosenos no significan nada. Matryoshka reduce bytes: vuelve a medir el umbral.
- **Cuenta textos distintos antes de elegir la granularidad del chunk** (7). Por qué: 1.023 fases eran 50 textos;
  solo discriminaba la cabecera. Cuándo no: entidades con descripción propia.
- **Un turno de conversación no es un chunk** (7). Por qué: p50 de 33 tokens y 505 de 1.226 repetidos; puntúan alto
  sin decir nada. Cuándo no: turnos largos y autónomos.
- **En el sanity check manda el margen, no el valor** (7). Por qué: dos frases vagas dieron 0,54 y un par bueno 0,60;
  el umbral se calibra con pares propios. Cuándo no: nunca.
- **Cuenta tokens con el tokenizador del modelo que vectoriza** (7). Por qué: 3-small usa `cl100k_base` y el resto del
  servicio `o200k_base`. Cuándo no: estimaciones gruesas.
- **El negativo que enseña es el difícil y del dominio** (7, medido). Por qué: contra lo ajeno separan todos; entre «integrar el
  ERP» y «migrar el ERP», un modelo falló y el elegido bajó de 0,44 a 0,08. Cuándo no: solo se comprueba que el pipeline corre.
- **Importa el modelo, no la métrica** (7). Por qué: con vectores normalizados las tres ordenan igual; lo que cambia
  el resultado es idioma y dominio del entrenamiento. Cuándo no: modelos sin normalizar.
- **Al comparar troceados, misma cabecera y coste completo** (7). Por qué: la referencia mezclaba estrategia y
  cabecera, y no sumaba los embeddings. Cuándo no: nunca.
- **Pon el tope en dinero, no solo en llamadas** (7, medido). Por qué: el modelo por omisión costó 37 veces más por la misma
  tabla; el precio lo decide una variable de otro fichero. Cuándo no: nunca.
- **Los umbrales de similitud no se trasladan entre modelos** (7, medido). Por qué: 0,65 fue «ajena» en gemini y «casi
  igual» en 3-small. Cuándo no: nunca; cambiar de modelo obliga a recalibrar.
- **Puntúa los cinco ejes antes de mirar rankings** (7). Por qué: una restricción dura (datos que no salen, idioma)
  deja la lista en uno o dos. Cuándo no: prototipo con el modelo ya integrado.
- **Mide un modelo de pesos abiertos por API antes de montar GPU** (7). Por qué: sabes qué pierdes si un contrato
  prohíbe la API. Cuándo no: los datos de prueba no pueden salir.
- **Un año en el texto no filtra** (7, medido). Por qué: «2024» y «2023» dieron 0,951; el mismo año y otro proyecto,
  0,590. Cuándo no: nunca; cifras y fechas van a filtros.
- **Recortar dimensiones exige renormalizar** (7, medido). Por qué: sin ello el producto escalar dio 0,128 en vez de
  0,581; el coseno no cambia. Cuándo no: si el proveedor recorta con `dimensions`.
- **Con índices pequeños, cambiar de modelo es barato** (7). Por qué: reindexar 95 k tokens cuesta 0,002 USD; el
  miedo al bloqueo es de millones de vectores. Cuándo no: umbrales y golden sin guardar.
- **Si el documento cabe en el chunk, todas las estrategias son la misma** (7, medido). Por qué: con 321 tokens de máximo,
  fija y recursiva de 512 no cortan nada. Cuándo no: documentos largos; ahí se comparan.
- **La cabecera del padre ayuda si el chunk no se identifica solo** (7, medido). Por qué: fases sueltas, de 0,04 a 0,67; con un
  bloque de resumen en el índice, quitarla recuperó más. Cuándo no: chunks autónomos; mídelo, gasta contexto en cada uno.
- **Un huérfano se mide sin la cabecera** (7, medido). Por qué: con ella, 581 de 1.087 chunks parecían sanos. Cuándo no: nunca.
- **Elige la unidad por la tarea: proyecto parecido o componente** (7). Por qué: son dos preguntas con dos índices; si
  piden cifras, agrega con SQL. Cuándo no: una sola clase de consulta.
- **Estrategia de troceado por tipo de documento, como tabla** (7). Por qué: el catálogo ya sabe el tipo; un agente que
  decida solo añade coste. Cuándo no: fuentes sin tipo conocido.
- **Compara troceados a presupuesto de contexto fijo** (7, medido). Por qué: a igual k ganaba el chunk de 2.048 (0,90 frente a
  0,74); con los mismos tokens gana el de 64 (0,86 frente a 0,81 del de 512 con 1.280 tokens). Cuándo no: nunca.
- **Segmenta por temas con ventanas y percentil, no con parejas y umbral fijo** (7). Por qué: «sí, claro» baja la
  similitud sin cambiar de tema. Cuándo no: turnos largos y densos.
- **El servidor decide cómo se trata cada documento** (7). Por qué: el catálogo ya sabe el tipo; un campo del cliente
  elegiría el tratamiento de un dato confidencial. Cuándo no: servicio interno de un solo emisor.

## Evaluar la recuperación

- **Al generar datos sintéticos, genera también el golden de recuperación** (6). Cada transcripción
  sabe de qué proyectos salió: recall@k gratis. Cuándo no: corpus reales sin etiquetas.
- **Cuidado con enriquecer: el metadato puede contener la respuesta del golden** (7). Por qué: enlazar reunión y
  presupuesto regalaría el acierto. Cuándo no: metadatos que la consulta real también tendría.
- **Calcula el techo del golden antes de medir** (7). Por qué: 17 de 150 consultas no tenían ningún relevante en el
  índice y parecían fallos del buscador. Cuándo no: nunca.
- **Un golden que busca el propio documento mide léxico, no analogía** (7). Por qué: en producción ese presupuesto aún
  no existe. Excluye fuente propia y fechas futuras. Cuándo no: buscadores de documentos conocidos.
- **Invierte en este orden: híbrida, troceo, reranker, modelo mayor, LLM en la consulta** (7, x-rag-lab). Por qué:
  0,67 → 0,91 sin cambiar de modelo. Cuándo no: si BM25 y vectorial fallan las mismas preguntas.
- **La híbrida no siempre gana: mide las tres** (7, x-rag-lab). Por qué: fundir es promediar (0,77 frente a 0,79 de
  BM25). Cuándo no: corpus sin identificadores ni vocabulario raro.
- **Da el intervalo, no solo la media** (7, medido). Por qué: −0,8 puntos de 256 dimensiones era ruido y +3,2 de otro modelo, no; el
  bootstrap por pregunta lo separa. Cuándo no: nunca con menos de mil preguntas.
- **Escribe lo que contradice tu hipótesis** (7, medido). Por qué: la cabecera y 3-small eran decisiones tomadas; los números no las
  respaldaron del todo. Cuándo no: nunca.
- **Corre BM25 antes de embeber: si acierta todo, el golden no mide** (7, medido). Por qué: hit@5 = 1,00 sin vectores;
  ninguna técnica podía mejorar. Cuándo no: nunca.
- **Evalúa en más de un corpus** (7). Por qué: el propio decide, el del curso reproduce su tabla y uno largo es donde el
  troceado se nota. Cuándo no: el propio ya tiene documentos largos y variados.
- **Notas con marca de tiempo son un golden de recuperación gratis** (7, medido). Por qué: 467 consultas con su minuto;
  BM25 va de 0,74 a 0,90 según el tamaño. Cuándo no: para calidad absoluta; las notas salen del mismo texto.
- **Una clasificación pública (CPV) vale como relevancia graduada** (7, medido). Por qué: 17 % frente a 3 % al azar deja
  margen para medir. Cuándo no: como verdad; es ruidosa.

## Almacén vectorial y búsqueda

- **Una BBDD vectorial se justifica por persistencia, concurrencia, filtros y transacciones, no solo por velocidad** (8). Por qué:
  un array en memoria hace KNN exacto en milisegundos, pero se pierde al reiniciar y diverge entre réplicas. Cuándo no: prototipo de un proceso con datos estáticos.
- **Decide por escala: ≤ 10 K vectores, array; 10 K–50 M, BBDD vectorial; > 50 M, distribuida** (8). Por qué: por debajo es
  over-engineering y por encima pgvector se queda corto. Cuándo no: si ya tienes Postgres y necesitas persistir, pgvector vale antes.
- **KNN exacto da recall 1,0 a coste lineal; ANN cambia ~2 % de recall por latencias 100–1000× menores** (8). Por qué: en un RAG
  de 5 chunks esa pérdida no se nota y la latencia sí. Cuándo no: deduplicación o búsquedas donde perder el vecino exacto cuesta.
- **Si consultas y datos comparten vocabulario, full-text o trigram antes que vectores** (8). Por qué: ids, SKUs o nombres exactos
  los resuelve `tsvector` mejor y más simple. Cuándo no: cuando cambian las palabras pero no el significado.
- **El recall de un índice ANN se mide contra la búsqueda exacta** (8). Por qué: reindexar o tocar `ef_search` cambia los
  resultados; sin verdad de fondo no sabes qué pierdes. Cuándo no: sin índice ANN, la búsqueda ya es exacta.
- **Operador de la consulta y clase de operadores del índice, iguales y comprobados con `EXPLAIN`** (8). Por qué: `<=>` con
  `vector_l2_ops` cae a seq scan sin avisar, ~600× más lento y midiendo otra distancia. Cuándo no: nunca.
- **Elige la BBDD vectorial por modelo operativo, escala, funciones que usarás y coste total, en ese orden** (8). Por qué: hasta
  10 M vectores todas dan p50 de 5–50 ms; el QPS de un benchmark no decide. Cuándo no: escala extrema, donde manda la escala.
- **Si ya operas Postgres y cruzas vectores con datos relacionales, pgvector** (8). Por qué: joins, filtros e híbrida
  (`tsvector`) en una consulta ACID, sin otro sistema que operar. Cuándo no: > 50 M, híbrida central, multimodal o multirregión.
- **El coste de una BBDD vectorial es factura, operación y migración** (8). Por qué: un SaaS presupuestado con la calculadora
  sale 2,5–4× más caro con filtros reales, y self-hosted suma DevOps. Cuándo no: prototipo sin tráfico.
- **Accede a los vectores por una capa propia para poder migrar** (8). Por qué: lo habitual es empezar en pgvector y migrar al
  cruzar un umbral; reindexar millones en producción no es de un fin de semana. Cuándo no: prototipo desechable.
- **Hasta unos pocos miles de vectores, sin índice** (8). Por qué: el sequential scan da recall del 100 %, es determinista y es
  la línea base para medir cualquier índice ANN. Cuándo no: decenas de miles de vectores o más.
- **Si el corpus crece, HNSW y no IVFFlat** (8). Por qué: IVFFlat necesita training y sus celdas dejan de representar los datos
  nuevos, así que el recall cae en silencio hasta reconstruir. Cuándo no: datos casi estáticos con memoria muy justa.
- **HNSW: `m = 16` y `ef_construction = 128` al crear; `ef_search` se barre entre 10 y 200** (8). Por qué: los dos primeros
  exigen reconstruir el índice; `ef_search` es el dial velocidad-recall de cada consulta. Cuándo no: sin medir, no toques `m`.
- **Si el plan dice `Seq Scan`, revisa operador, filtros y vacuum** (8). Por qué: son las tres causas habituales de que Postgres
  ignore el índice sin avisar. Cuándo no: nunca.
- **DiskANN cuando el índice HNSW no cabe en `shared_buffers`** (8). Por qué: con I/O de disco en cada consulta la latencia cae;
  DiskANN navega un grafo cuantizado en RAM y lee el vector del SSD. Cuándo no: por debajo de varios millones de vectores.
- **Dos tablas uno a muchos con `ON DELETE CASCADE`, no una tabla de chunks con todo** (8). Por qué: si no, la metadata del
  documento se repite en cada chunk y borrar exige lógica propia. Cuándo no: documentos que son un solo chunk.
- **Metadata estable en columnas tipadas; la que enriquece el pipeline, en JSONB** (8). Por qué: B-tree rápido para lo que se
  consulta siempre, y ninguna migración por cada campo nuevo. Cuándo no: un campo que se filtra en cada consulta va a su columna.
- **Con embeddings normalizados, `<=>` y `<#>` ordenan igual: usa `<=>`** (8). Por qué: es la convención y sigue valiendo si el
  modelo deja de normalizar. Cuándo no: si mides que el ahorro de `<#>` importa y el modelo garantiza norma 1.
- **Un GIN sobre JSONB acelera `@>`, no `->>` con `=`** (8, doc Postgres). Por qué: el filtro con `->>` hace seq scan aunque exista
  el GIN; escríbelo con `@>` o crea un índice de expresión. Cuándo no: tablas pequeñas, donde el seq scan no se nota.
- **Cambiar de modelo de embeddings es una columna nueva, no tocar `vector(n)`** (8). Por qué: obliga a reembeber todo el corpus
  y debe ser una decisión explícita. Cuándo no: prototipo sin datos que conservar.
- **Filtros muy selectivos con HNSW: `hnsw.iterative_scan`; tras cargas grandes, `ANALYZE`** (8). Por qué: HNSW busca en el conjunto
  completo y el planificador decide con estadísticas. Cuándo no: búsquedas sin filtros y tablas estables.
- **Dimensiona para que el índice HNSW quepa en memoria: RAM ≥ 1,5 × (vectores + índice)** (8). Por qué: es el ~80 % del
  rendimiento; un salto en SSD cuesta ~20× uno en RAM y ningún parámetro lo compensa. Cuándo no: índices de pocos GB.
- **Fuera de desarrollo, los defaults de Postgres no valen** (8). Por qué: `shared_buffers` de 128 MB y `maintenance_work_mem` de
  64 MB hunden consultas y construcción (esta, 10–50× más lenta en disco). Cuándo no: demo local con pocos miles de vectores.
- **En producción, `CREATE INDEX CONCURRENTLY` y `REINDEX INDEX CONCURRENTLY`** (8). Por qué: sin `CONCURRENTLY` se bloquean las
  escrituras toda la construcción. Cuándo no: desarrollo, donde nadie escribe mientras tanto.
- **`halfvec` desde el día uno si vas a producción, con el mismo cast en índice y consulta** (8, doc pgvector). Por qué: mitad de
  espacio y de construcción con recall > 99 %, y migrar después obliga a recopiar todo. Cuándo no: prototipo con setup mínimo.
- **Vigila `idx_scan` y `pg_stat_statements`, con `VACUUM ANALYZE` semanal y `REINDEX CONCURRENTLY` mensual** (8). Por qué: un
  índice sin usos delata el bug del operador, y el bloat y las estadísticas viejas lo degradan. Cuándo no: tablas sin escrituras.
- **Migra fuera de pgvector solo si se cumple una de las tres señales medibles** (8). Por qué: índice > ~70 % de la RAM, p99 sobre
  el SLO tras descartar tuning y bloat, o una funcionalidad central que falta. Cuándo no: nunca por moda.
- **Para medir un índice, engorda el corpus con embeddings reales, no aleatorios** (8, directo). Por qué: con pocos vectores el seq
  scan tarda menos de 1 ms, y los aleatorios no comparten la geometría del corpus. Cuándo no: el corpus real ya es grande.
- **La verdad de fondo es el mismo SQL con `SET LOCAL enable_indexscan = off`** (8, directo). Por qué: exacta por definición y con
  la misma consulta, así el recall solo mide el índice. Cuándo no: nunca.
- **Elige `ef_search` con una regla escrita: el menor cuyo recall llega a `min(0.99, mejor - 0.005)`** (8, directo). Por qué: el
  recall se satura y la latencia sigue subiendo; la regla evita elegir a ojo. Cuándo no: si hay SLO de latencia, que manda antes.
- **El corpus limpio es la única puerta al índice** (8). Por qué: una ingesta que acepte cualquier JSON se salta la
  seudonimización; se compara con el registro canónico y se trocea esa copia. Cuándo no: datos públicos sin PII.
- **El 409 del duplicado lo pone un `UNIQUE`, no la comprobación previa** (8). Por qué: con dos ingestas a la vez la
  comprobación deja pasar las dos; `ON CONFLICT DO NOTHING` devuelve el id ganador. Cuándo no: un solo escritor.
- **Mide el ranking antes de culparlo** (8, medido). Por qué: con embeddings locales la búsqueda entera tarda 15–17 ms sin índice,
  frente a 400–600 ms con el modelo remoto. Cuándo no: corpus de cientos de miles de chunks.
- **Un umbral de distancia no separa lo que falta** (8, diez consultas). Por qué: la ajena del enunciado quedó a 0,49 y su
  «directa», a 0,59. La misma consulta en inglés queda ≈0,1 más lejos. Cuándo no: calibrado con un golden, que aquí no hay.

## Organización del código

- **CAG, RAG y agéntico se componen solo en el conductor** (7). Por qué: la capa nueva es un paso más y no un import
  cruzado. Cuándo no: servicios de pocos archivos.
- **Un contrato de capas sin test se incumple** (7). Por qué: la referencia viola el suyo en la propia base y tiene un
  ciclo. Cuándo no: nunca; basta `ast` y una tabla cerrada, sin lista de excepciones que crezca.
