# Decisiones de arquitectura

Una por decisión que cuesta revertir. Cada una dice el contexto, qué se decidió, qué se
descartó y cuándo revisarla. Las decisiones D1–D16 del plan (`docs/plan-session-5.md`) están
agrupadas aquí por tema.

| Nº | Decisión | Plan |
|---|---|---|
| [0001](0001-adjuntos-camino-b.md) | Adjuntos por extracción local (camino B) y como dato | D2, D3 |
| [0002](0002-historial-y-memoria.md) | Historial y memoria separados; memoria por delta | D6 |
| [0003](0003-tiers.md) | Perfiles con plantilla, schema y vista propios; tier firmado | D7, D8, D9, D15 |
| [0004](0004-evaluacion.md) | Propiedades, pirámide de evals y juez calibrado | D10, D11, D12 |
| [0005](0005-actor-critic-boss.md) | Actor-Critic-Boss con el Boss en código | D13, D14 |
| [0006](0006-hibrido-cag-rag.md) | Híbrido: CAG para lo estable, RAG para el histórico | Sesión 6 |
| [0007](0007-datos-y-privacidad.md) | Datos del corpus, validación y privacidad | Sesión 6 |
| [0008](0008-capas.md) | Capas con contrato comprobado | Sesión 7, D-7.11 |
| [0009](0009-troceado-y-embeddings.md) | Troceado, modelo de embeddings y contrato del índice | Sesión 7 |
| [0010](0010-almacen-vectorial.md) | Almacén vectorial en Postgres y búsqueda por coseno | Sesión 8, D-8.1–D-8.12 |
| [0011](0011-api-sin-versiones.md) | Una API sin versiones y sin rutas duplicadas | Sesión 8, limpieza D-L.1–D-L.5 |
| [0012](0012-simplificar-como-el-curso.md) | Ejemplos fijos, sin `/context` y sin herramientas | Sesión 8, auditoría contra el curso |
| [0013](0013-indice-hnsw-halfvec.md) | Índice HNSW `halfvec` con la configuración medida | Sesión 8, fase 7 |
| [0014](0014-estimacion-con-rag.md) | Estimación apoyada en el histórico, en una ruta propia | Sesión 9 |

Las herramientas (D1, D4, D5), descritas en 0001 y 0003, se retiraron en 0012.
