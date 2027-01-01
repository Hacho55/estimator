"""Punto de entrada. Conecta las piezas y no contiene lógica de estimación."""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app.attachments.upload_limit import UploadSizeLimit
from app.config import APP_VERSION, get_settings
from app.errors import ServiceError
from app.observability import flush_langfuse, setup_observability
from app.privacy.detector import pii_engine_status, warm_up_pii
from app.routers import estimations, ingestion, rag_estimation, sessions, vector_search
from app.schemas.estimation import ErrorResponse

VERSION = APP_VERSION


@asynccontextmanager
async def lifespan(_app: FastAPI):
    warm_up_pii()  # Carga spaCy y pasa el canario al arrancar, no en el primer turno.
    yield
    flush_langfuse()  # Observabilidad: manda las trazas pendientes al cerrar.


API_DESCRIPTION = """
Recibe la transcripción de una reunión y devuelve una estimación de software: tareas, horas, coste, equipo,
plazo, supuestos y riesgos. Las tarifas y cinco ejemplos fijos van en cada llamada al modelo, y los totales
los calcula el código, no el modelo.

**Por dónde empezar**

1. `POST /estimate/preview`: mira el prompt que recibiría el modelo, sin pagar.
2. `POST /estimate`: estima una reunión en un solo turno.
3. `POST /sessions` y `POST /sessions/{session_id}/estimate`: ajusta la estimación conversando; la sesión
   recuerda los hechos del proyecto.
4. `POST /search`: busca proyectos pasados parecidos en el histórico indexado.

**Coste.** Las rutas marcadas *(pago)* llaman al modelo; el resto es gratis.

**Autenticación.** Con `AUTH_MODE=off` no hace falta nada. Con `AUTH_MODE=jwt`, las sesiones y la búsqueda
piden `Authorization: Bearer <JWT>` emitido por el backend de negocio, que también decide el perfil
(`developer`, `pm` o `executive`). La ingesta y la indexación piden el token de servicio
(`Authorization: Bearer <INGESTION_SERVICE_TOKEN>`).

**Errores.** Salvo donde se indique, con la forma `{"error": "<código>", "detail": "<explicación>"}`.
"""

OPENAPI_TAGS = [
    {"name": "estimations", "description": "Estimar una reunión en un solo turno y ver el prompt sin pagar."},
    {"name": "sessions", "description": "Conversar sobre un proyecto: varios turnos con memoria de hechos, perfil y revisión."},
    {"name": "ingestion", "description": "Limpiar y seudonimizar el histórico en segundo plano. Piden el token de servicio."},
    {"name": "vector-search", "description": "Indexar el corpus limpio en Postgres (pgvector) y buscar proyectos parecidos."},
    {"name": "system", "description": "Estado del servicio."},
]

app = FastAPI(
    title="Estimador CAG",
    description=API_DESCRIPTION,
    version=VERSION,
    lifespan=lifespan,
    openapi_tags=OPENAPI_TAGS,
)
setup_observability(app)  # Observabilidad: logs JSON y cabecera x-request-id.
# Sesión 5 · adjuntos: corta el multipart mientras llega, antes del spool a disco.
# Va antes que CORS para que el 413 también lleve sus cabeceras.
app.add_middleware(UploadSizeLimit)
# Sesión 3 · front: Next puede caer en otro puerto si el 3000 está ocupado.
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["content-type", "authorization"],
)
app.include_router(estimations.router)
app.include_router(rag_estimation.router)
app.include_router(sessions.router)
app.include_router(ingestion.router)
app.include_router(vector_search.router)


@app.exception_handler(ServiceError)
async def handle_service_error(_request, exc: ServiceError) -> JSONResponse:
    body = ErrorResponse(error=exc.code, detail=exc.message)
    return JSONResponse(status_code=exc.status_code, content=body.model_dump())


@app.exception_handler(ingestion.IngestionAuthError)
async def handle_ingestion_auth(_request, exc: ingestion.IngestionAuthError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"error": exc.error})


@app.exception_handler(RequestValidationError)
async def handle_validation_error(_request, exc: RequestValidationError) -> JSONResponse:
    """Misma forma ErrorResponse que el resto de 422 del estimador."""
    parts: list[str] = []
    for err in exc.errors():
        loc = ".".join(str(part) for part in err.get("loc", ()) if part != "body")
        msg = err.get("msg", "inválido")
        parts.append(f"{loc}: {msg}" if loc else str(msg))
    detail = "; ".join(parts) or "Datos de entrada inválidos."
    body = ErrorResponse(error="validation_error", detail=detail)
    return JSONResponse(status_code=422, content=body.model_dump())


@app.get(
    "/health",
    operation_id="health",
    tags=["system"],
    summary="Estado del servicio (gratis)",
    description=(
        "`status` vale `healthy`, o `degraded` si el detector de nombres (Presidio) no cargó y solo actúan los patrones. "
        "También devuelve el modelo configurado (`model`) y el motor de datos personales (`pii.engine`)."
    ),
)
async def health() -> dict:
    pii = pii_engine_status()
    status = "degraded" if pii["status"] == "degraded" else "healthy"
    return {"status": status, "version": VERSION, "model": get_settings().LLM_MODEL, "pii": pii}
