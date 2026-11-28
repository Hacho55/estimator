"""Inspector de hechos: mide las fuentes, no opina. Nunca escribe en el catálogo."""

from __future__ import annotations

import importlib
from datetime import datetime
from pathlib import Path
from typing import Any

from app.config import get_settings
from app.ingestion.catalog import load_catalog
from app.schemas.ingestion import CatalogSource

ROOT = Path(__file__).resolve().parents[2]
_LIST_ATTRS = {"app.context.examples": "ESTIMATION_EXAMPLES"}


def _resolve(location: str, data_root: Path) -> Path | None:
    """Busca primero bajo la raíz del corpus y después bajo la raíz del repo."""
    for base in (data_root, ROOT):
        candidate = base / location
        if candidate.exists():
            return candidate
    return None


def _inspect_filesystem(source: CatalogSource, data_root: Path) -> dict[str, Any]:
    path = _resolve(source.location, data_root)
    if path is None:
        return {"estado": "no existe todavía", "ruta": source.location}
    files = [path] if path.is_file() else [p for p in path.rglob("*") if p.is_file()]
    latest = max((p.stat().st_mtime for p in files), default=None)
    return {
        "estado": "ok",
        "file_count": len(files),
        "total_size_mb": round(sum(p.stat().st_size for p in files) / 1_000_000, 3),
        "latest_modified": datetime.fromtimestamp(latest).date().isoformat() if latest else None,
        "formats_detected": sorted({p.suffix.lstrip(".").lower() or "sin extensión" for p in files}),
    }


def _inspect_python(source: CatalogSource) -> dict[str, Any]:
    try:
        module = importlib.import_module(source.location)
    except ImportError as exc:
        return {"estado": "no importable", "motivo": str(exc)}
    attr = _LIST_ATTRS.get(source.location)
    value = getattr(module, attr, None) if attr else None
    if isinstance(value, list):
        return {"estado": "ok", "records": len(value), "atributo": attr}
    return {"estado": "ok", "records": None, "motivo": "el módulo no expone una lista conocida"}


def inspect_source(source: CatalogSource, data_root: Path | None = None) -> dict[str, Any]:
    root = data_root or Path(get_settings().INGESTION_DATA_ROOT)
    if source.kind == "filesystem":
        return _inspect_filesystem(source, root)
    if source.kind == "python_module":
        return _inspect_python(source)
    if source.kind == "http":
        return {"estado": "no inspeccionable", "motivo": "requiere el servicio HTTP en marcha; no se llama desde el inspector"}
    return {"estado": "no inspeccionable", "motivo": "fuente en tiempo de ejecución; se declara a mano"}


def render_table(rows: list[tuple[str, dict[str, Any]]]) -> str:
    out = [f"{'fuente':<28} {'estado':<20} hechos", "-" * 90]
    for name, facts in rows:
        detail = ", ".join(f"{k}={v}" for k, v in facts.items() if k != "estado")
        out.append(f"{name:<28} {facts['estado']:<20} {detail}")
    return "\n".join(out)


def main() -> int:
    catalog = load_catalog(get_settings().CATALOG_PATH)
    print(render_table([(s.name, inspect_source(s)) for s in catalog.sources]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
