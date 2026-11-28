# Auditoría de datos

<!-- Generado por `python -m app.ingestion.audit_report --write`. No editar a mano. -->

Catálogo v1.0.0, auditado el 2026-11-28.

**13 fuentes.** Por decisión: exclude 5, include 5, review 3. Por capa: cag 2, eval 2, none 1, rag 6, runtime 2.

## Incluidas (5)

| Fuente | Capa | Formato | Dueño | Cobertura | Calidad mín. | RAG-ready |
|---|---|---|---|---|---:|:-:|
| `historical_budgets` | rag | json | comercial | 14 sectores | 3 | ✓ |
| `meeting_transcripts` | rag | txt | comercial | 14 sectores | 3 | ✓ |
| `proposals_docx` | rag | docx | comercial | 6 sectores | 4 | ✓ |
| `rate_cards` | cag | xlsx | finanzas | todos los sectores | 4 | ✓ |
| `historical_estimates_cag` | cag | python | comercial | logistica, retail, industria | 2 | ✗ |

## En revisión (3)

| Fuente | Capa | Formato | Dueño | Cobertura | Calidad mín. | RAG-ready | Motivo |
|---|---|---|---|---|---:|:-:|---|
| `signed_contracts_pdf` | rag | pdf | finanzas | banca, seguros, administracion_publica, legal | 3 | ✓ | Existe un PDF escaneado y la estrategia por clase de PDF sigue pendiente. |
| `public_tenders` | rag | json | comercial | administracion_publica | 3 | ✓ | La licencia de reutilización de los datos aún no está confirmada. |
| `completed_projects_backend` | rag | json | delivery | logistica, retail, industria | 4 | ✓ | Deriva de historical_budgets y no debe indexarse dos veces. |

## Excluidas (5)

| Fuente | Capa | Formato | Dueño | Cobertura | Calidad mín. | RAG-ready | Motivo |
|---|---|---|---|---|---:|:-:|---|
| `effort_benchmarks` | none | csv | delivery | — | 2 | ✗ | Solo calibración del generador; es numérico y no aporta texto que recuperar. |
| `golden_dataset` | eval | yaml | delivery | — | 5 | ✓ | Es para evaluar; indexarlo contaminaría las evals. |
| `demo_transcripts` | eval | md | comercial | — | 2 | ✗ | La cabecera lleva las etiquetas esperadas de las evals y no hay estimación cerrada. |
| `session_attachments` | runtime | mixed | comercial | — | 3 | ✓ | RAG efímero por sesión queda para la sesión 7. |
| `web_search` | runtime | mixed | comercial | — | 2 | ✗ | Es una herramienta, no corpus; sigue disponible como function calling. |

## Incluidas con problemas de refresco

- `historical_budgets` (declarado: semanal (CRM)): datos sintéticos generados de una vez; no se actualizan solos
- `meeting_transcripts` (declarado: por proyecto nuevo): generadas una vez junto con los presupuestos
- `proposals_docx` (declarado: por propuesta emitida): regenerable; no se versiona
- `rate_cards` (declarado: anual): las versiones de años anteriores están caducadas
- `historical_estimates_cag` (declarado: ninguna): un único commit; semillas de demostración, nunca refrescadas
