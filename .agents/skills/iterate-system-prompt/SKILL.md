---
name: iterate-system-prompt
description: Itera el system prompt del estimador CAG. Úsala cuando se pida mejorar la calidad de las estimaciones, ajustar el prompt o revisar los warnings de una versión.
disable-model-invocation: true
---

# Iterar el prompt

Ciclo: ejecutar, evaluar, identificar, modificar, repetir.

1. Mira el prompt sin gastar, con el servidor en `development`: `POST /estimate/preview?prompt_version=<versión>` con `{"description": ...}`.
2. Una versión nueva es una carpeta nueva en `app/prompts/estimation/<versión>/` (copia de la anterior). No edites una carpeta ya publicada. Cambia solo los `.j2` de esa carpeta.
3. Diagnóstico:
   - Redacción o condicionales de formato/detalle: los `.j2` de la versión.
   - Orden, segmentos o punto de caché: `app/services/prompt_builder.py` (no la redacción).
   - Precios descalibrados: revisa `RATE_CARD` (`app/domain/rates.py`) y los ejemplos en `app/prompts/estimation/examples.md` (skill `add-estimation-example`: cambia todas las versiones).
   - Desglose genérico o información irrelevante: refuerza `<constraints>` / `<scope>` en los `.j2` de la versión nueva.
4. Añade su huella a `FINGERPRINTS` en `tests/prompts/test_prompt_fingerprints.py` (la versión nueva no cambia las demás).
5. Con credenciales, evalúa y compara con la versión anterior (`docs/evals.md`). Ojo con qué versión mide cada ruta: `LLM_PROMPT_VERSION` solo cambia `/estimate`; `/sessions` usa siempre `SESSION_PROMPT_VERSION` (`app/routers/sessions.py`, hoy `v4`), y las evals van por sesiones. Para medir una versión de sesión, cambia esa constante en la rama de prueba. Antes de comparar, comprueba que el `prompt_version` de las respuestas empieza por la carpeta que querías medir.
6. Revisa en Langfuse la traza `generate-estimation` si hay claves: JSON válido a la primera, warnings, tokens, caché y coste.
7. Anota el `prompt_version` nuevo (`<carpeta>-<hash>`) en `CHANGELOG.md`.
