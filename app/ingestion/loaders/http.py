"""Loader HTTP: exportación paginada de presupuestos del backend de negocio.

``GET {BUSINESS_BACKEND_URL}/api/internal/budgets`` con el token de servicio. Cada documento
exportado se entrega como un JSON crudo (``document``), igual que si viniera de disco.
"""

from __future__ import annotations

import json
from collections.abc import Iterator

import httpx

from app.config import get_settings
from app.ingestion.loaders.base import Blob, LoaderError
from app.schemas.ingestion import CatalogSource

PAGE_SIZE = 100
MAX_PAGES = 1000  # Corta una paginación que no termina.


class HttpBudgetLoader:
    def __init__(self, *, base_url: str | None = None, token: str | None = None, transport: httpx.BaseTransport | None = None) -> None:
        settings = get_settings()
        self._base = (base_url if base_url is not None else settings.BUSINESS_BACKEND_URL).rstrip("/")
        self._token = token if token is not None else settings.BUSINESS_BACKEND_TOKEN.get_secret_value()
        self._transport = transport

    def load(self, source: CatalogSource) -> Iterator[Blob]:
        if not self._base:
            raise LoaderError("backend_not_configured", "BUSINESS_BACKEND_URL no está configurada")
        offset: int | None = 0
        pages = 0
        with httpx.Client(base_url=self._base, timeout=30, transport=self._transport) as client:
            while offset is not None:
                pages += 1
                if pages > MAX_PAGES:
                    raise LoaderError("pagination_runaway", "la exportación no termina de paginar")
                try:
                    response = client.get(
                        "/api/internal/budgets",
                        params={"limit": PAGE_SIZE, "offset": offset},
                        headers={"Authorization": f"Bearer {self._token}"},
                    )
                    response.raise_for_status()
                    payload = response.json()
                except (httpx.HTTPError, ValueError) as exc:
                    raise LoaderError("backend_unavailable", f"el backend de negocio no respondió bien: {type(exc).__name__}") from exc
                documents = payload.get("documents") if isinstance(payload, dict) else None
                if not isinstance(documents, list):
                    raise LoaderError("backend_bad_shape", "la exportación del backend tiene una forma inesperada")
                for item in documents:
                    document = item.get("document") if isinstance(item, dict) else None
                    if not isinstance(document, dict):
                        raise LoaderError("backend_bad_shape", "un elemento de la exportación no trae un documento válido")
                    name = f"{item.get('budget_id', 'desconocido')}-v{item.get('version', 1)}.json"
                    yield Blob(path=name, data=json.dumps(document, ensure_ascii=False).encode("utf-8"))
                next_offset = payload.get("next_offset")
                if next_offset is None:
                    offset = None
                elif isinstance(next_offset, int) and not isinstance(next_offset, bool) and next_offset > offset:
                    offset = next_offset
                else:  # Un cursor que no avanza (o ilegible) no es el final: es una exportación rota.
                    raise LoaderError("pagination_stalled", "la exportación no avanza de página")
