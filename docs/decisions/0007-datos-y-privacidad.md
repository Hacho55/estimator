# 0007 · Datos del corpus: catálogo, limpieza y privacidad

**Estado:** aceptada (sesión 6). Detalle en `docs/plan-session-6.md`, fases 2–6.

## Contexto

Antes de vectorizar, el corpus tiene que poder defenderse: de dónde viene cada dato, con qué
autoridad, si es correcto y si expone a alguien. La auditoría encontró el mismo proyecto con
175 h en el CAG y 480/505 h en el backend, tarifas sin fecha, PII en texto libre y un Presidio
que no detectaba nombres en español.

## Decisión

1. **Catálogo como código** (`data/catalog/catalog.yaml`, modelos en `app/schemas/ingestion.py`).
   Cada fuente declara capa (`cag`, `rag`, `eval`, `runtime`, `none`), autoridad, cobertura,
   calidad en cuatro dimensiones (no se promedian), sensibilidad y decisión con motivo. Una fuente
   `eval` nunca llega al corpus. La API y el orquestador comprueban la decisión.
2. **Fuente de verdad del histórico:** presupuestos JSON (corpus sintético calibrado con PROMISE)
   que guarda y exporta el backend de negocio. `examples.py` queda como semilla de demostración
   del CAG. Licitaciones reales de PLACSP como fuente aparte, en revisión de licencia.
3. **Autoridad por registro:** `draft`, `proposal`, `signed`, `actual`. "Quedarse con el último"
   solo vale entre versiones de la misma autoridad.
4. **Validación en dos niveles:** Pydantic estricto por registro (forma y reglas internas) y
   Pandera sobre la vista plana para lo que solo se ve entre filas (unicidad, atípicos, cobertura,
   duplicados entre fuentes). Política reparar / cuarentena / descartar como dato
   (`app/ingestion/cleaning/policy.py`); la cuarentena se guarda. Ambas solo offline.
5. **Privacidad:**
   - **Minimizar** campos estructurados identificativos (cliente, contacto, margen, condiciones de
     pago, notas internas): no entran en el `Document`.
   - **Seudonimizar** el texto libre con Presidio (`es_core_news_md`) y seudónimos consistentes.
   - **Tabla de correspondencias con HMAC** (`HMAC-SHA256(sal, original)`): no guarda el dato
     personal; guarda tipo, hash, seudónimo y fuentes donde aparece. El seudónimo se deriva del
     propio HMAC (determinista, sin colisiones por azar).
   - **Ids citables opacos** (`ref-` + hash con sal) en lugar de `BUDGET-…` o `p-108`.
   - **Generalizar** el perfil de cliente y comprobar que ninguna combinación sector + año + tamaño
     apunta a un único proyecto (k ≥ 2).
   - **Derecho al olvido** ejecutable: `python -m app.ingestion.forget`, con log de auditoría.

- **Reaparición tras el olvido.** El seudónimo se deriva del HMAC, así que si la persona vuelve a
  aparecer en otro proceso con la misma sal recibe el mismo seudónimo. Se acepta: sus documentos
  anteriores ya se borraron y el seudónimo no identifica a nadie. Dentro de un mismo proceso,
  `Pseudonymizer.retire()` fuerza uno nuevo. Si se exige desvinculación total, se rota la sal
  (y se reindexa).
- **Una sola configuración de Presidio.** La ingesta usa `guardrails.presidio_analyzer()` y la
  misma lista de excepciones (`is_tech_term`). Si Presidio está degradado, la ingesta **falla**
  en vez de seudonimizar solo con regex: un corpus con nombres reales no puede pasar en silencio.

- **Garantías del olvido** (revisión posterior). Solo entra en el corpus canónico lo que se puede olvidar: la ingesta
  persistente exige una sal propia (32+ caracteres, no la del repositorio) y el modo en memoria escribe en una carpeta
  de demo. Ingesta y olvido se excluyen con un bloqueo de corpus, y el olvido se niega si no ve las instantáneas de
  todas las fuentes afectadas. El bloqueo es local (`flock`): con varias máquinas haría falta uno en Postgres. La sal no
  se versiona en la tabla: rotarla con procesos en marcha mezclaría generaciones; se rota con todo parado y reingestando. La cobertura del olvido se acredita por el nombre
  `<fuente>.jsonl`, sin huella: protege de errores de operación, no de alguien que sustituya instantáneas a propósito.
- **Búsqueda por subcadena al purgar.** Se mantiene: puede borrar de más una página de la misma fuente (se recupera
  reingiriendo), pero exigir límites de palabra podría dejar atrás un seudónimo pegado a otra palabra.

- **Clientes en la prosa** (sesión 7). Minimizar el campo no bastaba: propuestas y reuniones citaban la razón social, y
  Presidio no cubre organizaciones ni ve bien nombres en mayúsculas (cuatro autónomos seguían en claro). El directorio
  sale del histórico, en memoria; se completa con la forma jurídica y con la filiación de una persona detectada. Empresas
  y organismos pasan a `<CLIENTE>` sin mapear; los autónomos son personas. Sin histórico legible la ingesta **falla** (la del propio histórico no: rechaza el fichero ilegible y sigue, con el directorio de los demás).
  Las etiquetas salen del histórico validado en ese momento: conviene ingerirlo antes que las propuestas.
  Límite: un cliente potencial sin presupuesto, sin forma jurídica y sin persona delante no se detecta.
- **Un presupuesto, un id opaco.** Citar `BUDGET-…` desde otra fuente da el mismo `ref-…` que su `Document`; no es dato
  personal y ya no ocupa la tabla. Las filas `BUDGET_ID` anteriores quedan sin uso.

## Alternativas descartadas

- **Tabla reversible con el original cifrado:** no hace falta revertir para olvidar; guardar el
  hash reduce lo que se puede filtrar. Rotar la sal es un "olvidar todo" de emergencia.
- **Tokens genéricos (`<PERSONA>`) en el corpus:** degradan el retrieval; se reservan para el
  camino online.
- **Solo Pandera o solo Pydantic:** los registros son anidados y hay reglas entre filas.

## Consecuencias

Nuevas dependencias offline (pandas, Pandera, Faker, SQLAlchemy, Alembic, psycopg). La sal es un
secreto (`PSEUDONYM_HASH_SALT`). La ingesta tarda más y no afecta a la latencia de consulta.

## Revisar cuando

Haya datos reales de clientes (DPIA y base legal), o el corpus pase a decenas de fuentes
(plataforma de catalogación en lugar de YAML).
