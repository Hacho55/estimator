# Sesión 6 · registro rápido

Qué se construyó, dónde está cada pieza y dónde tocar cuando pregunten cómo funciona. Plan y
razonamiento completos: [`plan-session-6.md`](plan-session-6.md). Decisiones:
[ADR 0006](decisions/0006-hibrido-cag-rag.md) (híbrido) y [ADR 0007](decisions/0007-datos-y-privacidad.md)
(datos y privacidad). Límites medidos del CAG: [`CAG_LIMITS.md`](CAG_LIMITS.md).

## En una frase

El estimador pasa a **híbrido**: lo estable sigue en el prompt (CAG) y el histórico se prepara
para RAG con un **pipeline offline** que audita, extrae, limpia y seudonimiza el corpus antes de
vectorizarlo (sesión 7).

## Recorrido de una ingesta

```
backend de negocio ──POST /api/v2/ingestion/runs {source_name} (Bearer)──▶ 202 + job_id
                                                                          │ BackgroundTasks
catálogo (¿include?) ─▶ loader ─▶ parser ─▶ clean ─▶ validate ─▶ normalizer ─▶ seudonimizar ─▶ JSONL
   doble puerta          fs/http   por formato  repara   Pydantic+Pandera  Document     Presidio+HMAC    + cuarentena
                                                         cuarentena/descarta                           + informe en el job
GET /api/v2/ingestion/jobs/{id} ◀─ estado: pending → running → completed | failed
```

## Mapa de piezas

| Pregunta | Dónde mirar | Dónde ajustar |
|---|---|---|
| ¿Qué fuentes existen y cuáles entran? | `data/catalog/catalog.yaml`, informe `docs/data-audit.md` | El YAML (cada decisión distinta de `include` lleva motivo); regenerar con `python -m app.ingestion.audit_report --write` |
| ¿Qué forma tiene un registro limpio / un documento? | `app/schemas/ingestion.py` (`BudgetRecord`, `Document`) | Solo campos aditivos; es el contrato de todo el pipeline |
| ¿Cómo se lee cada formato? | `app/ingestion/loaders/`, `app/ingestion/parsers/` (JSON, TXT por turnos, DOCX por secciones, PDF por páginas, XLSX de tarifas) | Un parser por formato; PDF/DOCX reutilizan `app/attachments/extractor.py` |
| ¿Qué se repara, qué va a cuarentena, qué se descarta? | `app/ingestion/cleaning/policy.py` (política como dato) | Umbrales: duplicados (título 0,85 / resumen 0,75 / 180 días), atípicos (×10 la mediana), ratio real/estimado [0,5; 3] |
| ¿Dónde están las reglas de negocio (horas/día, roles)? | `app/ingestion/cleaning/normalize.py` | Una sola implementación para CAG e ingesta; `ROLE_ALIASES` en `preprocessing.py` |
| ¿Qué texto se indexa? | `app/ingestion/normalizer.py` | `content` = texto semántico sin cifras; cifras en `metadata.extra`. Lo que entra al prompt sigue en `app/context/preprocessing.py` |
| ¿Cómo se protege la PII? | `app/ingestion/pii/` (seudónimos consistentes, HMAC, ids opacos `ref-…`, generalización) | Presidio: una sola configuración en `app/services/guardrails.py` (canario, lista de tecnologías) |
| ¿Cómo se quitan los clientes del texto y se enlaza una propuesta? | `app/ingestion/references.py`, `app/ingestion/pii/clients.py` | El directorio sale del histórico del catálogo; informe: `client_directory` y `budget_links` |
| ¿Cómo se borra a una persona? | `python -m app.ingestion.forget --name … --operator …` | Pasar todas las variantes (nombre, email); se niega si no ve todas las fuentes afectadas (`--missing-ok`); deja auditoría con el HMAC, no el nombre |
| ¿Dónde se guarda? | Postgres 16 + pgvector (`estimator-postgres`, puerto 5433), Alembic en `alembic/`, repositorios `Protocol` en `app/persistence/` | Tablas `ingestion_jobs`, `pseudonym_mappings`, `forget_audit_log` |
| ¿De dónde sale el corpus? | `scripts/seed_corpus.py` → `data/corpus/` (`manifest.json`, `retrieval_golden.yaml`, `seeded_people.yaml`) | Semilla 6, determinista; calibrado con PROMISE |
| ¿Quién es dueño del histórico? | `business_backend/` (`budget_documents`, export `GET /api/internal/budgets`) | `projects` se deriva de `signed`/`actual` |
| ¿Está todo en pie? | `python scripts/preflight_s06.py` | Falla si Presidio no detecta un nombre, si el catálogo no valida o si faltan tablas |
| ¿CAG o RAG? | `python -m app.ingestion.architecture` | Perfil `ESTIMADOR_MEDIDO` con los números de `CAG_LIMITS.md` |

