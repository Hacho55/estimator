"""Catálogo de fuentes como código: carga, validación y resumen."""

from __future__ import annotations

import sys
from collections import Counter
from functools import lru_cache
from pathlib import Path

import yaml

from app.config import get_settings
from app.schemas.ingestion import DataCatalog


def load_catalog(path: str | Path) -> DataCatalog:
    """Lee el YAML y lo valida contra `DataCatalog`; un error de validación se propaga."""
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    return DataCatalog.model_validate(raw)


@lru_cache(maxsize=1)
def get_catalog() -> DataCatalog:
    return load_catalog(get_settings().CATALOG_PATH)


def summarize(catalog: DataCatalog) -> str:
    decisions = Counter(s.decision for s in catalog.sources)
    layers = Counter(s.layer for s in catalog.sources)
    lines = [
        f"Catálogo v{catalog.version} (auditado {catalog.last_audited}): {len(catalog.sources)} fuentes",
        "Decisiones: " + ", ".join(f"{k}={v}" for k, v in sorted(decisions.items())),
        "Capas: " + ", ".join(f"{k}={v}" for k, v in sorted(layers.items())),
    ]
    for s in catalog.sources:
        lines.append(f"  {s.name:<28} {s.layer:<8} {s.decision:<8} {s.format}")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    path = args[0] if args else get_settings().CATALOG_PATH
    print(summarize(load_catalog(path)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
