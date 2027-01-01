# Arquitectura de un turno de sesión

Cómo se atiende `POST /sessions/{id}/estimate` al cierre de la sesión 5. El porqué de cada
pieza está en [docs/decisions/](decisions/README.md) y su comportamiento esperado, con el test
que lo cubre, en [docs/specs/](specs/README.md).

## Recorrido

```mermaid
sequenceDiagram
    autonumber
    participant F as Front (Next)
    participant B as business_backend
    participant R as routers/sessions.py
    participant S as state/sessions.py + memory.py
    participant L as services/llm_service.py
    participant C as critic.py + boss.py
    participant M as llm_client.py (LiteLLM)

    F->>B: POST /api/auth/demo-login
    B-->>F: JWT {sub, tier, aud, exp}
    F->>R: multipart (transcript, adjuntos) + Bearer
    R->>R: security/caller.py valida el JWT → tier
    R->>S: get(session, owner=sub) · lock · ¿sigue activa?
    R->>R: attachments/ extrae texto (hilo aparte, cupo compartido)
    R->>L: generate(turno, historial, memoria, adjuntos, tier)
    L->>L: guardrails: PII e inyección; adjuntos como dato
    L->>M: actor: system del tier + memoria al final · user con adjuntos
    L->>L: tier_views: motor común (tarifas, costes, totales) y vista del tier
    opt tier con review = acb (pm, executive)
        L->>C: propiedades deterministas + auditor LLM (critic/v1)
        C->>M: critic
        C-->>L: Boss: accept / iterate con critic_feedback (≤ 2 actores) / synthesize
    end
    L-->>R: vista, avisos, revisión, uso y coste
    R->>M: extractor de memoria (delta, metadata/v2)
    R->>S: apply_update (fusión en código) + memory_log
    R->>S: historial += (turno con referencia a adjuntos, borrador corregido y tachado)
    R-->>F: respuesta (tier, vista, memoria, cambios, revisión, uso, latencia)
```

## Dónde vive cada responsabilidad

| Capa | Archivo | Decide | No hace |
|---|---|---|---|
| HTTP | `app/routers/sessions.py` | Forma de la petición y la respuesta, orden del turno, adjuntos y memoria | Prompt ni llamadas al modelo |
| Identidad | `app/security/caller.py` | Quién llama y con qué tier | Leer el tier del cuerpo |
| Perfil | `app/tiers.py` | Plantilla, schemas y revisión por tier | Lógica de negocio |
| Estado | `app/state/sessions.py`, `app/state/memory.py` | Historial, memoria, fusión, olvido, propiedad de la sesión | Llamar al modelo |
| Orquestación | `app/services/llm_service.py`, `review_loop.py` | Pasos del turno, cachés, presupuesto, topes | HTTP |
| Prompt | `app/prompts/estimation/v4/`, `app/services/prompt_builder.py` | Texto por tier, segmentos de caché, memoria al final | Datos de negocio |
| Contexto CAG | `app/context/cag.py`, `app/prompts/estimation/examples.md` | Tarifas y ejemplos fijos, el mismo texto en cada llamada (ADR 0012) | Elegir ejemplos por petición |
| Revisión | `app/services/critic.py`, `app/services/boss.py` | Issues estructurados; aceptar, iterar o sintetizar | Reescribir la estimación |
| Validación | `app/services/postprocessor.py`, `app/services/tier_views.py` | Aritmética, tarifas, rangos y vista por tier | Juicio del modelo |
| Guardrails | `app/services/guardrails.py` (detección en `app/privacy/`) | PII e inyección en entrada, contexto dinámico y salida | Rechazar datos externos por una frase |
| Modelo | `app/services/llm_client.py` | Única salida hacia LiteLLM | Decidir nada del producto |
| Negocio | `business_backend/` | Usuarios, tier y presupuestos históricos (exportación para la ingesta) | Nada del prompt |

## Capas