## Números de referencia (corpus sintético, semilla 6)

| | |
|---|---|
| Corpus | 150 proyectos · 225 presupuestos JSON · 155 transcripciones · 30 DOCX · 10 PDF · 3 XLSX · 14 sectores + 2 sin cobertura |
| Presupuestos tras limpiar | 185 válidos · 12 cuarentena · 26 descartados · 2 versiones superadas |
| Documentos | 185 de presupuestos · 1.226 turnos de transcripción · 150 secciones de propuestas |
| PII seudonimizada (presupuestos) | personas 67 docs · email 6 · teléfono 4 · DNI 4 · código de cliente 4 |
| Presidio en español | 0 de 94 nombres de tecnología tachados (18 sin la lista de excepciones) |
| Fugas comprobadas en la salida | 0 hablantes, 0 emails, 0 `BUDGET-`, 0 códigos de cliente originales |

La API exige `Authorization: Bearer $INGESTION_SERVICE_TOKEN` (32+ caracteres; sin él responde 503).
El backend lo envía con `ESTIMATOR_INGESTION_TOKEN`.

## Comandos

```bash
docker compose up -d estimator-postgres && uv run alembic upgrade head
uv run python scripts/preflight_s06.py
uv run python scripts/seed_corpus.py            # regenera el corpus
uv run python -m app.ingestion.run historical_budgets   # síncrono, imprime el informe
uv run pytest -m "presidio or postgres"         # usan estimador_test, nunca la BBDD de desarrollo
```

## Pendiente y límites conocidos

- **Licitaciones reales (PLACSP):** hay una muestra local de 200 (octubre de 2026), fuera de git, que
  se regenera con los pasos de [`LICENSE_NOTES.md`](../data/corpus/public_tenders/LICENSE_NOTES.md#regenerar-la-muestra).
  La fuente sigue en `review`: faltan el aviso legal propio de la PLACSP, el parser de ingesta (solo existe
  el conversor del script) y una selección menos sesgada.
- **Sal obligatoria:** la ingesta con Postgres exige `PSEUDONYM_HASH_SALT` propia (`openssl rand -hex 32`). Si la tabla
  tenía correspondencias con la sal de demo, hay que olvidarlas o vaciarla y reingerir. Los JSONL que una versión
  anterior publicó con `--in-memory` en la carpeta canónica no tienen correspondencias: borrar la carpeta y reingerir.
- **Olvido y reaparición:** el seudónimo es determinista; tras olvidar, otra ejecución con la
  misma sal reasigna el mismo seudónimo (aceptado, ADR 0007).
- **Proyectos derivados obsoletos** en el backend no se borran (demo).
- **Salida truncada del tier `developer`** (30 % de turnos): frente aparte, no es de datos.
- **Sesión 7:** troceado, embeddings en pgvector, golden de recuperación ya generado
  (`retrieval_golden.yaml`), coste real de RAG y pliegos como RAG.
