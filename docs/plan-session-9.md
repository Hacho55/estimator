# Plan de la sesión 9: del buscador a la estimación con fuentes

Objetivo: cerrar el flujo transcripción → ficha → presupuestos parecidos → contexto → estimación con citas. El diagnóstico de partida
está en [`arquitectura-actual.md`](../arquitectura-actual.md) y la decisión, en el [ADR 0014](decisions/0014-estimacion-con-rag.md).

## Fases

| Fase | Qué | Hecho cuando |
|---|---|---|
| F0 | Plan y ADR | Decisiones escritas |
| F1 | Contratos y recuperación: solo presupuestos enteros, filtro por sector, umbral y horas por fase | Tests sin base de datos y con Postgres |
| F2 | Reformulación: transcripción → ficha estructurada → texto de búsqueda | Tests con el modelo simulado |
| F3 | Contexto, generación, comprobación de citas y ruta `POST /estimate/from-transcript` | Tests del flujo entero |
| F4 | Calibrar el umbral con el golden y repetir el caso de `02_ambiguous.txt` con el modelo real (tope de 1 USD) | Medición guardada en `experiments/s09-rag/` |
| F5 | Spec, guía de uso, Postman, Swagger, insights, revisión externa | Comprobaciones en verde |

## Qué fallo del diagnóstico resuelve cada pieza

| Fallo | Pieza |
|---|---|
| 1 · La transcripción no cabe en `/search` | La ficha: se busca con un texto corto |
| 2 · Un único vector para varias necesidades | La ficha separa lo pedido de la charla. Buscar una vez por necesidad es expansión de consultas: sesión 10 |
| 3 · Sin filtros ni umbral | Filtro por sector y umbral calibrado con el golden |
| 4 · El mismo presupuesto repetido | Se buscan solo presupuestos enteros (`project`): uno por documento |
| 5 · No llega al generador y las horas no están en el texto | Contexto con las horas de cada fase, leídas del metadato |

## Resultado de F4

Umbral 0,48, medido ([`experiments/s09-rag/`](../experiments/s09-rag/README.md)). El caso de `02_ambiguous.txt` recupera cinco presupuestos
de retail, entre ellos el de fidelización, y estima 348 h con 7 de 9 tareas apoyadas en el histórico (unos 0,002 USD y 10 s); otras dos ejecuciones dieron 293 y 283 h. Límites: el umbral sale
de 11 casos realistas o ajenos y no quita ruido dentro de un sector, y la confianza que declara el modelo no está calibrada (evaluar la generación es de la sesión 11).

## Fuera

Búsqueda híbrida, reranking, expansión de consultas y enrutado (sesión 10); evaluación con RAGAS (sesión 11); pantalla en el
frontend. Tampoco límite de peticiones ni idempotencia, que el curso añade con una API pública en mente: aquí hay un solo worker.
