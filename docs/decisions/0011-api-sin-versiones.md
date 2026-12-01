# 0011 · Una API sin versiones y sin rutas duplicadas

**Estado:** aceptada (sesión 8, antes de la entrega). Plan: [`plan-limpieza-api.md`](../plan-limpieza-api.md), D-L.1 a D-L.5.

## Contexto

La regla «un contrato publicado no se rompe» obligaba a abrir una versión nueva por cada cambio incompatible y a mantener la
anterior. En ocho sesiones la API llegó a 26 rutas: tres formas de conversar (`/api/v1/conversations`, `/api/v2/conversations` y
`/sessions`), dos de estimar (`/api/v1/estimate` con `transcription` y `/api/v2/estimate` con el formulario) y una mezcla de rutas
con prefijo y sin él. Es un proyecto de curso: no hay clientes externos que protejan esas versiones, y la duplicación hacía la API
difícil de entender y de mantener.

## Decisión

- **Las rutas van en la raíz, sin versión.** Es el estilo de las rutas que fijan los enunciados (`/sessions`, `/embeddings/ingest`, `/search`).
- **Una función, una ruta.** Se conserva `/sessions` como única conversación (memoria, perfiles y revisión) y `POST /estimate` como única
  estimación de un turno. El formulario es el cuerpo de `/estimate`; sus campos de forma son opcionales, así que `{"description": "..."}`
  equivale al antiguo `/api/v1/estimate`.
- **Un cambio incompatible no abre versión:** se anota en `CHANGELOG.md` y se adaptan sus clientes (web, scripts, backend de negocio,
  colección de Postman) en el mismo commit. Un test fija la lista exacta de rutas.

Resultado: 12 rutas (salud, contexto, estimación con flujo y vista previa, sesiones, ingesta, indexación y búsqueda).

## Consecuencias

- Quien llamara a `/api/v1/*` o `/api/v2/*` recibe 404. Los clientes del repositorio se migran a la vez.
- Desaparecen las conversaciones con anclas (primer turno y última estimación fijos). El experimento que las comparaba queda como
  historia en `experiments/` y `evals/stress/`; `/sessions` resuelve lo mismo con la memoria de hechos.
- Si un día hay clientes externos, se volverá a versionar. Esta decisión se revisaría entonces.
