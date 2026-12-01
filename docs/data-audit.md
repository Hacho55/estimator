# Auditoría de datos

<!-- Generado por `python -m app.ingestion.audit_report --write`. No editar a mano. -->

Catálogo v1.0.0, auditado el 2026-11-28.

**11 fuentes.** Por decisión: exclude 4, include 5, review 2. Por capa: cag 2, eval 2, none 1, rag 5, runtime 1.

## Incluidas (5)

| Fuente | Capa | Formato | Dueño | Cobertura | Calidad mín. | RAG-ready |
|---|---|---|---|---|---:|:-:|
| `historical_budgets` | rag | json | comercial | 14 sectores | 3 | ✓ |
| `meeting_transcripts` | rag | txt | comercial | 14 sectores | 3 | ✓ |
| `proposals_docx` | rag | docx | comercial | 6 sectores | 4 | ✓ |
| `rate_cards` | cag | xlsx | finanzas | todos los sectores | 4 | ✓ |
| `historical_estimates_cag` | cag | md | comercial | logistica, retail, industria | 2 | ✗ |

## En revisión (2)

| Fuente | Capa | Formato | Dueño | Cobertura | Calidad mín. | RAG-ready | Motivo |
|---|---|---|---|---|---:|:-:|---|
| `signed_contracts_pdf` | rag | pdf | finanzas | banca, seguros, administracion_publica, legal | 3 | ✓ | Existe un PDF escaneado y la estrategia por clase de PDF sigue pendiente. |
| `public_tenders` | rag | json | comercial | administracion_publica | 3 | ✓ | La licencia de reutilización de los datos aún no está confirmada. |

## Excluidas (4)

| Fuente | Capa | Formato | Dueño | Cobertura | Calidad mín. | RAG-ready | Motivo |
|---|---|---|---|---|---:|:-:|---|
| `effort_benchmarks` | none | csv | delivery | — | 2 | ✗ | Solo calibración del generador; es numérico y no aporta texto que recuperar. |
| `golden_dataset` | eval | yaml | delivery | — | 5 | ✓ | Es para evaluar; indexarlo contaminaría las evals. |
| `demo_transcripts` | eval | md | comercial | — | 2 | ✗ | La cabecera lleva las etiquetas esperadas de las evals y no hay estimación cerrada. |
| `session_attachments` | runtime | mixed | comercial | — | 3 | ✓ | RAG efímero por sesión queda para la sesión 7. |

## Incluidas con problemas de refresco

- `historical_budgets` (declarado: semanal (CRM)): datos sintéticos generados de una vez; no se actualizan solos
- `meeting_transcripts` (declarado: por proyecto nuevo): generadas una vez junto con los presupuestos
- `proposals_docx` (declarado: por propuesta emitida): regenerable; no se versiona
- `rate_cards` (declarado: anual): las versiones de años anteriores están caducadas
- `historical_estimates_cag` (declarado: ninguna): texto congelado; cambiarlo cambia la huella del prompt de todas las versiones
