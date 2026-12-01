# Plan: limpieza de la API (sesión 8, antes de la entrega)

La API acumuló 26 rutas en ocho sesiones porque una regla de `AGENTS.md` prohibía retirar un contrato publicado: cada cambio añadía una versión
(`/api/v1`, `/api/v2`) y la anterior se quedaba. Hay tres formas de conversar (`/api/v1/conversations`, `/api/v2/conversations`, `/sessions`) y dos
de estimar (`/api/v1/estimate`, `/api/v2/estimate`). El objetivo es una API de 12 rutas, sin prefijos ni duplicados, que siga funcionando igual.

## Decisiones

- **D-L.1 · Sin prefijo.** Todas las rutas van en la raíz, como `/sessions`, `/embeddings/ingest` y `/search`, que fijan los enunciados.
- **D-L.2 · Una sola forma de conversar: `/sessions`.** Es la que usan la web y las evals, y la única con memoria, perfiles y revisión.
  Se retiran las dos familias de `conversations`. Se conservan `select_history` y `ChatMessage`, que usa `llm_service`.
- **D-L.3 · Una sola forma de estimar: `POST /estimate`.** El cuerpo es el formulario (`description`). `project_type`, `detail_level` y
  `output_format` pasan a ser opcionales: sin ellos se comporta como el antiguo `/api/v1/estimate`; con ellos, como el antiguo `/api/v2/estimate`.
  `prompt_version` sigue en la query. Igual para `/estimate/stream` y `/estimate/preview`.
- **D-L.4 · Se retira `GET /api/v2/prompts`:** nadie lo usa. Las versiones disponibles se siguen validando al pedir `prompt_version`.
- **D-L.5 · Las rutas no se versionan.** Un cambio incompatible se anota en `CHANGELOG.md` y se adaptan sus clientes en el mismo commit.
  Cambia la regla de `AGENTS.md`. Queda en `docs/decisions/0011-api-sin-versiones.md`.

## API resultante

| Método | Ruta | Antes |
|---|---|---|
| GET | `/health` | igual |
| GET | `/context` | `/api/v1/context` |
| POST | `/estimate` | `/api/v1/estimate` y `/api/v2/estimate` |
| POST | `/estimate/stream` | `/api/v1/estimate/stream` y `/api/v2/estimate/stream` |
| POST | `/estimate/preview` | `/api/v1/estimate/preview` y `/api/v2/estimate/preview` |
| POST | `/sessions` | igual |
| GET | `/sessions/{session_id}` | igual |
| POST | `/sessions/{session_id}/estimate` | igual |
| POST | `/ingestion/runs` | `/api/v2/ingestion/runs` |
| GET | `/ingestion/jobs/{job_id}` | `/api/v2/ingestion/jobs/{job_id}` |
| POST | `/embeddings/ingest` | igual |
| POST | `/search` | igual |

Se retiran: las 10 rutas de `conversations` y `GET /api/v2/prompts`.

## Fases

1. **Backend.** Un solo router de estimación (`app/routers/estimations.py`), se borra `estimations_v2.py`, el almacén de conversaciones y su
   esquema si nadie más los usa. Rutas de ingesta sin prefijo. Mensajes de error que citan rutas viejas.
2. **Clientes.** Web (`page.tsx`, `readEstimateStream.ts`), `business_backend/ingestion_client.py`, `scripts/smoke_test.sh`, CI, `check_structure.py`.
3. **Tests.** Se borran los de rutas retiradas. Lo que comprobaban y sigue existiendo (caché, SSE, guardrails, fallback) pasa a `/estimate`.
4. **Documentación viva.** `AGENTS.md`, README, `docs/architecture.md`, `docs/specs/`, guía de uso, colección de Postman, `CHANGELOG.md` y ADR 0011.
   Los planes y los informes de sesiones pasadas no se tocan: son historia.
5. **Verificación.** `check_structure`, `ruff`, `pytest` completo, marcas `postgres` y `presidio`, `preflight_s08`, `npm run build` y test de la web, y un
   recorrido por HTTP de las 12 rutas. Revisión externa antes del commit.

## Criterio de hecho

- `app.openapi()` lista exactamente las 12 rutas de la tabla.
- `grep -rn "/api/v[12]"` no encuentra nada fuera de planes, informes antiguos y `CHANGELOG.md`.
- Todos los tests pasan, en local y en un clon sin `.env`.
