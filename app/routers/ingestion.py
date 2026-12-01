"""API v2 de ingesta: dispara una ingesta offline y consulta su estado.

``POST /ingestion/runs`` devuelve 202 con el job y trabaja en segundo plano con su propia
sesión de BBDD. La consulta online (``/sessions``) no espera ni ejecuta esto (ADR 0006).
"""

from __future__ import annotations

import hmac
import uuid
from collections.abc import Callable

import structlog
from fastapi import APIRouter, BackgroundTasks, Depends, Header
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session

from app.config import get_settings
from app.ingestion.catalog import get_catalog
from app.ingestion.loaders import LoaderError, loader_for
from app.ingestion.orchestrator import run_ingestion
from app.ingestion.parsers import default_registry
from app.persistence.database import get_session, get_session_factory
from app.persistence.repositories import JobRow, JobsRepository, SqlJobsRepository, SqlMappingStore
from app.schemas.ingestion import DataCatalog, IngestionJob, IngestionRunRequest
from app.schemas.ingestion_api import IngestionErrorResponse

log = structlog.get_logger(__name__)

MIN_TOKEN_CHARS = 32


class IngestionAuthError(Exception):
    """401/503 con cuerpo ``{"error": ...}`` (lo traduce el manejador de ``app.main``)."""

    def __init__(self, status_code: int, error: str) -> None:
        super().__init__(error)
        self.status_code = status_code
        self.error = error


def require_service_token(
    authorization: str | None = Header(default=None, description="`Bearer <INGESTION_SERVICE_TOKEN>`: el token de servicio de `.env`."),
) -> None:
    """Token de servicio del backend de negocio. Sin token configurado la API está deshabilitada (503)."""
    expected = get_settings().INGESTION_SERVICE_TOKEN.get_secret_value()
    if len(expected) < MIN_TOKEN_CHARS:
        raise IngestionAuthError(503, "ingestion_disabled")
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(token.encode(), expected.encode()):
        raise IngestionAuthError(401, "unauthorized")


router = APIRouter(prefix="/ingestion", tags=["ingestion"], dependencies=[Depends(require_service_token)])

JobRunner = Callable[[uuid.UUID, str], None]


def get_catalog_dependency() -> DataCatalog:
    return get_catalog()


def get_jobs_repository(session: Session = Depends(get_session)) -> JobsRepository:
    return SqlJobsRepository(session)


def _run_job(job_id: uuid.UUID, source_name: str) -> None:
    catalog = get_catalog()
    source = catalog.find(source_name)
    with get_session_factory()() as session:
        jobs = SqlJobsRepository(session)
        if source is None:
            jobs.mark_failed(job_id, "unknown_source")
            return
        try:
            loader = loader_for(source)
        except LoaderError as exc:
            jobs.mark_failed(job_id, exc.code)
            return
        run_ingestion(
            source_name, catalog=catalog, loader=loader, registry=default_registry(),
            jobs=jobs, mapping_store=SqlMappingStore(session), job_id=job_id,
        )


def _mark_worker_error(job_id: uuid.UUID) -> None:
    """Sesión nueva (la anterior pudo quedar rota): rollback y, si el job sigue abierto, ``worker_error``."""
    with get_session_factory()() as session:
        session.rollback()
        jobs = SqlJobsRepository(session)
        current = jobs.get(job_id)
        if current is not None and current.status in ("pending", "running"):
            jobs.mark_failed(job_id, "worker_error")


def run_job_with_own_session(job_id: uuid.UUID, source_name: str) -> None:
    """Tarea de fondo: abre su propia sesión (la de la petición ya se cerró). Nunca propaga: el fallo queda en el job.

    ``run_ingestion`` ya deja el job fallido con su código; cualquier otra excepción (catálogo, loader,
    BBDD caída a mitad) lo marca ``worker_error`` para que no se quede en ``pending``/``running``.
    """
    try:
        _run_job(job_id, source_name)
    except Exception as exc:  # noqa: BLE001
        log.error("ingestion_job_failed", job_id=str(job_id), source_name=source_name, error_type=type(exc).__name__)
        try:
            _mark_worker_error(job_id)
        except Exception as inner:  # noqa: BLE001 - sin BBDD no hay dónde anotarlo.
            log.error("ingestion_job_unmarked", job_id=str(job_id), error_type=type(inner).__name__)


def get_job_runner() -> JobRunner:
    return run_job_with_own_session


def _to_job(row: JobRow) -> IngestionJob:
    return IngestionJob(
        job_id=str(row.job_id),
        source_name=row.source_name,
        status=row.status,
        documents_count=row.documents_count,
        quarantined_count=row.quarantined_count,
        discarded_count=row.discarded_count,
        error_code=row.error_code,
        started_at=row.started_at,
        finished_at=row.finished_at,
    )


@router.post(
    "/runs",
    operation_id="start_ingestion_run",
    status_code=202,
    summary="Lanzar una ingesta (gratis)",
    description=(
        "Limpia y seudonimiza una fuente del catálogo (`source_name`, por ejemplo `historical_budgets`) en segundo plano "
        "y responde enseguida con 202 y un `job_id`. El avance se consulta en `GET /ingestion/jobs/{job_id}`. "
        "404 si la fuente no está en el catálogo; 400 si el catálogo no la incluye, con el motivo "
        "(`decision`, `decision_reason`). Pide el token de servicio."
    ),
    response_model=IngestionJob,
    responses={400: {"model": IngestionErrorResponse}, 404: {"model": IngestionErrorResponse}},
)
def start_ingestion_run(
    request: IngestionRunRequest,
    background: BackgroundTasks,
    catalog: DataCatalog = Depends(get_catalog_dependency),
    jobs: JobsRepository = Depends(get_jobs_repository),
    runner: JobRunner = Depends(get_job_runner),
):
    source = catalog.find(request.source_name)
    if source is None:
        body = IngestionErrorResponse(error="unknown_source", detail=f"La fuente '{request.source_name}' no está en el catálogo.")
        return JSONResponse(status_code=404, content=body.model_dump(exclude_none=True))
    if source.decision != "include":  # Puerta 2: el orquestador repite la comprobación (puerta 1).
        body = IngestionErrorResponse(
            error="source_not_included",
            detail=f"La fuente '{source.name}' no está incluida en el catálogo.",
            decision=source.decision,
            decision_reason=source.decision_reason,
        )
        return JSONResponse(status_code=400, content=body.model_dump(exclude_none=True))
    row = jobs.create(source.name)
    background.add_task(runner, row.job_id, source.name)
    return _to_job(row)


@router.get(
    "/jobs/{job_id}",
    operation_id="get_ingestion_job",
    summary="Ver el estado de una ingesta (gratis)",
    description=(
        "`status` vale `pending`, `running`, `completed` o `failed`. Al terminar trae los recuentos (`documents_count`, "
        "`quarantined_count`, `discarded_count`) o, si falló, `error_code`. 404 si el `job_id` no existe. "
        "Pide el token de servicio."
    ),
    response_model=IngestionJob,
    responses={404: {"model": IngestionErrorResponse}},
)
def get_ingestion_job(job_id: str, jobs: JobsRepository = Depends(get_jobs_repository)):
    try:
        parsed = uuid.UUID(job_id)
    except ValueError:
        parsed = None
    row = jobs.get(parsed) if parsed else None
    if row is None:
        body = IngestionErrorResponse(error="job_not_found", detail="No existe ese job de ingesta.")
        return JSONResponse(status_code=404, content=body.model_dump(exclude_none=True))
    return _to_job(row)
