"""Las comprobaciones de ``scripts/preflight_s08.py`` que no necesitan red ni BBDD."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("preflight_s08", ROOT / "scripts" / "preflight_s08.py")
pf = importlib.util.module_from_spec(spec)
sys.modules["preflight_s08"] = pf
spec.loader.exec_module(pf)


def _block(number: int, rows: int = 5, snippet: str = "texto corto") -> str:
    head = f"[{number}] Ángulo · «consulta» · search_time_ms=10"
    row = f"    chunk_id=1 distance=0.1234 chunk_type=project {snippet}"
    return "\n".join([head, *[row] * rows]) + "\n"


def _output(**override) -> str:
    return "\n".join(_block(n, **(override if n == 3 else {})) for n in range(1, 6))


def test_a_complete_output_passes():
    assert pf.output(_output()) == "5 consultas, 25 resultados"


def test_a_block_with_four_rows_fails():
    with pytest.raises(ValueError, match=r"\[3\] tiene 4 filas"):
        pf.output(_output(rows=4))


def test_a_long_snippet_fails_but_the_ellipsis_is_allowed():
    with pytest.raises(ValueError, match="fragmento"):
        pf.output(_output(snippet="x" * 130))
    assert pf.output(_output(snippet="x" * 120 + "…"))


def _services(**postgres):
    base = {"image": "pgvector/pgvector:pg16", "healthcheck": {"test": ["CMD-SHELL", "pg_isready"]}}
    return {
        "estimator-postgres": {**base, **postgres},
        "ai_service": {
            "depends_on": {"estimator-postgres": {"condition": "service_healthy"}},
            "environment": {"DATABASE_URL": "postgresql+asyncpg://u:p@estimator-postgres/db"},
        },
    }


def test_compose_requires_a_non_empty_healthcheck():
    assert "healthcheck" in pf.compose(_services())
    for broken in ({"healthcheck": {}}, {"healthcheck": {"test": []}}, {"healthcheck": None}):
        with pytest.raises(ValueError, match="healthcheck"):
            pf.compose(_services(**broken))
