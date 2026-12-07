"""La base de pruebas, aislada: se crea si falta, toma el esquema de las migraciones y solo ella recibe escrituras.

La base de desarrollo solo se lee (para copiar los chunks reales y sus vectores) y con la sesión en solo lectura. Toda
conexión del motor de pruebas comprueba al abrirse que ``current_database()`` es exactamente la pedida (``*_bench`` o
``*_bench_test``, nunca la de la app). La copia de los chunks reales no se queda en la base de pruebas: se borra al terminar
cada corrida (``purge_real``), fuera del alcance del olvido.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import re
import subprocess
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
from sqlalchemy import Engine, Select, create_engine, event, insert, select, text
from sqlalchemy.engine import URL, Connection, make_url

from app.config import DatabaseSettings, sync_database_url
from app.persistence.models import VECTOR_DIMENSIONS, VectorChunk, VectorDocument
from app.persistence.vector_store import ranking_statement

ROOT = Path(__file__).resolve().parents[2]
BENCH_NAME = re.compile(r"^[a-z][a-z0-9_]*_(bench|bench_test)$")
SYNTHETIC_DOCUMENT_TYPE = "synthetic_test"
SYNTHETIC_CHUNK_TYPE = "synthetic"
INSERT_BATCH = 1000
SERVER_SETTINGS = ("shared_buffers", "effective_cache_size", "work_mem", "maintenance_work_mem", "max_parallel_maintenance_workers")
MAX_IDENTIFIER_BYTES = 63  # NAMEDATALEN - 1: Postgres trunca en silencio los nombres más largos.
# Bloqueo consultivo de sesión de una corrida entera (migrar → cargar → experimentos): dos corridas no comparten la base.
BENCH_LOCK_KEY = 8_100_000_000_000_101
# Perfiles de servidor conocidos (``--server-profile``): lo que tiene que dar ``SHOW`` para que la etiqueta sea cierta.
SERVER_PROFILES: dict[str, dict[str, str]] = {
    "defaults": {"shared_buffers": "128MB"},
    "directo": {"shared_buffers": "512MB", "effective_cache_size": "1536MB", "work_mem": "64MB", "maintenance_work_mem": "512MB",
                "max_parallel_maintenance_workers": "2"},
}


class NotBenchDatabase(RuntimeError):
    """Se intentó escribir en una base que no es de pruebas."""


class BenchBusy(RuntimeError):
    """Otra corrida tiene tomada la base de pruebas."""


class ProfileMismatch(ValueError):
    """La etiqueta de ``--server-profile`` no coincide con los ajustes del servidor."""


def check_bench_name(name: str | None) -> str:
    """Solo valen nombres ``*_bench`` o ``*_bench_test`` (minúsculas, dígitos y ``_``) de hasta 63 bytes: nunca la base de
    desarrollo ni la de tests, y nunca uno que Postgres truncaría (acabaría siendo otra base)."""
    if not name or not BENCH_NAME.match(name):
        raise NotBenchDatabase(f"escritura rechazada: {name!r} no es una base de pruebas (*_bench o *_bench_test)")
    if len(name.encode("utf-8")) > MAX_IDENTIFIER_BYTES:
        raise NotBenchDatabase(f"escritura rechazada: {name!r} pasa de {MAX_IDENTIFIER_BYTES} bytes y Postgres lo truncaría")
    return name


def check_server_profile(label: str, settings: dict[str, str]) -> bool:
    """¿La etiqueta es la de un perfil conocido y el servidor la cumple? Una etiqueta conocida que no coincide se rechaza
    (``ProfileMismatch``); una desconocida se admite y queda como no validada (``False``)."""
    expected = SERVER_PROFILES.get(label)
    if expected is None:
        return False
    wrong = {name: settings.get(name) for name, value in expected.items() if settings.get(name) != value}
    if wrong:
        raise ProfileMismatch(f"--server-profile {label} no es lo que tiene el servidor: espera {expected}, hay {wrong}")
    return True


# --- URLs y creación ------------------------------------------------------------------------------------------------


def source_url() -> URL:
    """La base de la app (``DATABASE_URL``), en síncrono. Solo se lee."""
    return make_url(sync_database_url(DatabaseSettings().DATABASE_URL))


def bench_url(name: str, base: URL | None = None) -> URL:
    """Misma instancia de Postgres que la app, otra base: nunca la de ``DATABASE_URL``, aunque se llame ``*_bench``."""
    base = base or source_url()
    check_bench_name(name)
    if name == base.database:
        raise NotBenchDatabase(f"escritura rechazada: {name!r} es la base de la app (DATABASE_URL)")
    return base.set(database=name)


def verify_database(engine: Engine, expected: str) -> None:
    """``current_database()`` tiene que ser exactamente ``expected`` antes de migrar o escribir (un alias o un nombre
    truncado llevarían a otra base)."""
    with engine.connect() as conn:
        actual = conn.execute(text("SELECT current_database()")).scalar_one()
    if actual != expected:
        raise NotBenchDatabase(f"escritura rechazada: la conexión abrió {actual!r} y se pidió {expected!r}")
    check_bench_name(actual)


def _admin(url: URL) -> Engine:
    return create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT", hide_parameters=True)


def database_exists(url: URL) -> bool:
    name = check_bench_name(url.database)
    admin = _admin(url)
    try:
        with admin.connect() as conn:
            return conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": name}).first() is not None
    finally:
        admin.dispose()


def ensure_database(url: URL) -> bool:
    """Crea la base de pruebas si falta (``CREATE DATABASE`` exige autocommit). Devuelve si la creó."""
    name = check_bench_name(url.database)
    if database_exists(url):
        return False
    admin = _admin(url)
    try:
        with admin.connect() as conn:
            conn.execute(text(f'CREATE DATABASE "{name}"'))  # El nombre ya pasó la expresión regular y el límite de 63 bytes.
            return True
    finally:
        admin.dispose()


def has_vector_tables(engine: Engine) -> bool:
    with engine.connect() as conn:
        return conn.execute(text("SELECT to_regclass('documents') IS NOT NULL AND to_regclass('chunks') IS NOT NULL")).scalar_one()


def migrate(url: URL) -> None:
    """Esquema de la base de pruebas con las migraciones del proyecto: ``alembic/env.py`` toma la URL de ``DATABASE_URL``.

    Antes de Alembic, una conexión comprueba que la base abierta es exactamente la pedida."""
    from alembic.config import Config

    from alembic import command

    check_bench_name(url.database)
    probe = bench_engine(url)
    try:
        verify_database(probe, url.database)
    finally:
        probe.dispose()
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
    try:
        config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("script_location", str(ROOT / "alembic"))
        command.upgrade(config, "head")
    finally:
        if previous is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = previous


def bench_engine(url: URL) -> Engine:
    """Motor de la base de pruebas: cada conexión nueva comprueba que ``current_database()`` es exactamente la pedida."""
    expected = check_bench_name(url.database)
    engine = create_engine(url, hide_parameters=True, pool_pre_ping=True)

    @event.listens_for(engine, "connect")
    def _guard(dbapi_connection, _record) -> None:  # noqa: ANN001
        with dbapi_connection.cursor() as cursor:
            cursor.execute("SELECT current_database()")
            actual = cursor.fetchone()[0]
        if actual != expected:
            raise NotBenchDatabase(f"escritura rechazada: la conexión abrió {actual!r} y se pidió {expected!r}")
        check_bench_name(actual)

    return engine


@contextmanager
def run_lock(engine: Engine) -> Iterator[None]:
    """Bloqueo consultivo de sesión durante toda la corrida, en una conexión propia. Si otra corrida lo tiene, falla enseguida
    (``BenchBusy``) en vez de esperar. Cerrar la conexión lo libera aunque el ``unlock`` falle."""
    conn = engine.connect()
    try:
        require_bench(conn)
        taken = conn.execute(text("SELECT pg_try_advisory_lock(:k)"), {"k": BENCH_LOCK_KEY}).scalar_one()
        conn.commit()
        if not taken:
            raise BenchBusy(f"otra corrida de tune_pgvector está usando {engine.url.database}: espera a que termine")
        try:
            yield
        finally:
            conn.rollback()
            conn.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": BENCH_LOCK_KEY})
            conn.commit()
    finally:
        conn.close()


def server_settings(engine: Engine) -> dict[str, str]:
    with engine.connect() as conn:
        return {name: conn.execute(text(f"SHOW {name}")).scalar_one() for name in SERVER_SETTINGS}


def require_bench(conn: Connection) -> None:
    check_bench_name(conn.execute(text("SELECT current_database()")).scalar_one())


def source_engine(url: URL) -> Engine:
    """Motor de lectura de la base de la app: la sesión nace en solo lectura (``default_transaction_read_only``)."""
    if url.database and BENCH_NAME.match(url.database):
        raise NotBenchDatabase("la fuente de los chunks reales no puede ser una base de pruebas")
    return create_engine(url, hide_parameters=True, connect_args={"options": "-c default_transaction_read_only=on"})


# --- Carga -----------------------------------------------------------------------------------------------------------


def drop_vector_indexes(conn: Connection) -> list[str]:
    """Quita de ``chunks`` todo índice HNSW o IVFFlat. Solo en la base de pruebas."""
    require_bench(conn)
    names = conn.execute(
        text("SELECT indexname FROM pg_indexes WHERE tablename = 'chunks' AND (indexdef ILIKE '%USING hnsw%' OR indexdef ILIKE '%USING ivfflat%')")
    ).scalars().all()
    for name in names:
        conn.execute(text(f'DROP INDEX IF EXISTS "{name}"'))
    return list(names)


MANIFEST_TABLE = (
    "CREATE TABLE IF NOT EXISTS bench_manifest (id integer PRIMARY KEY CHECK (id = 1), manifest jsonb NOT NULL, "
    "loaded_at timestamptz NOT NULL DEFAULT now())"
)


def reset(engine: Engine) -> None:
    """Vacía ``documents`` y ``chunks`` de la base de pruebas, quita sus índices vectoriales y borra el manifiesto: hasta que
    una carga termine no hay corpus que reutilizar."""
    with engine.begin() as conn:
        require_bench(conn)
        drop_vector_indexes(conn)
        conn.execute(text(MANIFEST_TABLE))
        conn.execute(text("DELETE FROM bench_manifest"))
        conn.execute(text("TRUNCATE chunks, documents RESTART IDENTITY CASCADE"))


def read_manifest(engine: Engine) -> dict[str, Any] | None:
    """Qué carga terminó en la base de pruebas (``--reuse-corpus``), o ``None`` si no hay ninguna completa."""
    with engine.begin() as conn:
        require_bench(conn)
        conn.execute(text(MANIFEST_TABLE))
        return conn.execute(text("SELECT manifest FROM bench_manifest WHERE id = 1")).scalar_one_or_none()


def write_manifest(engine: Engine, manifest: dict[str, Any]) -> None:
    """Solo tras una carga completa: sin él, ``--reuse-corpus`` recarga."""
    with engine.begin() as conn:
        require_bench(conn)
        conn.execute(text(MANIFEST_TABLE))
        conn.execute(
            text("INSERT INTO bench_manifest (id, manifest) VALUES (1, CAST(:m AS jsonb)) "
                 "ON CONFLICT (id) DO UPDATE SET manifest = EXCLUDED.manifest, loaded_at = now()"),
            {"m": json.dumps(manifest, sort_keys=True)},
        )


def purge_real(engine: Engine) -> dict[str, int]:
    """Borra de la base de pruebas la copia de los chunks reales (todo documento que no es sintético; los chunks caen en
    cascada) y pasa ``VACUUM (ANALYZE)``: esa copia queda fuera del olvido y no puede quedarse aquí. Los sintéticos siguen."""
    with engine.begin() as conn:
        require_bench(conn)
        chunks = conn.execute(text(
            "SELECT count(*) FROM chunks c JOIN documents d ON d.id = c.document_id WHERE d.document_type <> :s"
        ), {"s": SYNTHETIC_DOCUMENT_TYPE}).scalar_one()
        documents = conn.execute(text("DELETE FROM documents WHERE document_type <> :s"), {"s": SYNTHETIC_DOCUMENT_TYPE}).rowcount
        left = conn.execute(text(
            "SELECT count(*) FROM chunks c LEFT JOIN documents d ON d.id = c.document_id WHERE d.id IS NULL OR d.document_type <> :s"
        ), {"s": SYNTHETIC_DOCUMENT_TYPE}).scalar_one()
        if left:
            raise RuntimeError(f"quedan {left} chunks no sintéticos tras borrar la copia real")
    with engine.connect() as conn:
        conn.execution_options(isolation_level="AUTOCOMMIT")
        require_bench(conn)
        conn.execute(text("VACUUM (ANALYZE) chunks"))
        conn.execute(text("VACUUM (ANALYZE) documents"))
    return {"documents": documents, "chunks": chunks}


def real_rows(engine: Engine) -> dict[str, int]:
    """Documentos y chunks no sintéticos en la base de pruebas (debe ser 0 fuera de una corrida con ``--real``)."""
    with engine.connect() as conn:
        require_bench(conn)
        documents = conn.execute(text("SELECT count(*) FROM documents WHERE document_type <> :s"), {"s": SYNTHETIC_DOCUMENT_TYPE}).scalar_one()
        chunks = conn.execute(text(
            "SELECT count(*) FROM chunks c JOIN documents d ON d.id = c.document_id WHERE d.document_type <> :s"
        ), {"s": SYNTHETIC_DOCUMENT_TYPE}).scalar_one()
    return {"documents": documents, "chunks": chunks}


@dataclass
class RealCorpus:
    documents: list[dict[str, Any]]
    chunks: list[dict[str, Any]]


READ_SNAPSHOT = "SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"


def read_real(engine: Engine) -> RealCorpus:
    """Documentos y chunks con vector de la base de la app, en una sola transacción ``REPEATABLE READ READ ONLY``: los dos
    ven la misma instantánea (una ingesta o un olvido a mitad no dejan chunks sin documento)."""
    with engine.connect() as conn, conn.begin():
        conn.execute(text(READ_SNAPSHOT))
        documents = [dict(row._mapping) for row in conn.execute(
            select(VectorDocument.id, VectorDocument.source_path, VectorDocument.document_type, VectorDocument.metadata_.label("metadata"))
            .order_by(VectorDocument.id)
        )]
        chunks = [dict(row._mapping) for row in conn.execute(
            select(VectorChunk.id, VectorChunk.document_id, VectorChunk.chunk_type, VectorChunk.content, VectorChunk.embedding,
                   VectorChunk.metadata_.label("metadata"))
            .where(VectorChunk.embedding.is_not(None))
            .order_by(VectorChunk.id)
        )]
    return RealCorpus(documents=documents, chunks=chunks)


def real_copy_fingerprint(corpus: RealCorpus) -> str:
    """Huella de la copia real (ids de documentos; ids, documento y bytes del vector de cada chunk): si cambia la base de la
    app, el manifiesto ya no vale (y los ids copiados podrían chocar con los de la parte sintética)."""
    digest = hashlib.sha256()
    digest.update(",".join(str(document["id"]) for document in sorted(corpus.documents, key=lambda item: item["id"])).encode())
    for chunk in sorted(corpus.chunks, key=lambda item: item["id"]):
        digest.update(f"{chunk['id']}:{chunk['document_id']}:".encode())
        digest.update(np.asarray(chunk["embedding"], dtype=np.float32).tobytes())
    return digest.hexdigest()


def insert_real(engine: Engine, corpus: RealCorpus, chunks: Sequence[dict[str, Any]]) -> None:
    """Copia documentos y los chunks dados, con sus ids, y deja las secuencias detrás del máximo."""
    with engine.begin() as conn:
        require_bench(conn)
        conn.execute(insert(VectorDocument.__table__), corpus.documents)
        for start in range(0, len(chunks), INSERT_BATCH):
            conn.execute(insert(VectorChunk.__table__), list(chunks[start : start + INSERT_BATCH]))
        for table in ("documents", "chunks"):
            conn.execute(text(f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), GREATEST((SELECT max(id) FROM {table}), 1))"))


def insert_synthetic_document(engine: Engine, seed: int, count: int) -> int:
    with engine.begin() as conn:
        require_bench(conn)
        return conn.execute(
            insert(VectorDocument.__table__).values(
                source_path=f"synthetic://bench/seed-{seed}", document_type=SYNTHETIC_DOCUMENT_TYPE,
                metadata={"synthetic": True, "seed": seed, "count": count},
            ).returning(VectorDocument.__table__.c.id)
        ).scalar_one()


def insert_synthetic_chunks(engine: Engine, document_id: int, rows: Sequence[tuple[int, str, np.ndarray]]) -> None:
    """Un lote de chunks sintéticos: (posición, texto, vector)."""
    with engine.begin() as conn:
        require_bench(conn)
        conn.execute(insert(VectorChunk.__table__), [
            {"document_id": document_id, "chunk_type": SYNTHETIC_CHUNK_TYPE, "content": content, "embedding": vector,
             "metadata": {"synthetic": True, "position": position}}
            for position, content, vector in rows
        ])


def signature(engine: Engine) -> dict[str, Any]:
    """Qué corpus hay cargado: chunks reales, sintéticos y la semilla y tamaño del documento sintético."""
    with engine.connect() as conn:
        require_bench(conn)
        counts = dict(conn.execute(text(
            "SELECT d.document_type = :s, count(*) FROM chunks c JOIN documents d ON d.id = c.document_id GROUP BY 1"
        ), {"s": SYNTHETIC_DOCUMENT_TYPE}).all())
        meta = conn.execute(text("SELECT metadata FROM documents WHERE document_type = :s"), {"s": SYNTHETIC_DOCUMENT_TYPE}).scalars().all()
    document = {"seed": meta[0].get("seed"), "count": meta[0].get("count")} if len(meta) == 1 else None
    return {"real": counts.get(False, 0), "synthetic": counts.get(True, 0), "synthetic_document": document}


def analyze(engine: Engine) -> None:
    with engine.connect() as conn:
        require_bench(conn)
        conn.execute(text("ANALYZE chunks"))
        conn.execute(text("ANALYZE documents"))
        conn.commit()


def composition(engine: Engine) -> dict[str, Any]:
    with engine.connect() as conn:
        by_type = conn.execute(text(
            "SELECT d.document_type, c.chunk_type, count(*) FROM chunks c JOIN documents d ON d.id = c.document_id GROUP BY 1, 2 ORDER BY 1, 2"
        )).all()
        table_bytes = conn.execute(text("SELECT pg_table_size('chunks')")).scalar_one()
    return {
        "chunks": sum(row[2] for row in by_type),
        "by_type": [{"document_type": row[0], "chunk_type": row[1], "chunks": row[2]} for row in by_type],
        "chunks_table_bytes": table_bytes,
    }


# --- Consultas: la de la API y sus variantes, lado a lado --------------------------------------------------------------

StatementBuilder = Callable[[Sequence[float], int], Select[Any]]


def cosine_statement(vector: Sequence[float], k: int) -> Select[Any]:
    """La consulta en ``vector`` (precisión completa): la de la API antes de la 0005 y la verdad exacta de las corridas.

    Es ``ranking_statement`` sin el cast a ``halfvec``."""
    distance = VectorChunk.embedding.cosine_distance(list(vector))
    return (
        select(
            VectorChunk.id, VectorChunk.document_id, VectorChunk.chunk_type, VectorChunk.content, VectorChunk.metadata_,
            distance.label("distance"),
        )
        .where(VectorChunk.embedding.is_not(None))
        .order_by(distance)
        .limit(k)
    )


def within_statement(vector: Sequence[float], cutoff: float) -> Select[Any]:
    """Todas las filas con distancia exacta (``vector``) ≤ ``cutoff``: el grupo empatado con el k-ésimo de la verdad."""
    distance = VectorChunk.embedding.cosine_distance(list(vector))
    return (
        select(VectorChunk.id, distance.label("distance"))
        .where(VectorChunk.embedding.is_not(None), distance <= float(cutoff))
        .order_by(distance, VectorChunk.id)
    )


def halfvec_statement(vector: Sequence[float], k: int) -> Select[Any]:
    """La consulta de la API, tal cual (``app.persistence.vector_store.ranking_statement``): ordena por
    ``embedding::halfvec(1536) <=> :q``, el cast del índice."""
    return ranking_statement(vector, k)


def l2_statement(vector: Sequence[float], k: int) -> Select[Any]:
    """El antipatrón (E7): la misma consulta con ``<->`` (L2) frente a un índice de coseno."""
    distance = VectorChunk.embedding.l2_distance(list(vector))
    return (
        select(
            VectorChunk.id, VectorChunk.document_id, VectorChunk.chunk_type, VectorChunk.content, VectorChunk.metadata_,
            distance.label("distance"),
        )
        .where(VectorChunk.embedding.is_not(None))
        .order_by(distance)
        .limit(k)
    )


def literal_sql(conn: Connection, statement: Select[Any]) -> str:
    """El SQL con los valores dentro, para ``EXPLAIN`` (el vector como literal, igual que lo vería el planificador)."""
    return str(statement.compile(dialect=conn.dialect, compile_kwargs={"literal_binds": True}))


# --- Ajustes por transacción (SET LOCAL) e índices -----------------------------------------------------------------------


def _positive_int(value: object, name: str, maximum: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= maximum:
        raise ValueError(f"{name} tiene que ser un entero entre 1 y {maximum}: {value!r}")
    return value


def set_ef_search(value: int) -> str:
    return f"SET LOCAL hnsw.ef_search = {_positive_int(value, 'ef_search', 1000)}"


FORCE_INDEX = "SET LOCAL enable_seqscan = off"
EXACT = "SET LOCAL enable_indexscan = off"
_MEMORY = re.compile(r"^\d{1,6}(kB|MB|GB)$")


def set_session(name: str, value: str | int) -> str:
    """``SET`` de sesión para la construcción (E5). Solo dos parámetros y valores con forma conocida."""
    if name == "maintenance_work_mem" and isinstance(value, str) and _MEMORY.match(value):
        return f"SET maintenance_work_mem = '{value}'"
    if name == "max_parallel_maintenance_workers" and isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 64:
        return f"SET max_parallel_maintenance_workers = {value}"
    raise ValueError(f"ajuste de construcción no admitido: {name}={value!r}")


@dataclass(frozen=True)
class IndexSpec:
    name: str
    kind: str = "vector"  # vector | halfvec
    m: int = 16
    ef_construction: int = 128

    def create_sql(self) -> str:
        if not re.fullmatch(r"bench_[a-z0-9_]+", self.name):
            raise ValueError(f"nombre de índice no admitido: {self.name}")
        m = _positive_int(self.m, "m", 100)
        efc = _positive_int(self.ef_construction, "ef_construction", 1000)
        if self.kind == "vector":
            column = "embedding vector_cosine_ops"
        elif self.kind == "halfvec":
            column = f"(embedding::halfvec({VECTOR_DIMENSIONS})) halfvec_cosine_ops"
        else:
            raise ValueError(f"tipo de índice desconocido: {self.kind}")
        return f"CREATE INDEX {self.name} ON chunks USING hnsw ({column}) WITH (m = {m}, ef_construction = {efc})"


@contextmanager
def notices(conn: Connection) -> Iterator[list[str]]:
    """Avisos de Postgres durante el bloque (p. ej. «hnsw graph no longer fits into maintenance_work_mem»)."""
    captured: list[str] = []
    raw = conn.connection.driver_connection

    def handler(diagnostic) -> None:  # noqa: ANN001
        captured.append(diagnostic.message_primary or "")

    raw.add_notice_handler(handler)
    try:
        yield captured
    finally:
        raw.remove_notice_handler(handler)


def build_index(engine: Engine, spec: IndexSpec, session_settings: Sequence[str] = ()) -> dict[str, Any]:
    """Construye el índice (tiempo de pared del ``CREATE INDEX``), corre ``ANALYZE`` y mide su tamaño."""
    with engine.connect() as conn:
        require_bench(conn)
        for statement in session_settings:
            conn.execute(text(statement))
        with notices(conn) as captured:
            started = time.perf_counter()
            conn.execute(text(spec.create_sql()))
            conn.commit()
            seconds = time.perf_counter() - started
        for statement in session_settings:
            conn.execute(text(f"RESET {statement.split()[1]}"))
        conn.execute(text("ANALYZE chunks"))
        conn.commit()
        size = conn.execute(text("SELECT pg_relation_size(CAST(:n AS regclass))"), {"n": spec.name}).scalar_one()
    return {"index": spec.name, "kind": spec.kind, "m": spec.m, "ef_construction": spec.ef_construction,
            "build_s": round(seconds, 3), "index_bytes": size, "notices": captured}


def drop_index(engine: Engine, name: str) -> None:
    if not re.fullmatch(r"bench_[a-z0-9_]+", name):
        raise ValueError(f"nombre de índice no admitido: {name}")
    with engine.begin() as conn:
        require_bench(conn)
        conn.execute(text(f"DROP INDEX IF EXISTS {name}"))


# --- Medición ------------------------------------------------------------------------------------------------------------


def ranked(conn: Connection, statement: Select[Any], settings: Sequence[str]) -> tuple[list[tuple[int, float]], float]:
    """Una consulta en su propia transacción, con sus ``SET LOCAL``. Devuelve (id, distancia) y el tiempo en ms (solo la consulta)."""
    with conn.begin():
        for setting in settings:
            conn.execute(text(setting))
        started = time.perf_counter()
        rows = conn.execute(statement).all()
        elapsed = (time.perf_counter() - started) * 1000
    return [(int(row.id), float(row.distance)) for row in rows], elapsed


def explain(conn: Connection, statement: Select[Any], settings: Sequence[str], *, analyze: bool = False) -> Any:
    """``EXPLAIN (FORMAT JSON)`` en una transacción con los mismos ``SET LOCAL``; con ``analyze``, también ``ANALYZE, BUFFERS``."""
    options = "ANALYZE, BUFFERS, FORMAT JSON" if analyze else "FORMAT JSON"
    with conn.begin():
        for setting in settings:
            conn.execute(text(setting))
        return conn.execute(text(f"EXPLAIN ({options}) {literal_sql(conn, statement)}")).scalar_one()


def index_scans(conn: Connection, name: str) -> int | None:
    """``idx_scan`` de un índice, con una instantánea nueva de las estadísticas."""
    with conn.begin():
        conn.execute(text("SELECT pg_stat_clear_snapshot()"))
        return conn.execute(text("SELECT idx_scan FROM pg_stat_user_indexes WHERE indexrelname = :n"), {"n": name}).scalar_one_or_none()


def flush_stats(conn: Connection) -> None:
    """PG ≥ 15 vuelca las estadísticas de la sesión con retraso: se fuerza para leer ``idx_scan`` enseguida."""
    with conn.begin():
        conn.execute(text("SELECT pg_stat_force_next_flush()"))


# --- Entorno ---------------------------------------------------------------------------------------------------------------


def _git(*args: str) -> str | None:
    try:
        done = subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, check=False, timeout=10)  # noqa: S603, S607
    except OSError:
        return None
    return done.stdout.strip() if done.returncode == 0 else None


def environment(engine: Engine) -> dict[str, Any]:
    with engine.connect() as conn:
        version = conn.execute(text("SELECT version()")).scalar_one()
        extension = conn.execute(text("SELECT extversion FROM pg_extension WHERE extname = 'vector'")).scalar_one_or_none()
        settings = {name: conn.execute(text(f"SHOW {name}")).scalar_one() for name in SERVER_SETTINGS}
        shared_buffers = conn.execute(text("SELECT pg_size_bytes(current_setting('shared_buffers'))")).scalar_one()
        database = conn.execute(text("SELECT current_database()")).scalar_one()
    status = _git("status", "--porcelain")
    return {
        "postgres_version": version,
        "pgvector_version": extension,
        "database": database,
        "server_settings": settings,
        "shared_buffers_bytes": shared_buffers,
        "git_commit": _git("rev-parse", "HEAD"),
        "git_dirty": None if status is None else bool(status),
        "platform": platform.platform(),
        "python": platform.python_version(),
        "cpu_count": os.cpu_count(),
    }
