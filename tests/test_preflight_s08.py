"""Las comprobaciones de ``scripts/preflight_s08.py`` que no necesitan red ni BBDD."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest
import yaml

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


PROFILE = (
    "postgres -c shared_buffers=512MB -c effective_cache_size=1536MB -c work_mem=64MB "
    "-c maintenance_work_mem=512MB -c max_parallel_maintenance_workers=2"
)


def _services(**postgres):
    base = {"image": "pgvector/pgvector:0.8.7-pg16", "healthcheck": {"test": ["CMD-SHELL", "pg_isready"]}, "shm_size": "1gb", "command": PROFILE}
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


def test_the_pgvector_version_is_pinned_and_the_same_in_ci():
    with pytest.raises(ValueError, match="imagen inesperada"):
        pf.compose(_services(image="pgvector/pgvector:pg16"))
    local = yaml.safe_load((pf.ROOT / "docker-compose.yml").read_text(encoding="utf-8"))
    ci = yaml.safe_load((pf.ROOT / ".github/workflows/ci.yml").read_text(encoding="utf-8"))
    assert ci["jobs"]["postgres"]["services"]["postgres"]["image"] == local["services"]["estimator-postgres"]["image"]


def test_compose_requires_the_measured_postgres_profile():
    assert "perfil del directo" in pf.compose()  # El docker-compose.yml del repositorio.
    with pytest.raises(ValueError, match="shm_size"):
        pf.compose(_services(shm_size=None))
    with pytest.raises(ValueError, match="work_mem=64MB"):
        pf.compose(_services(command=PROFILE.replace("work_mem=64MB", "work_mem=4MB")))
    with pytest.raises(ValueError, match="shared_buffers=512MB"):
        pf.compose(_services(command="postgres"))
