# Experimentos de la sesión 7

Ejecutados el 2026-11-29 con `scripts/session7_experiments.py` y `scripts/compare_chunkers.py`. Acierto = algo pertinente cabe en ese presupuesto
de **tokens de contexto**; a igual número de chunks ganaría siempre el más grande. Las cifras valen para cada corpus y no se generalizan.
Repetidos el 2026-11-30 tras la revisión: `topic_tiling` (v2) respeta el mínimo al partir; el resto no cambia salvo el ruido del proveedor de embeddings
(0,1 puntos de precisión, 0,25 de acierto).

| Corpus | Qué es | Preguntas | Límite |
|---|---|---|---|
| A | 127 proyectos del histórico, sintéticos | 127 (el propio) y 62 (otros relacionados) | Plantillas; «otros» se eligió casi al azar |
| B | Muestra del curso: 17 presupuestos, 60 componentes | Sin relevancia marcada | Solo estadísticos y coste |
| C | 7 clases transcritas, 163.000 tokens | 467, con minuto | Solo local y BM25: no salen del equipo (D-7.14) |
| D | 2.958 licitaciones TIC reales | 400, por CPV compartido | Etiqueta ruidosa |

## E1 y E6 · ¿Aporta la vectorial? ¿Qué modelo? (D)

| Buscador | MRR | hit@640 | hit@2560 | Precisión@5 |
|---|---|---|---|---|
| bm25 | 0,357 | 0,670 | 0,848 | 0,184 |
| small-1536 | 0,391 | 0,720 | 0,873 | 0,212 |
| small-256 | 0,384 | 0,713 | 0,860 | 0,205 |
| large-3072 | 0,424 | 0,708 | 0,887 | 0,240 |
| large-1536 | 0,420 | 0,708 | 0,890 | 0,244 |
| bge-m3 | 0,370 | 0,718 | 0,873 | 0,189 |

- **La vectorial supera a BM25**: +2,8 puntos de precisión@5 (IC 95 %: +0,9 a +4,7). Gana en 106 preguntas, pierde en 64 y empata en 230.
- **Hay sitio para la híbrida** (sesión 10): eligiendo lo mejor de cada una por pregunta se llegaría a 0,255.
- **3-large mejora a 3-small**: +2,8 puntos a 3.072 dimensiones (IC +1,2 a +4,3) y **+3,2 recortado a 1.536** (IC +1,6 a +4,7). Cuesta 6,5 veces más: 0,015
  frente a 0,002 USD por índice. 256 dimensiones no empeoran de forma significativa (−0,8; IC −2,0 a +0,4). bge-m3 pierde (−2,4; IC −4,2 a −0,7).
- En las parejas difíciles del dominio (`embedding-sanity-check.md`) 3-large no ganaba: las dos pruebas no dicen lo mismo y la de recuperación pesa más.

## E2 y E7 · ¿Qué estrategia y tamaño? ¿Ayuda segmentar por temas? (C, BM25)

| Estrategia | Chunks | MRR | 640 | 1.280 | 2.560 | 5.120 |
|---|---|---|---|---|---|---|
| fixed-v1-128.96 | 1916 | 0,705 | 0,809 | 0,844 | 0,878 | 0,912 |
| fixed-v1-256.192 | 932 | 0,742 | 0,752 | 0,824 | 0,869 | 0,912 |
| fixed-v1-512.432 | 410 | 0,775 | 0,700 | 0,792 | 0,867 | 0,904 |
| recursive-v1-64.16 | 4024 | 0,635 | 0,805 | 0,861 | 0,895 | 0,925 |
| recursive-v1-128.32 | 1936 | 0,704 | 0,797 | 0,848 | 0,882 | 0,906 |
| recursive-v1-256.64 | 931 | 0,737 | 0,758 | 0,824 | 0,863 | 0,904 |
| recursive-v1-512.80 | 410 | 0,783 | 0,713 | 0,807 | 0,861 | 0,899 |
| recursive-v1-1024.80 | 189 | 0,793 | 0,000 | 0,715 | 0,822 | 0,872 |
| block_window-v1-128.1 | 1708 | 0,688 | 0,803 | 0,839 | 0,876 | 0,899 |
| block_window-v1-256.1 | 758 | 0,733 | 0,747 | 0,831 | 0,882 | 0,908 |
| block_window-v1-512.1 | 359 | 0,759 | 0,685 | 0,773 | 0,850 | 0,895 |
| topic_tiling-v2-256.100.80 | 1067 | 0,711 | 0,754 | 0,824 | 0,884 | 0,910 |
| topic_tiling-v2-512.100.80 | 582 | 0,753 | 0,711 | 0,814 | 0,857 | 0,904 |

