# Prueba de cordura de los embeddings

Generado con `scripts/compare.py --pairs --models small,small-768,small-256,large,bge-m3,qwen3-8b,gemini-001 --write` el 2026-11-29. Parejas:
`evals/embedding_pairs.yaml` (textos inventados, nada del corpus). Coseno con la biblioteca estándar.

## Margen

Pareja cercana menos negativo difícil (*hard*) o ajeno (*far*) de su grupo. Lo que importa es el signo y la holgura:
cada modelo tiene su escala y los valores absolutos no se comparan entre columnas.

| Grupo | Contra | small | small-768 | small-256 | large | bge-m3 | qwen3-8b | gemini-001 |
|---|---|---|---|---|---|---|---|---|
| en-a | far | +0.404 | +0.392 | +0.380 | +0.465 | +0.226 | +0.312 | +0.209 |
| en-1 | hard | +0.364 | +0.356 | +0.361 | +0.314 | +0.151 | +0.187 | +0.151 |
| es-a | far | +0.443 | +0.419 | +0.386 | +0.489 | +0.249 | +0.301 | +0.232 |
| es-1 | hard | +0.275 | +0.266 | +0.253 | +0.275 | +0.147 | +0.270 | +0.151 |
| es-dom1 | hard | +0.191 | +0.194 | +0.194 | +0.217 | +0.155 | +0.210 | +0.177 |
| es-dom2 | hard | +0.084 | +0.092 | +0.091 | +0.082 | -0.013 | +0.055 | +0.053 |
| es-dom3 | hard | +0.132 | +0.155 | +0.191 | +0.050 | -0.012 | +0.057 | +0.039 |
| x-a | far | +0.412 | +0.387 | +0.363 | +0.445 | +0.231 | +0.307 | +0.208 |

## Similitud

| Pareja | Espera | small | small-768 | small-256 | large | bge-m3 | qwen3-8b | gemini-001 |
|---|---|---|---|---|---|---|---|---|
| en-a-near | near | 0.596 | 0.608 | 0.582 | 0.666 | 0.656 | 0.818 | 0.767 |
| en-a-far | far | 0.192 | 0.216 | 0.202 | 0.201 | 0.429 | 0.505 | 0.559 |
| en-c-open | open | 0.541 | 0.565 | 0.570 | 0.483 | 0.576 | 0.695 | 0.657 |
| en-1-near | near | 0.580 | 0.593 | 0.629 | 0.575 | 0.626 | 0.739 | 0.750 |
| en-1-hard | hard | 0.216 | 0.237 | 0.269 | 0.261 | 0.475 | 0.552 | 0.599 |
| en-3-open | open | 0.528 | 0.542 | 0.545 | 0.452 | 0.583 | 0.612 | 0.665 |
| es-a-near | near | 0.690 | 0.694 | 0.661 | 0.758 | 0.643 | 0.849 | 0.830 |
| es-a-far | far | 0.247 | 0.274 | 0.275 | 0.269 | 0.394 | 0.548 | 0.598 |
| es-c-open | open | 0.564 | 0.559 | 0.540 | 0.581 | 0.597 | 0.778 | 0.782 |
| es-1-near | near | 0.600 | 0.602 | 0.603 | 0.570 | 0.615 | 0.885 | 0.803 |
| es-1-hard | hard | 0.325 | 0.337 | 0.350 | 0.295 | 0.468 | 0.615 | 0.653 |
| es-3-open | open | 0.527 | 0.537 | 0.551 | 0.498 | 0.589 | 0.683 | 0.691 |
| es-dom1-near | near | 0.723 | 0.740 | 0.769 | 0.766 | 0.804 | 0.885 | 0.863 |
| es-dom1-hard | hard | 0.532 | 0.546 | 0.575 | 0.549 | 0.649 | 0.675 | 0.685 |
| es-dom2-near | near | 0.653 | 0.668 | 0.716 | 0.640 | 0.722 | 0.842 | 0.802 |
| es-dom2-hard | hard | 0.570 | 0.576 | 0.624 | 0.558 | 0.735 | 0.788 | 0.749 |
| es-dom3-near | near | 0.517 | 0.542 | 0.547 | 0.460 | 0.504 | 0.726 | 0.702 |
| es-dom3-hard | hard | 0.384 | 0.388 | 0.356 | 0.410 | 0.517 | 0.668 | 0.662 |
| x-a-near | near | 0.540 | 0.539 | 0.499 | 0.620 | 0.632 | 0.831 | 0.766 |
| x-a-far | far | 0.127 | 0.153 | 0.136 | 0.175 | 0.401 | 0.524 | 0.558 |
| num-year | open | 0.951 | 0.951 | 0.955 | 0.942 | 0.904 | 0.939 | 0.933 |
| num-other | open | 0.590 | 0.598 | 0.574 | 0.714 | 0.702 | 0.771 | 0.852 |

## Vectores

| Configuración | Modelo | Dimensiones | Norma mín.–máx. | ms | Tokens |
|---|---|---|---|---|---|
| small | `openrouter/openai/text-embedding-3-small` | 1536 | 0.9995–1.0004 | 2754 | 343 |
| small-768 | `openrouter/openai/text-embedding-3-small` | 768 | 0.9995–1.0005 | 995 | 343 |
| small-256 | `openrouter/openai/text-embedding-3-small` | 256 | 0.9996–1.0005 | 599 | 343 |
| large | `openrouter/openai/text-embedding-3-large` | 3072 | 0.9994–1.0005 | 2468 | 343 |
| bge-m3 | `openrouter/baai/bge-m3` | 1024 | 1.0000–1.0000 | 1863 | 412 |
| qwen3-8b | `openrouter/qwen/qwen3-embedding-8b` | 4096 | 1.0000–1.0000 | 4973 | 374 |
| gemini-001 | `openrouter/google/gemini-embedding-001` | 3072 | 1.0000–1.0000 | 3956 | 301 |

## Comentario

- **Se reproduce el curso** (0,596 / 0,192 / 0,541): el proxy no altera el modelo. La pareja cercana en inglés no llega al 0,6 que se
  esperaba y la ambigua casi la iguala: por eso aquí se mira el margen.
- **Los negativos del dominio son los que enseñan.** Contra una pareja ajena todos los modelos separan (≥ 0,20). Entre encargos que
  comparten vocabulario («integración del ERP» y «migración del ERP») el margen de 3-small baja a 0,08 y bge-m3 se equivoca en dos de tres.
- **3-small a 1536 se mantiene.** 3-large gana en las parejas ajenas y la cruzada, pero no en las difíciles del dominio (0,050 frente a
  0,132 en `es-dom3`). Recortar a 768 o 256 no empeora de forma clara; tampoco hace falta con 10 MB de índice.
- **El año no se distingue**: «2024» y «2023» de la misma app dan 0,95 en todos. Va a un filtro.
- **Límites.** Una o dos parejas por caso: orienta, no decide. Decide la recuperación (E1 y E6). Latencias de una sola llamada.
