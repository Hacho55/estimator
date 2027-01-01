# 0014 · Estimación apoyada en el histórico, en una ruta propia

- **Estado:** aceptada (2026-12-25)
- **Contexto:** `/search` encuentra presupuestos, pero nada los lleva al generador (fallo 5 de `arquitectura-actual.md`). La
  generación actual (`/estimate`, `/sessions`) trabaja con contexto fijo.

## Decisión

`POST /estimate/from-transcript` recibe una transcripción y devuelve una estimación que cita presupuestos históricos:

1. **Ficha.** Una llamada al modelo extrae qué se pide, tecnologías, sector y restricciones (`services/query_reformulator.py`). Sin
   evidencia en el texto, el campo queda vacío. Con la ficha se compone un texto corto con la misma forma que los presupuestos.
2. **Recuperación.** `VectorSearcher.find_budgets` busca solo chunks `project` (el presupuesto entero, uno por documento), filtra por
   sector si la ficha lo trae y descarta lo que supere el umbral. Después lee las horas de cada fase de sus metadatos.
3. **Sin evidencia, sin generar.** Si nada pasa el umbral, responde `confidence: insufficient` y no llama al generador.
4. **Generación.** El modelo propone tareas con rol, horas y fuentes. El coste y los totales los calcula el código.
5. **Comprobación.** Cada fuente citada tiene que ser una de las entregadas. Si no, un reintento con la corrección; si persiste, se
   quita la cita y la confianza baja a `low`. Si ninguna tarea conserva una cita válida, no da cifras.

## Por qué una ruta nueva

La regla del proyecto es una ruta por función (ADR 0011). Esta respuesta es otra función: lleva citas, confianza y puede negarse a
estimar. Dentro de `/sessions/{id}/estimate`, como proponía el diagnóstico, habría que mezclarla con memoria, perfiles y revisión.
Así se compara con y sin histórico sobre la misma transcripción. Es también la forma del curso.

## Consecuencias

- La respuesta incluye la ficha, el texto buscado y los presupuestos encontrados con su distancia: se ve qué pasó en cada paso.
- El texto del histórico no llega a Langfuse: la generación usa `llm_client.complete_untraced`, como el resto del corpus.
- Sin Presidio no se envía nada (503), igual que en `/search`.
- `/search` no cambia.
- Lo que queda fuera está en [`plan-session-9.md`](../plan-session-9.md).
