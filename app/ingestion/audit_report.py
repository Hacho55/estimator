"""Informe de auditoría generado desde el catálogo: nunca se edita a mano."""

from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

from app.config import get_settings
from app.ingestion.catalog import load_catalog
from app.schemas.ingestion import CatalogSource, DataCatalog

REPORT_PATH = Path(__file__).resolve().parents[2] / "docs" / "data-audit.md"
_TITLES = {"include": "Incluidas", "review": "En revisión", "exclude": "Excluidas"}


def _min_quality(s: CatalogSource) -> int:
    q = s.quality
    return min(q.completeness, q.consistency, q.actuality, q.reliability)


def _coverage(s: CatalogSource) -> str:
    if not s.coverage:
        return "—"
    return f"{len(s.coverage)} sectores" if len(s.coverage) > 4 else ", ".join(s.coverage)


def _table(sources: list[CatalogSource], with_reason: bool) -> list[str]:
    head = "| Fuente | Capa | Formato | Dueño | Cobertura | Calidad mín. | RAG-ready |"
    sep = "|---|---|---|---|---|---:|:-:|"
    if with_reason:
        head += " Motivo |"
        sep += "---|"
    lines = [head, sep]
    for s in sources:
        row = (
            f"| `{s.name}` | {s.layer} | {s.format} | {s.owner_business} | {_coverage(s)} "
            f"| {_min_quality(s)} | {'✓' if s.quality.rag_ready else '✗'} |"
        )
        if with_reason:
            row += f" {s.decision_reason or '—'} |"
        lines.append(row)
    return lines


def render_audit_report(catalog: DataCatalog) -> str:
    decisions = Counter(s.decision for s in catalog.sources)
    layers = Counter(s.layer for s in catalog.sources)
    lines = [
        "# Auditoría de datos",
        "",
        "<!-- Generado por `python -m app.ingestion.audit_report --write`. No editar a mano. -->",
        "",
        f"Catálogo v{catalog.version}, auditado el {catalog.last_audited}.",
        "",
        f"**{len(catalog.sources)} fuentes.** "
        f"Por decisión: {', '.join(f'{k} {v}' for k, v in sorted(decisions.items()))}. "
        f"Por capa: {', '.join(f'{k} {v}' for k, v in sorted(layers.items()))}.",
        "",
    ]
    for decision, title in _TITLES.items():
        group = [s for s in catalog.sources if s.decision == decision]
        lines += [f"## {title} ({len(group)})", ""]
        lines += _table(group, with_reason=decision != "include") if group else ["Ninguna."]
        lines.append("")
    lines += ["## Incluidas con problemas de refresco", ""]
    issues = [s for s in catalog.included_sources() if s.refresh.observed_note]
    if issues:
        lines += [f"- `{s.name}` (declarado: {s.refresh.declared}): {s.refresh.observed_note}" for s in issues]
    else:
        lines.append("Ninguna.")
    return "\n".join(lines) + "\n"


def main() -> int:
    text = render_audit_report(load_catalog(get_settings().CATALOG_PATH))
    if "--write" in sys.argv[1:]:
        REPORT_PATH.write_text(text, encoding="utf-8")
        print(f"Escrito {REPORT_PATH}")
    else:
        print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
