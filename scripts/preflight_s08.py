"""Comprueba que los siete entregables de la sesión 8 están en pie. Sin red, sin llamar al modelo y sin escribir."""

from __future__ import annotations

import re
import sys
from collections.abc import Callable
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import yaml  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402

from app.config import DatabaseSettings, sync_database_url  # noqa: E402

MIGRATION = ROOT / "alembic/versions/0003_vector_store.py"
HEAD = "0005"
# Perfil de desarrollo del directo, medido en docs/tuning-pgvector.md.
POSTGRES_SETTINGS = {
    "shared_buffers": "512MB", "effective_cache_size": "1536MB", "work_mem": "64MB",
    "maintenance_work_mem": "512MB", "max_parallel_maintenance_workers": "2",
}
JUSTIFICATIONS = ("Por qué dos tablas", "Por qué `metadata` en JSONB", "Por qué `cosine_distance`", "Por qué un índice HNSW `halfvec`")


def compose(services: dict | None = None) -> str:
    if services is None:
        services = yaml.safe_load((ROOT / "docker-compose.yml").read_text(encoding="utf-8"))["services"]
    postgres, ai = services["estimator-postgres"], services["ai_service"]
    if not re.fullmatch(r"pgvector/pgvector:\d+\.\d+\.\d+-pg16", postgres["image"]):  # Con versión: `pg16` a secas se mueve.
        raise ValueError(f"imagen inesperada: {postgres['image']}")
    if not (postgres.get("healthcheck") or {}).get("test"):
        raise ValueError("estimator-postgres no tiene healthcheck.test")
    if ai["depends_on"]["estimator-postgres"]["condition"] != "service_healthy":
        raise ValueError("ai_service no espera a que Postgres esté sano")
    if "postgresql+asyncpg://" not in ai["environment"]["DATABASE_URL"]:
        raise ValueError("ai_service no usa asyncpg")
    if str(postgres.get("shm_size", "")).lower() != "1gb":
        raise ValueError("estimator-postgres sin shm_size: 1gb (la construcción en paralelo del HNSW falla)")
    flags = dict(re.findall(r"-c\s+(\w+)=(\S+)", str(postgres.get("command", ""))))
    wrong = [f"{name}={value}" for name, value in POSTGRES_SETTINGS.items() if flags.get(name) != value]
    if wrong:
        raise ValueError(f"faltan en el command de estimator-postgres: {', '.join(wrong)}")
    return "estimator-postgres (pgvector:pg16, healthcheck, perfil del directo) y ai_service (asyncpg, service_healthy)"


def migration() -> str:
    source = MIGRATION.read_text(encoding="utf-8")
    missing = [name for name in ('"documents"', '"chunks"', "CREATE EXTENSION IF NOT EXISTS vector", "ondelete=\"CASCADE\"") if name not in source]
    if missing:
        raise ValueError(f"falta en 0003: {', '.join(missing)}")
    if re.search(r"hnsw|ivfflat", source, re.IGNORECASE):
        raise ValueError("0003 crea un índice vectorial: lo hace el directo")
    return f"{MIGRATION.name}: extensión, dos tablas e índices no vectoriales"


def routes() -> str:
    from app.main import app

    paths = app.openapi()["paths"]
    wanted = {"/embeddings/ingest": "ingest_embeddings", "/search": "search_chunks"}
    for path, operation in wanted.items():
        if paths.get(path, {}).get("post", {}).get("operationId") != operation:
            raise ValueError(f"falta POST {path} ({operation})")
    return ", ".join(f"POST {path}" for path in wanted)


def script() -> str:
    for path in ("query_examples.py", "scripts/query_examples.py"):
        if not (ROOT / path).is_file():
            raise FileNotFoundError(path)
    return "query_examples.py (raíz) → scripts/query_examples.py"


RESULT = re.compile(r"^\s+chunk_id=\d+ distance=\d\.\d{4} chunk_type=\w+ (?P<snippet>.*)$")
ROWS_PER_QUERY, SNIPPET_MAX = 5, 120


