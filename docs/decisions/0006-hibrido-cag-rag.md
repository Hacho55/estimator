# 0006 · Sistema híbrido: CAG para lo estable, RAG para el histórico

**Estado:** aceptada (sesión 6). Números en [`docs/CAG_LIMITS.md`](../CAG_LIMITS.md). La ruta de ingesta pasó a `/ingestion/runs`: ver [ADR 0011](0011-api-sin-versiones.md).

## Contexto

El stress test (`evals/stress/REPORT.md`) mostró que el CAG no se rompe por capacidad: el modelo
leyó 230 k tokens y encontró la aguja entre 400 estimaciones. Se rompe por **selección** (con el
tope de 7 ejemplos por orden de lista, el pertinente desaparece en silencio desde 25
estimaciones) y por **coste** (×10 en frío a 400 estimaciones; la caché de prefijo acertó 7 de 18).
El histórico va a crecer, cambia cada semana, hay que citarlo y es confidencial.

## Decisión

- **Se quedan en CAG** (prompt fijo, caché de prefijo): rol, formato, restricciones, plantillas
  por tier, tarifas vigentes, glosario de roles y reglas de negocio.
- **Pasan a RAG** (sesión 7 en adelante): presupuestos históricos, transcripciones pasadas,
  propuestas, contratos y licitaciones. Esta sesión deja el **corpus auditado, limpio y
  seudonimizado**; aún no se vectoriza.
- **Pipeline offline separado del online.** La ingesta es una API asíncrona
  (`POST /api/v2/ingestion/runs` → 202, `GET /api/v2/ingestion/jobs/{id}`) que dispara el
  backend de negocio. La consulta (`/sessions`) no la espera ni la ejecuta.
- **Lo que se indexa no es lo que se inyecta.** El `content` del `Document` es el texto
  semántico; las cifras viajan en metadatos; lo que entra al prompt lo sigue renderizando
  `app/context/preprocessing.py` a partir del `source_id` recuperado.
- **Persistencia:** Postgres 16 con pgvector y Alembic (servicio `estimator-postgres`).

## Alternativas descartadas

- **CAG sin topes:** cabe, pero cuesta proporcional al corpus y la caché no es fiable.
- **RAG puro:** las tarifas y las reglas son pequeñas, estables y necesarias siempre; vectorizarlas
  es más caro y menos predecible.
- **Redis como almacén:** ya está para la caché semántica, pero las correspondencias de PII
  necesitan restricciones únicas y transacciones.

## Consecuencias

Un servicio más (Postgres). `AGENTS.md` deja de decir "no hay base de datos ni retrieval".
La salida truncada del tier `developer` (30 % de turnos) **no** se resuelve con esto: es otro frente.

## Revisar cuando

El corpus de una consulta quepa entero y estable (< 30 % de la ventana, refresco > 90 días), o
el proveedor garantice el acierto de caché.
