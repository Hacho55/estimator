# Colección de Postman

El flujo de la [guía de uso](../guia-uso.md) en 35 peticiones. Importa `estimador-cag.postman_collection.json` (Postman → Import). No hace falta crear un entorno.
El nombre de cada carpeta o petición dice si es gratis o de pago. Las estimaciones y búsquedas se leen mejor en la pestaña **Visualize**.

| Carpeta | Qué enseña | Necesita |
|---|---|---|
| 1 Arranque y prompt | Qué recibe el modelo | Servidor en el 8000 |
| 2 Estimar | Totales por código, caché, fuera de alcance | `LITELLM_API_KEY` |
| 3 Memoria | Hechos, adjuntos, herencia y archivo. En orden | `LITELLM_API_KEY` |
| 4 Perfiles (opcional) | El perfil sale del JWT. En orden | Backend de negocio |
| 5 Ingesta protegida | Qué no puede entrar en el índice | Postgres y token de ingesta |
| 6 Búsqueda | Distancias con consultas fáciles y difíciles | Índice lleno (paso 9 de la guía) |
| 7 Estimar con histórico | Ficha, precedentes, citas y cuándo no estima | Índice lleno y `LITELLM_API_KEY` |

Con **Run collection**, elige carpetas: entera, llama al modelo de pago.

## Carpeta 5: token y documento

Añade el token si tu `.env` no lo tiene y reinicia el servidor:

```bash
grep -q '^INGESTION_SERVICE_TOKEN=' .env || echo "INGESTION_SERVICE_TOKEN=$(openssl rand -hex 32)" >> .env
```

Pega su valor en la variable `ingestion_token` de la colección. No lo guardes en el repositorio ni en un espacio compartido.

La petición 5.4 envía un documento del corpus tal cual. Créalo y elígelo en Body (regenéralo tras cada ingesta; bórralo al acabar, porque el olvido no revisa esta copia):

```bash
jq -c 'select(.metadata.authority=="actual")' data/ingestion/documents/historical_budgets.jsonl | head -1 | jq '{source_path: .id, document_type: "historical_budget", content: .}' > data/ingestion/postman_ingest.json
```

## Carpeta 4: backend de negocio

Solo la primera vez, si tu `.env` no los tiene:

```bash
echo "AI_SERVICE_SECRET=$(openssl rand -hex 32)" >> .env
echo "BUSINESS_INTERNAL_TOKEN=$(openssl rand -hex 32)" >> .env
```

Arranca cada uno en una terminal:

```bash
uv run uvicorn business_backend.main:app --port 8100
AUTH_MODE=jwt uv run uvicorn app.main:app
```

Con `AUTH_MODE=jwt`, las carpetas 3 y 6 también necesitan el token: lanza antes 4.1 y repítela cada 15 minutos.

En 3.5 y 5.4 Postman puede pedirte elegir el archivo otra vez: las rutas son relativas a su carpeta de trabajo.
