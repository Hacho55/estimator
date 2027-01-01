# Calibración de la estimación con histórico (sesión 9)

Corrida del 2027-01-01 con `openai/gpt-4.1-mini` y `openai/text-embedding-3-small`, sobre los 127 presupuestos del corpus sintético.
Decisión: **`RAG_MAX_DISTANCE = 0.48`** y se mantiene el filtro por sector.

| Conjunto | Qué mide | Distancia |
|---|---|---|
| 40 reuniones del golden con histórico | su propio presupuesto aparece siempre en el top-5 | ≤ 0,22 basta para las 40 |
| 3 transcripciones del ejercicio (realistas) | los cinco presupuestos entregados, del mismo sector | 0,28 – 0,42 |
| 8 proyectos ajenos al histórico (fichas a mano) | el presupuesto más parecido | 0,55 – 0,67 |

- **El golden no sirve para fijar el umbral.** Sus reuniones se generaron a partir de los presupuestos, así que aciertan con cualquier
  valor. Con 0,22, el caso de la tienda gourmet se habría quedado sin precedentes. El corte sale de las otras dos filas: a medio camino
  entre 0,42 y 0,55. Son 11 casos: es un punto de partida medido, no una garantía.
- **El umbral no detecta un sector sin histórico.** Las 5 reuniones de aeroespacial y defensa encuentran proyectos de otros sectores a
  0,19 – 0,31. Las para el filtro por sector, y por construcción: no hay presupuestos suyos. La ficha acertó el sector en 44 de 45.
- **Es una puerta para no estimar, no un filtro de ruido.** En las tres transcripciones pasan los cinco presupuestos del sector.
  `01_clear` lo enseña: pide un backend de autenticación PSD2 y recibe scoring de riesgo, mantenimiento de tarjetas y cuadros de mando de
  banca a 0,30 – 0,39. Se parecen en el sector, no en el trabajo, y aun así el modelo declaró `high`. Ordenar mejor es la sesión 10.
- **Las horas varían entre ejecuciones.** `02_ambiguous` dio 348, 293 y 283 h en tres ejecuciones con el mismo modelo y los mismos presupuestos.
- **Fidelización.** En el pre-work ese presupuesto no salía entre los 50 primeros chunks. Con la ficha es el 2.º de los entregados.
- **La confianza la declara el modelo.** Dio `high` en los tres casos, también con tareas sin fuente. No está calibrada.

Ficheros: `calibration.json` (barrido y distancias, `scripts/calibrate_rag.py --covered 40`) y `transcripts.json` (las tres
transcripciones del ejercicio por `estimate_from_transcript`, antes de fijar el umbral; ningún presupuesto entregado lo supera).
