# Límites del CAG del estimador

Entregable del ejercicio pre-sesión 6, con el vocabulario del Módulo 3. Fuente de los números:
[`evals/stress/REPORT.md`](../evals/stress/REPORT.md) (dos corridas, actor `claude-sonnet-5.5`,
tier `developer`). Decisión que se deriva: [ADR 0006](decisions/0006-hibrido-cag-rag.md).

## Las cuatro restricciones

| Restricción | ¿Se cumple? | Evidencia medida |
|---|---|---|
| Cabe en la ventana | **Sí** | 400 estimaciones = 108 k tokens; el proveedor aceptó 230 k. La guarda propia corta a 116 k (`MODEL_CONTEXT_WINDOW=128000`) |
| Coste por consulta | **No** al crecer | En frío 0,053 USD (5 estimaciones) → 0,544 USD (400), ×10,3. Caché de prefijo: 7 de 18 llamadas calientes |
| Latencia | **No**, pero no por el contexto | 38–48 s planos de 14 k a 230 k tokens de entrada; la marca `tokens_out` (8–16 k en `developer`) |
| Calidad bajo carga | **Sí** sin topes; **no** con los de producción | 9/9 requisitos a 230 k tokens y aguja citada 37/38. Con 7 ejemplos por orden de lista, el pertinente cae en silencio desde 25 estimaciones |

`viable = False`. Fallan coste y selección; la latencia falla por la salida, que RAG no arregla.

## Los cuatro ejes

| Eje | Hoy | Proyectado | Empuja a |
|---|---|---|---|
| Volumen / ventana | 6 estimaciones (< 5 %) | cientos al año (400 = 84 % de 128 k) | RAG |
| Refresco | estático | semanal | RAG |
| Trazabilidad | parcial | crítica (defender la cifra) | RAG |
| Sensibilidad | alta | alta, con acceso por tier | RAG |

Resultado: **híbrido**. CAG para tarifas, reglas y plantillas; RAG para el histórico.

## Lo que matiza el material del curso

- *Lost in the middle* no apareció con este modelo y esta tarea (aguja con palabra única). Lo
  "perdido en el medio" lo quitaba el código: truncado del adjunto y selección por orden.
- El contrafactual "RAG ≈ 0,05 USD por turno" no incluye embeddings, BBDD vectorial ni operación.
  Medido en la sesión 7 (parcial): el índice completo del histórico son 32 k tokens, ≈ 0,0006 USD con 3-small; una consulta de
  reunión (≈ 220 tokens) cuesta ≈ 0,000005 USD, y cinco proyectos recuperados son ≈ 1.300 tokens de contexto, frente a los 14–108 k del CAG. Falta la
  BBDD vectorial y la operación (sesión 8): el coste de RAG está en el contexto y la salida, no en los embeddings.
- La salida truncada (30 % de turnos con 16 k) es un frente aparte.

## Calcularlo

`uv run python -m app.ingestion.architecture` imprime la viabilidad y la recomendación con estos
números (perfil `ESTIMADOR_MEDIDO`).
