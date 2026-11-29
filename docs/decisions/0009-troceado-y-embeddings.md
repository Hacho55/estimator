# 0009 · Troceado, modelo de embeddings y contrato del índice

**Estado:** aceptada (sesión 7). Números en [`experiments-session-7.md`](../experiments-session-7.md).

## Contexto

El histórico pasa a RAG (ADR 0006) y hay que fijar qué se embebe, con qué modelo y qué identifica un índice, antes de persistirlo
(sesión 8). El curso propone un componente por chunk con cabecera, cifras en el texto y `text-embedding-3-small`.

## Decisión

- **La unidad depende de la tarea.** Proyecto entero para «proyectos parecidos» (cabe: 258 tokens de mediana); fase con cabecera para
  «componentes»; ventana de turnos en reuniones; recursiva en documentos largos. La tabla está en `registry.STRATEGY_BY_KIND` y la elige el
  tipo que declara el catálogo, no quien llama ni un agente. Las horas por tarea se agregan con SQL, no se buscan por vector.
- **Un solo render y una cabecera** para todas las estrategias. Cabecera del padre sin personas ni cliente; **año y horas, en metadatos**.
- **Identidad del índice** = modelo + dimensión + estrategia con versión y parámetros (y modelo y prompt, si los usa). La huella de cada chunk la lleva:
  dos configuraciones no se mezclan y un índice obsoleto se ve.
- **Modelo: `text-embedding-3-small` a 1536.** Se revisa 3-large recortado a 1536 (ver abajo).
- **Se compara a presupuesto de contexto fijo** y contra BM25; una diferencia menor que unas preguntas es ruido.
- **Las estrategias con modelo** se piden por su nombre y llevan tope de unidades **y de dinero**; un fallo se cuenta como degradado.
- **Nada que no pueda salir sale.** Un documento con datos personales sin seudonimizar, o de terceros, no es exportable: lo rechazan el troceador y el
  embedder. El trabajo offline no pasa por Langfuse, cuyo SDK parchea toda la librería de OpenAI (petición de bajo nivel).
- **Los vectores son dato derivado:** la caché local guarda de qué originales salen y el olvido los borra primero.

## Alternativas descartadas

- **Un componente por chunk como única unidad:** 1.023 fases son 50 textos distintos en este corpus.
- **Proposicional o contextual por defecto:** 388 de 406 chunks huérfanos la primera; una llamada por chunk las dos, sin un golden que muestre ganancia.
- **MiniLM local para segmentar:** modelo inglés y PyTorch para ahorrar 0,003 USD.
- **Umbral de similitud para abstenerse:** AUC 0,70; el mejor corte deja pasar el 42 % de los ajenos.
- **LangChain para trocear:** la recursiva son unas decenas de líneas y aquí da posiciones exactas, que el olvido necesita.

## Consecuencias

- El golden propio está saturado y no decide nada; hace falta el de analogía (D-7.7) para cerrar cabecera y consulta.
- Sin medir: segmentación por temas con embeddings sobre reuniones largas (las clases no salen del equipo).

## Revisar cuando

- **3-large a 1536** dio +3,2 puntos de precisión@5 en licitaciones (IC 95 %: +1,6 a +4,7) por 0,013 USD más por índice, y cabe en el límite de 2.000 dimensiones
  de los índices de pgvector. Cumple la regla de cambio de D-7.9, pero el modelo lo comparten la caché semántica y su umbral: se decide aparte.
- Llegue el golden de analogía, o documentos largos propios.
- Se conecte la recuperación con `/sessions` (hoy el actor sigue con CAG).