def output(content: str | None = None) -> str:
    if content is None:
        content = (ROOT / "output_examples.txt").read_text(encoding="utf-8")
    blocks: list[list[str]] = []
    for line in content.splitlines():
        if re.match(r"^\[\d+\] ", line):
            blocks.append([])
        elif blocks and line.strip():
            blocks[-1].append(line)
    if len(blocks) < 5:
        raise ValueError(f"{len(blocks)} consultas: vuelve a generarlo")
    for number, rows in enumerate(blocks, start=1):
        valid = [RESULT.match(row) for row in rows]
        if len(rows) != ROWS_PER_QUERY or not all(valid):
            raise ValueError(f"la consulta [{number}] tiene {len(rows)} filas ({sum(bool(v) for v in valid)} válidas): se esperan {ROWS_PER_QUERY}")
        for match in valid:
            snippet = match["snippet"]
            if len(snippet) > SNIPPET_MAX + (1 if snippet.endswith("…") else 0):
                raise ValueError(f"la consulta [{number}] tiene un fragmento de {len(snippet)} caracteres (máximo {SNIPPET_MAX} más «…»)")
    return f"{len(blocks)} consultas, {len(blocks) * ROWS_PER_QUERY} resultados"


def readme() -> str:
    text_ = (ROOT / "README.md").read_text(encoding="utf-8")
    missing = [title for title in JUSTIFICATIONS if title not in text_]
    if missing:
        raise ValueError(f"faltan en el README: {', '.join(missing)}")
    return "las cuatro justificaciones"


def database() -> str:
    engine = create_engine(sync_database_url(DatabaseSettings().DATABASE_URL))
    try:
        with engine.connect() as conn:
            head = conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one()
            documents = conn.execute(text("SELECT count(*) FROM documents")).scalar_one()
            chunks = conn.execute(text("SELECT count(*) FROM chunks WHERE embedding IS NOT NULL")).scalar_one()
    finally:
        engine.dispose()
    if head != HEAD:
        raise ValueError(f"migración {head}: alembic upgrade head")
    return f"migración {head}, {documents} documentos, {chunks} chunks con vector"


INDEX_DEFINITION = text(
    "SELECT o.opcname, c.reloptions, i.indisvalid FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid "
    "JOIN pg_opclass o ON o.oid = i.indclass[0] WHERE c.relname = :name"
)


def explain_ranking(conn) -> str:  # noqa: ANN001 - Connection síncrona de SQLAlchemy
    """Plan de ``ranking_statement`` con el sequential scan desactivado (solo en esa transacción, que se deshace)."""
    from sqlalchemy.dialects import postgresql

    from app.persistence.models import VECTOR_DIMENSIONS
    from app.persistence.vector_store import ranking_statement

    statement = ranking_statement([0.01] * VECTOR_DIMENSIONS, 5).compile(dialect=postgresql.dialect(), compile_kwargs={"literal_binds": True})
    with conn.begin() as transaction:
        conn.execute(text("SET LOCAL enable_seqscan = off"))
        plan = "\n".join(row[0] for row in conn.execute(text(f"EXPLAIN {statement}")))
        transaction.rollback()
    return plan


def index() -> str:
    from app.persistence.vector_store import HNSW_INDEX

    engine = create_engine(sync_database_url(DatabaseSettings().DATABASE_URL))
    try:
        with engine.connect() as conn:
            plan = explain_ranking(conn)  # Primero: abre y deshace su propia transacción.
            row = conn.execute(INDEX_DEFINITION, {"name": HNSW_INDEX}).first()
            if row is None:
                raise ValueError(f"no existe {HNSW_INDEX}: alembic upgrade head")
            size = conn.execute(text("SELECT pg_size_pretty(pg_relation_size(CAST(:name AS regclass)))"), {"name": HNSW_INDEX}).scalar_one()
    finally:
        engine.dispose()
    opclass, options, valid = row
    if opclass != "halfvec_cosine_ops" or sorted(options or []) != ["ef_construction=200", "m=16"] or not valid:
        raise ValueError(f"{HNSW_INDEX}: {opclass}, {options}, válido={valid}; se espera halfvec_cosine_ops, m=16, ef_construction=200")
    if f"Index Scan using {HNSW_INDEX}" not in plan:
        raise ValueError(f"ranking_statement no usa {HNSW_INDEX} con enable_seqscan=off:\n{plan}")
    return f"{HNSW_INDEX} (halfvec_cosine_ops, m=16, ef_construction=200, {size}); ranking_statement lo usa"


CHECKS: dict[str, Callable[[], str]] = {
    "1 · Compose": compose,
    "2 · Migración": migration,
    "3-4 · Endpoints": routes,
    "5 · Script": script,
    "6 · Salida": output,
    "7 · README": readme,
    "Postgres": database,
    "Índice HNSW": index,
}


def main() -> int:
    failed = 0
    for name, check in CHECKS.items():
        try:
            print(f"✓ {name}: {check()}")
        except Exception as exc:  # noqa: BLE001 - se informa y se sigue
            failed += 1
            print(f"✗ {name}: {type(exc).__name__}: {exc}", file=sys.stderr)
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
