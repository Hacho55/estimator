"""Cliente que pide al estimador lanzar una ingesta y consultar su estado.

Cumple el papel del cliente que dispara la ingesta en la referencia: el backend avisa
y el estimador trabaja. Uso: ``python -m business_backend.ingestion_client run historical_budgets``.
"""

from __future__ import annotations

import json
import sys

import httpx

from business_backend.config import get_business_settings


class IngestionServiceError(Exception):
    """El estimador respondió con un error no previsto o no respondió."""


class UnknownSource(IngestionServiceError):
    """La fuente no existe en el catálogo (404)."""


class NotIncluded(IngestionServiceError):
    """La fuente existe pero el catálogo no la incluye (400)."""


class JobNotFound(IngestionServiceError):
    """El job no existe (404)."""


def _request(method: str, path: str, *, not_found: type[IngestionServiceError], transport: httpx.BaseTransport | None, **kwargs) -> dict:
    settings = get_business_settings()
    base = settings.ESTIMATOR_URL.rstrip("/")
    headers = {"Authorization": f"Bearer {settings.ESTIMATOR_INGESTION_TOKEN.get_secret_value()}"}
    try:
        with httpx.Client(base_url=base, timeout=30, transport=transport) as client:
            response = client.request(method, path, headers=headers, **kwargs)
    except httpx.HTTPError as exc:
        raise IngestionServiceError(f"No se pudo hablar con el estimador: {exc}") from exc
    if response.status_code in (401, 503):
        raise IngestionServiceError(f"El estimador rechazó la llamada ({response.status_code}): revisa ESTIMATOR_INGESTION_TOKEN.")
    if response.status_code == 404:
        raise not_found(response.text)
    if response.status_code == 400:
        raise NotIncluded(response.text)
    if response.status_code >= 300:
        raise IngestionServiceError(f"El estimador respondió {response.status_code}: {response.text[:200]}")
    return response.json()


def trigger_ingestion(source_name: str, *, transport: httpx.BaseTransport | None = None) -> dict:
    """``POST /api/v2/ingestion/runs``: devuelve el job creado."""
    return _request("POST", "/api/v2/ingestion/runs", not_found=UnknownSource, transport=transport, json={"source_name": source_name})


def job_status(job_id: str, *, transport: httpx.BaseTransport | None = None) -> dict:
    """``GET /api/v2/ingestion/jobs/{id}``: estado del job."""
    return _request("GET", f"/api/v2/ingestion/jobs/{job_id}", not_found=JobNotFound, transport=transport)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    try:
        if len(args) == 2 and args[0] == "run":
            result = trigger_ingestion(args[1])
        elif len(args) == 2 and args[0] == "status":
            result = job_status(args[1])
        else:
            print("Uso: python -m business_backend.ingestion_client (run <fuente> | status <job_id>)", file=sys.stderr)
            return 2
    except IngestionServiceError as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
