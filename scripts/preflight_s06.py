"""Preflight de la sesión 6: ¿está el entorno listo para ingerir? Sale con código 1 si algo falla.

Uso: uv run python scripts/preflight_s06.py [--api-url http://127.0.0.1:8000]
"""

from __future__ import annotations

import argparse
import importlib
import sys
from collections.abc import Callable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

PACKAGES = ["pandas", "pandera", "sqlalchemy", "alembic", "presidio_analyzer", "spacy", "faker", "openpyxl"]
TABLES = ["ingestion_jobs", "pseudonym_mappings", "forget_audit_log", "alembic_version"]


def check_python() -> str:
    if sys.version_info < (3, 11):  # noqa: UP036 (se comprueba el intérprete real)
        raise RuntimeError(f"Python {sys.version_info.major}.{sys.version_info.minor} < 3.11")
    return f"Python {sys.version_info.major}.{sys.version_info.minor}"


def check_packages() -> str:
    missing = []
    for name in PACKAGES:
        try:
            importlib.import_module(name)
        except ImportError:
            missing.append(name)
    if missing:
        raise RuntimeError(f"faltan paquetes: {', '.join(missing)} (uv sync)")
    return ", ".join(PACKAGES)


def check_presidio() -> str:
    import spacy.util

    from app.config import get_settings

    model = get_settings().PRESIDIO_SPACY_MODEL
    if not spacy.util.is_package(model):
        raise RuntimeError(f"modelo spaCy {model} no instalado (uv sync)")
    from app.services.guardrails import redact_pii

    redacted, _entities, engine = redact_pii("Laura Fernández revisó el presupuesto")
    if engine != "presidio" or "Laura" in redacted or "Fernández" in redacted:
        raise RuntimeError(f"redact_pii no tachó el nombre (motor={engine}, salida={redacted!r})")
    return f"{model}; motor {engine}"


def check_catalog() -> str:
    from app.config import get_settings

    try:
        from app.ingestion.catalog import load_catalog
    except ImportError as exc:
        raise RuntimeError(f"app.ingestion.catalog.load_catalog aún no existe ({exc})") from exc
    catalog = load_catalog(get_settings().CATALOG_PATH)
    sources = getattr(catalog, "sources", None)
    return f"{get_settings().CATALOG_PATH}" + (f" ({len(sources)} fuentes)" if sources is not None else "")


def check_salt() -> str:
    from app.ingestion.pii.hashing import require_private_salt

    require_private_salt()
    return "PSEUDONYM_HASH_SALT propia"


def check_postgres() -> str:
    from sqlalchemy import inspect

    from app.persistence.database import get_engine

    try:
        names = set(inspect(get_engine()).get_table_names())
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Postgres no responde: {type(exc).__name__} (docker compose up -d estimator-postgres)") from exc
    missing = [t for t in TABLES if t not in names]
    if missing:
        raise RuntimeError(f"faltan tablas {missing} (uv run alembic upgrade head)")
    return ", ".join(TABLES)


def check_health(api_url: str) -> str:
    import httpx

    body = httpx.get(f"{api_url.rstrip('/')}/health", timeout=10).json()
    engine = body.get("pii", {}).get("engine")
    if engine != "presidio":
        raise RuntimeError(f"/health pii.engine = {engine!r}")
    return f"{api_url} pii.engine = presidio"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default="", help="Si se pasa, comprueba GET /health")
    args = parser.parse_args()

    checks: list[tuple[str, Callable[[], str]]] = [
        ("Python >= 3.11", check_python),
        ("Paquetes clave", check_packages),
        ("Presidio + es_core_news_md", check_presidio),
        ("Catálogo válido", check_catalog),
        ("Sal de seudónimos", check_salt),
        ("Postgres y migraciones", check_postgres),
    ]
    if args.api_url:
        checks.append(("API /health", lambda: check_health(args.api_url)))

    failed = 0
    for label, fn in checks:
        try:
            print(f"✓ {label}: {fn()}")
        except Exception as exc:  # noqa: BLE001
            failed += 1
            print(f"✗ {label}: {exc}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
