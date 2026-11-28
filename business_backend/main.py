"""API del backend de negocio.

- ``GET /api/users``: usuarios de demostración (para el selector del front).
- ``POST /api/auth/demo-login``: JWT con el tier del usuario, firmado para el estimador.
- ``PATCH /api/me/tier``: el usuario cambia su perfil (un developer puede pedir la
  vista ejecutiva); devuelve un token nuevo. El tier cambia aquí, no en el cuerpo de
  la petición al estimador.
- ``POST /api/internal/similar_projects``: proyectos cerrados parecidos y sus métricas
  reales. Solo con el token de servicio del estimador.

- ``GET /api/internal/budgets``: exportación de los presupuestos históricos crudos para la
  ingesta. Interno, de servicio a servicio, con el token de servicio: devuelve el contenido
  sin limpiar (incluidos cliente y margen) y nunca debe exponerse a usuarios ni al front.
- ``POST /api/internal/budgets/import``: carga de presupuestos desde disco, solo desarrollo
  (``BUSINESS_ALLOW_IMPORT=true``) y solo bajo ``data/corpus``.

Autenticación de demostración: no hay contraseñas. La real queda fuera de alcance.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from pathlib import Path
from typing import Literal

from fastapi import Depends, FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

from business_backend import db, rules
from business_backend.auth import issue_user_token, require_internal_token, user_from_token
from business_backend.config import get_business_settings

Tier = Literal["developer", "pm", "executive"]


@asynccontextmanager
async def lifespan(_app: FastAPI):
    settings = get_business_settings()
    db.init_db(settings.BUSINESS_DB_PATH)
    budgets_dir = settings.BUSINESS_BUDGETS_DIR
    if budgets_dir and Path(budgets_dir).exists():
        db.load_budget_documents(settings.BUSINESS_DB_PATH, budgets_dir)
        db.sync_projects_from_budgets(settings.BUSINESS_DB_PATH)
    yield


app = FastAPI(title="Backend de negocio (demo)", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origin_regex=r"http://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_methods=["GET", "POST", "PATCH", "OPTIONS"],
    allow_headers=["content-type", "authorization"],
)


class User(BaseModel):
    id: str
    name: str
    tier: Tier


class LoginRequest(BaseModel):
    user_id: str


class TokenResponse(BaseModel):
    token: str
    expires_at: int
    user: User


class TierChange(BaseModel):
    tier: Tier


class SimilarProjectsRequest(BaseModel):
    technologies: list[str] = Field(default_factory=list, max_length=30)
    scope_summary: str = Field(min_length=3, max_length=2000)
    team_size: int | None = Field(default=None, ge=1, le=50)


class ImportRequest(BaseModel):
    path: str = Field(min_length=1, max_length=1000)


def _path() -> str:
    return get_business_settings().BUSINESS_DB_PATH


def _token_for(row) -> TokenResponse:
    token, expires = issue_user_token(row["id"], row["tier"])
    return TokenResponse(token=token, expires_at=expires, user=User(**dict(row)))


@app.get("/api/users", response_model=list[User])
def list_users() -> list[User]:
    return [User(**dict(row)) for row in db.list_users(_path())]


@app.post("/api/auth/demo-login", response_model=TokenResponse)
def demo_login(request: LoginRequest) -> TokenResponse:
    row = db.get_user(_path(), request.user_id)
    if row is None:
        raise HTTPException(status_code=404, detail="Usuario desconocido.")
    return _token_for(row)


@app.patch("/api/me/tier", response_model=TokenResponse)
def change_tier(change: TierChange, user_id: str = Depends(user_from_token)) -> TokenResponse:
    row = db.set_tier(_path(), user_id, change.tier)
    if row is None:
        raise HTTPException(status_code=404, detail="Usuario desconocido.")
    return _token_for(row)


@app.post("/api/internal/similar_projects", dependencies=[Depends(require_internal_token)])
def similar_projects(request: SimilarProjectsRequest) -> dict:
    projects = rules.find_similar(
        db.completed_projects(_path()),
        technologies=request.technologies,
        scope_summary=request.scope_summary,
        team_size=request.team_size,
    )
    return {"projects": projects}


@app.get("/api/internal/budgets", dependencies=[Depends(require_internal_token)])
def export_budgets(
    since: str | None = Query(default=None, description="ISO 8601 con zona horaria; solo lo cargado desde entonces. 400 si no es válida."),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
) -> dict:
    """Exportación para la ingesta: documentos crudos, sin limpiar. Solo servicio a servicio."""
    since_utc = None
    if since is not None:
        try:
            since_utc = db.parse_since(since)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail="since debe ser una fecha ISO 8601 con zona horaria (p. ej. 2025-01-01T00:00:00Z).") from exc
    total, documents = db.list_budget_documents(_path(), since=since_utc, limit=limit, offset=offset)
    next_offset = offset + len(documents)
    return {
        "documents": documents,
        "total": total,
        "limit": limit,
        "offset": offset,
        "next_offset": next_offset if next_offset < total else None,
    }


@app.post("/api/internal/budgets/import", dependencies=[Depends(require_internal_token)])
def import_budgets(request: ImportRequest) -> dict:
    """Solo desarrollo: carga JSON desde ``data/corpus`` y rederiva los proyectos."""
    settings = get_business_settings()
    if not settings.BUSINESS_ALLOW_IMPORT:
        raise HTTPException(status_code=403, detail="La importación está desactivada.")
    target = Path(request.path).resolve()
    if not target.is_relative_to(Path(settings.BUSINESS_CORPUS_ROOT).resolve()) or not target.exists():
        raise HTTPException(status_code=400, detail="La ruta debe existir dentro de data/corpus.")
    loaded = db.load_budget_documents(settings.BUSINESS_DB_PATH, target, allowed_root=Path(settings.BUSINESS_CORPUS_ROOT))
    return {**loaded, **db.sync_projects_from_budgets(settings.BUSINESS_DB_PATH)}
