---
name: add-estimation-example
description: Añade o edita una estimación de referencia en el contexto CAG del estimador. Úsala al incorporar un presupuesto de referencia, cambiar un ejemplo o revisar si el prompt sigue cabiendo.
disable-model-invocation: true
---

# Añadir un ejemplo

Los ejemplos son texto fijo en `app/prompts/estimation/examples.md` (ADR 0012): el modelo los recibe tal cual.

- Escríbelos ya limpios: sin nombres de cliente, emails ni teléfonos; horas (no días), roles de `RATE_CARD` y totales calculados (horas por tarifa).
- Mismo formato que los demás: separador `===== ESTIMACIÓN DE REFERENCIA N =====`, numeración seguida y el cierre `===== FIN DE ESTIMACIONES DE REFERENCIA =====`.
- No repitas un sector que ya esté cubierto si puedes aportar otro (web, móvil, API, interno, e-commerce). Entre 5 y 7 ejemplos: pasarse es la señal para llevar los proyectos parecidos a RAG, no para seguir metiendo texto.
- El archivo es compartido por todas las versiones del prompt, así que la regla de «una versión nueva es una carpeta nueva» no lo cubre: editarlo cambia el prompt, y la huella, de **todas** las versiones. Hazlo a propósito: actualiza `FINGERPRINTS` en `tests/prompts/test_prompt_fingerprints.py`, anota el cambio y las huellas nuevas en `CHANGELOG.md` y vuelve a pasar las evals (las anteriores dejan de valer).
- Añade su `id`, `client_name` y `title` a `data/catalog/prompt_examples.yaml`: la ingesta manda a cuarentena el presupuesto del corpus que lo repita. Ese archivo se versiona y el repositorio es público: el cliente tiene que ser **ficticio**, como los actuales. Nunca un cliente o una persona real.
- Verifica: `uv run pytest tests/prompts tests/test_prompt_builder.py` y mira el prompt con `POST /estimate/preview` (`token_budget.fits`).