- **A contexto fijo gana el chunk pequeño** hasta 2.560 tokens; el grande solo da mejor MRR. Con 640 tokens uno de 1.024 ni siquiera cabe.
- **Segmentar por temas empata con el corte fijo**: 0,857 frente a 0,861 (512) y 0,884 frente a 0,863 (256) a 2.560 tokens; una pregunta vale 0,21 puntos y la
  diferencia de 256 son 10 preguntas. No se ha podido medir la versión con embeddings: las clases no salen del equipo.

### Estadísticos sobre la muestra del curso (B)

| Estrategia | Chunks | p50 | p95 | Huérfanos | Coste (USD) | Segundos |
|---|---|---|---|---|---|---|
| structural | 61 | 62 | 90 | 5 | 0 | < 0,1 |
| recursive 512 | 20 | 178 | 454 | 0 | 0 | < 0,1 |
| sentence_window | 258 | 30 | 88 | 201 | 0 | < 0,1 |
| hierarchical | 78 | 65 | 211 | 5 | 0 | < 0,1 |
| semantic | 37 | 94 | 254 | 3 | no informado | 15 |
| topic | 21 | 169 | 452 | 0 | no informado | 9 |
| propositional (gpt-4o-mini) | 406 | 33 | 45 | 388 | 0,006 | 41 |
| contextual (gpt-4o-mini) | 62 | 115 | 171 | 0 | 0,006 | 25 |

Coincide con la tabla del directo: proposicional multiplica los chunks y casi todos quedan huérfanos. El huérfano se mide sin la cabecera. Con el modelo
principal (Sonnet) las dos últimas costaron 0,25 y 0,17 USD: 37 veces más por lo mismo.

## E3 y E4 · ¿Cifras en el texto? ¿Cabecera? (A, «otros relacionados»; 1 pregunta = 1,6 puntos)

| Texto | Estrategia | Buscador | MRR | hit@640 | hit@1.280 |
|---|---|---|---|---|---|
| base | whole-v1 | bm25 | 0,491 | 0,532 | 0,645 |
| base | whole-v1 | small-1536 | 0,504 | 0,516 | 0,677 |
| base | structural-v1 | bm25 | 0,500 | 0,742 | 0,871 |
| base | structural-v1 | small-1536 | 0,481 | 0,758 | 0,806 |
| con cifras | whole-v1-con_cifras | bm25 | 0,491 | 0,516 | 0,629 |
| con cifras | whole-v1-con_cifras | small-1536 | 0,506 | 0,500 | 0,629 |
| con cifras | structural-v1-con_cifras | bm25 | 0,490 | 0,742 | 0,823 |
| con cifras | structural-v1-con_cifras | small-1536 | 0,456 | 0,694 | 0,806 |
| sin cabecera | whole-v1-sin_cabecera | bm25 | 0,453 | 0,468 | 0,661 |
| sin cabecera | whole-v1-sin_cabecera | small-1536 | 0,555 | 0,548 | 0,758 |
| sin cabecera | structural-v1-sin_cabecera | bm25 | 0,479 | 0,790 | 0,855 |
| sin cabecera | structural-v1-sin_cabecera | small-1536 | 0,537 | 0,887 | 0,952 |

- **Cifras fuera.** Con año y horas en el texto, la vectorial no mejora y en componentes baja (MRR 0,481 → 0,456; hit@640 0,758 → 0,694). Es lo contrario de lo que hace el ejemplo
  del curso, y lo que dice su propia regla. Se queda como está (ADR 0006).
- **La cabecera no siempre ayuda.** Con vectores, **sin** cabecera se recuperan más relacionados (0,887 frente a 0,758 a 640 tokens en componentes; 0,548 frente a
  0,516 con el proyecto entero). Contradice la primera medida de §3.5 del plan (0,04 → 0,67), que solo miraba fases: allí no estaba el bloque de resumen, que ya
  identifica el proyecto. Son 62 preguntas con relevancia casi al azar, así que **no se cambia la cabecera**; queda como pregunta abierta para un golden de analogía.
- El golden «propio» está saturado (0,95–0,99 de MRR en todo): no distingue nada.

## E5 · ¿Hay un umbral para abstenerse? (D, 600 pares de cada clase)

Pares con CPV común: mediana 0,458 (p5 0,320; p95 0,604). Pares de CPV ajeno: 0,392 (0,271; 0,528). AUC 0,696. El corte elegido con la mitad de los pares (0,41)
conserva, en la otra mitad, el 72 % de los buenos y el 42 % de los malos: **no hay un umbral útil** con esta etiqueta. El 0,92 de la caché semántica deja pasar el 0,2 %: está pensado para casi
duplicados y no sirve para «parecido».

## Lo que no se ha medido

- Segmentación con embeddings sobre reuniones largas (clases vetadas; nuestras reuniones sintéticas caben en un chunk).
- Contextual y proposicional en recuperación: sin golden que las distinga y con coste por chunk.
- Con qué consultar (E4 original del plan: transcripción, turnos del cliente, hechos, formulario): necesita el golden de analogía.
- Latencia de una búsqueda: llega con pgvector (sesión 8).
