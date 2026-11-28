"""Errores de la API de ingesta (``/api/v2/ingestion``)."""

from __future__ import annotations

from app.schemas.estimation import ErrorResponse


class IngestionErrorResponse(ErrorResponse):
    """``ErrorResponse`` más la decisión del catálogo cuando la fuente no se incluye."""

    decision: str | None = None
    decision_reason: str | None = None
