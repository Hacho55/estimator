# 0012 · Simplificar lo que el curso no necesita: ejemplos fijos, sin `/context` y sin herramientas

**Estado:** aceptada (sesión 8, antes de la entrega). Sustituye a la parte de selección de ejemplos de la sesión 2 y a las
herramientas de 0001 (D1, D4) y 0003 (D5).

## Contexto

Una auditoría contra la rama `session_08_live` del curso mostró tres piezas que el curso no tiene y que el proyecto no
necesita para lo que enseña la sesión 8:

- **Ejemplos del prompt.** Vivían como datos sucios a propósito en `app/context/examples.py`, y unas 380 líneas de
  `preprocessing.py` los limpiaban, filtraban por antigüedad, limitaban en número y recortaban por tokens. Venía del
  experimento de contexto de la sesión 2. El curso, desde la sesión 5, escribe los ejemplos como texto fijo en `examples.j2`.
- **`GET /context`.** Contaba qué ejemplos había elegido esa selección. Sin selección no tiene nada que contar.
- **Herramientas** (búsqueda web y proyectos similares, con una fase de investigación previa a estimar). El curso no tiene
  herramientas en la sesión 8 y no aportaban a ningún ejercicio entregado.

## Decisión

- **Los ejemplos son texto fijo** en `app/prompts/estimation/examples.md`: el texto que el modelo ya recibía, congelado
  carácter a carácter. Cambiar un ejemplo es editar ese texto. El prompt no cambia, así que no hay versión nueva y las
  evals siguen valiendo; un test lo comprueba con la huella de cada versión.
- **Se retira `GET /context`.** Para ver lo que recibe el modelo sin pagar queda `/estimate/preview`. La API pasa a 11 rutas.
- **Se retiran las herramientas**, su fase de investigación, sus prompts y el endpoint del backend de negocio que las servía.
  Las plantillas v4 ya publicadas conservan el hueco `<tool_results>`, que queda siempre vacío.

## Consecuencias

- Menos código que explicar: la regla es «si el curso no lo necesita y no se puede justificar en dos frases, no va».
- Lo que sí va más allá del curso queda justificado en el README («Diferencias con el curso y por qué»).
- El experimento de la sesión 2 queda como historia en `experiments/`: sus scripts dependían de la selección y se retiran.
- Cuando la estimación use la búsqueda (sesión 9), los proyectos parecidos llegarán por RAG, no por una herramienta.