De abajo arriba; cada una solo importa de las anteriores. La lista exacta está en `tests/test_layers.py`
y el porqué, en [ADR 0008](decisions/0008-capas.md).

| Capa | Paquetes | No importa |
|---|---|---|
| Base | `config`, `errors`, `domain`, `privacy`, `observability` | Nada de lo demás |
| Contratos y referencia | `schemas`, `tokens`, `tiers`, `prompts`, `context` | Piezas, conductor, HTTP |
| Piezas | `attachments`, `security`, `persistence`, `state`, `evaluation`, `rag` (sesión 7) | Unas a otras, conductor, HTTP |
| Conductor | `services` | `routers`, `ingestion` |
| Offline | `ingestion` | `services`, `state`, `routers` |
| Transporte | `routers`, `main` | Lógica de negocio (esto no lo mira el test) |

¿Dónde va el código nuevo? Si una pieza necesita a otra, el método que las une va en el conductor. Si dos capas
comparten una regla pura, baja a `domain`. Si no encaja, se decide en la tabla antes de crear otra carpeta.

## Spans de una traza

Una traza por turno, con nombres estables para filtrar en Langfuse:

`extract-attachment` (uno por archivo) · `build-prompt` · `generate-estimate` (`actor-N` en
la revisión, `repair-estimate` si hubo que reparar el JSON) · `postprocess` · `critic-N` ·
`boss-N` · `extract-metadata`.

## Topes y coste por turno

| Tier | Llamadas típicas | Máximas | Medido (landing, 2026-11-16) |
|---|---|---|---|
| developer | 2 | 3 | 105 s, 0,054 USD |
| pm / executive | 3 | 7 | 107 s, 0,069 USD (pm) |

Los objetivos del plan eran < 12 s (developer) y < 25 s (pm). La primera medición los supera
con creces porque el actor genera unos 5.000 tokens de salida: es lo primero que hay que
revisar (`docs/evals.md`).

## Almacén vectorial (sesión 8)

`POST /embeddings/ingest` (token de servicio) y `POST /search` (llamante online), sin versión. Ingesta en una transacción:
bloqueo consultivo compartido del corpus → registro canónico (422 si no coincide) → olvido pendiente (409) → duplicado (409) → base del corpus (409) → huella del índice →
`documents` (`ON CONFLICT`) → chunks `project` y `budget_component` → un lote de embeddings → `chunks` → commit. Búsqueda:
huellas (sin vectores, 200 vacío sin modelo) → embedding de la consulta → instantánea `REPEATABLE READ` que relee la huella y
ordena por `cosine_distance`. El olvido toma el bloqueo exclusivo y borra `documents` (cascada) antes que el JSONL,
dejando marca en `vector_forget_pending` hasta que borra la correspondencia.
`services/` recibe el almacén como `Protocol`; `persistence/vector_store.py` lo implementa. ADR 0010.

## Estimación con histórico (sesión 9)

`POST /estimate/from-transcript`: tachado (sin Presidio, 503) → ficha del proyecto (una llamada al modelo) → `find_budgets`, que busca
presupuestos enteros con filtro de sector y umbral y lee las horas de cada fase → si no hay ninguno, `insufficient` sin generar →
contexto delimitado por fuente → borrador del modelo, con una corrección como mucho → citas comprobadas, costes y totales por código.
No pasa por sesiones, perfiles ni cachés. El texto del histórico no llega a Langfuse. ADR 0014.

## Pipeline offline de ingesta (sesión 6)

Separado del turno online: no comparte petición ni latencia. Lo dispara el backend de negocio
(`POST /ingestion/runs`, 202) y corre en segundo plano: catálogo (doble puerta) → loader →
parser → limpieza y validación (Pydantic por registro, Pandera por conjunto) → normalizer →
seudonimización (Presidio + HMAC) → `Document` en JSONL, cuarentena e informe en el job (Postgres).
pandas y Pandera solo se importan aquí. Mapa de piezas y dónde ajustar: [`session-6.md`](session-6.md).
