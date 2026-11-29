"""Caché local de vectores, fuera de git. Es **dato derivado** del corpus: entra en el derecho al olvido.

La clave es modelo + dimensiones + texto, así que reindexar lo que no cambió no cuesta nada y cambiar de modelo nunca
mezcla vectores. No guarda texto: solo huellas, vectores y de qué documentos salen.
"""

from __future__ import annotations

import hashlib
import os
import sqlite3
from array import array
from collections.abc import Iterable
from contextlib import closing
from pathlib import Path

from app.domain.similarity import is_unit
from app.schemas.embedding import EmbeddingIdentity

FILE_NAME = "vectors.sqlite3"
SCHEMA_VERSION = 2
_SCHEMA = """
CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, dimensions INTEGER NOT NULL, vector BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS uses (key TEXT NOT NULL, source_id TEXT NOT NULL, document_id TEXT NOT NULL, PRIMARY KEY (key, source_id, document_id));
CREATE INDEX IF NOT EXISTS ix_uses_source ON uses (source_id);
CREATE TABLE IF NOT EXISTS revision (id INTEGER PRIMARY KEY CHECK (id = 1), value INTEGER NOT NULL);
INSERT OR IGNORE INTO revision VALUES (1, 0);
"""


class StaleCorpus(RuntimeError):
    """Hubo un olvido mientras se calculaban los vectores: no se guardan, pueden salir de un dato ya borrado."""


def cache_dir(documents_dir: str | Path) -> Path:
    """Una por corpus, junto a los documentos: ``…/ingestion/documents`` → ``…/ingestion/embeddings/documents``."""
    documents = Path(documents_dir).resolve()  # El olvido revisa rutas físicas: un enlace no puede esconder la caché.
    return documents.parent / "embeddings" / documents.name


def vector_key(identity: EmbeddingIdentity, text: str) -> str:
    return hashlib.sha256(f"{identity.model}\x1f{identity.dimensions}\x1f{text}".encode()).hexdigest()


class VectorCache:
    def __init__(self, folder: str | Path) -> None:
        self.path = Path(folder) / FILE_NAME

    def _connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.path.touch(mode=0o600)
        os.chmod(self.path, 0o600)  # Solo el dueño, como los JSONL: los vectores también son corpus.
        connection = sqlite3.connect(self.path, timeout=30)
        connection.execute("PRAGMA secure_delete = ON")  # Borrar es borrar: sin restos en páginas libres.
        if connection.execute("PRAGMA user_version").fetchone()[0] < SCHEMA_VERSION:
            self._migrate(connection)
        return connection

    @staticmethod
    def _migrate(connection: sqlite3.Connection) -> None:
        """Crea las tablas. Las de la versión 1 no podían guardar dos originales con el mismo documento: los ids del corpus llevan
        el original dentro, así que sus filas valen; un vector sin dueño no se podría olvidar y se borra."""
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("PRAGMA user_version").fetchone()[0] >= SCHEMA_VERSION:
                return
            old = connection.execute("SELECT count(*) FROM sqlite_master WHERE name = 'uses'").fetchone()[0]
            if old:
                connection.execute("ALTER TABLE uses RENAME TO uses_v1")
                connection.execute("DROP INDEX IF EXISTS ix_uses_source")
            for statement in _SCHEMA.split(";"):
                connection.execute(statement)
            if old:
                connection.execute("INSERT OR IGNORE INTO uses SELECT key, source_id, document_id FROM uses_v1")
                connection.execute("DROP TABLE uses_v1")
                connection.execute("DELETE FROM vectors WHERE key NOT IN (SELECT key FROM uses)")
            connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")

    def get(self, identity: EmbeddingIdentity, texts: Iterable[str]) -> dict[str, list[float]]:
        """Vectores que ya están, por texto."""
        if not self.path.exists():
            return {}
        found: dict[str, list[float]] = {}
        with closing(self._connect()) as connection:
            for text in set(texts):
                row = connection.execute(
                    "SELECT vector FROM vectors WHERE key = ? AND dimensions = ?", (vector_key(identity, text), identity.dimensions)
                ).fetchone()
                if row is not None and isinstance(row[0], bytes) and len(row[0]) == identity.dimensions * array("f").itemsize:
                    vector = array("f", row[0]).tolist()
                    if is_unit(vector):  # Un vector estropeado es un fallo de caché: se recalcula y se sustituye.
                        found[text] = vector
        return found

    def revision(self) -> int:
        """Cambia con cada olvido. Se lee **antes de leer los documentos** y se comprueba al guardar. Crea la caché si falta:
        así el olvido la ve aunque aún no tenga vectores."""
        with closing(self._connect()) as connection:
            return connection.execute("SELECT value FROM revision").fetchone()[0]

    def put(self, identity: EmbeddingIdentity, vectors: dict[str, list[float]], uses: Iterable[tuple[str, str, str]], *, revision: int) -> None:
        """Vectores y ``(texto, source_id, document_id)`` de quien los usa, en una transacción: ninguno queda sin dueño."""
        owned = [(vector_key(identity, text), source, document) for text, source, document in uses if source and document]
        if {vector_key(identity, text) for text in vectors} - {key for key, _, _ in owned}:
            raise ValueError("un vector sin dueño no se podría olvidar")
        with closing(self._connect()) as connection, connection:
            connection.execute("BEGIN IMMEDIATE")
            if connection.execute("SELECT value FROM revision").fetchone()[0] != revision:
                raise StaleCorpus("el corpus cambió por un olvido: vuelve a leer los documentos y repite")
            connection.executemany(
                "INSERT OR REPLACE INTO vectors VALUES (?, ?, ?)",
                [(vector_key(identity, text), identity.dimensions, array("f", vector).tobytes()) for text, vector in vectors.items()],
            )
            # La procedencia se conserva mientras viva el vector, aunque el documento desaparezca: el olvido la necesita.
            connection.executemany("INSERT OR IGNORE INTO uses SELECT ?, ?, ? WHERE EXISTS (SELECT 1 FROM vectors WHERE key = ?)",
                                   [(*use, use[0]) for use in owned])

    def forget_sources(self, source_ids: Iterable[str], *, dry_run: bool = False) -> int:
        """Borra los vectores en los que intervino alguno de esos originales, aunque otros también los usen.

        Por original y no por documento: un texto anterior del mismo original pudo llevar el dato. Devuelve cuántos.
        """
        sources = sorted(set(source_ids))
        if not sources:
            return 0
        query = f"SELECT DISTINCT key FROM uses WHERE source_id IN ({','.join('?' * len(sources))})"
        if dry_run:
            return self._preview(query, sources)
        # Aunque aún no haya caché: una primera pasada en curso tiene que ver que hubo un olvido.
        with closing(self._connect()) as connection:
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                connection.execute("UPDATE revision SET value = value + 1")
                keys = connection.execute(query, sources).fetchall()
                removed = sum(connection.execute("DELETE FROM vectors WHERE key = ?", key).rowcount for key in keys)
                connection.executemany("DELETE FROM uses WHERE key = ?", keys)
            if keys:
                connection.execute("VACUUM")
        return removed

    def _preview(self, query: str, sources: list[str]) -> int:
        """Solo lectura: una vista previa no crea ni el fichero ni las tablas."""
        if not self.path.exists():
            return 0
        with closing(sqlite3.connect(f"{self.path.resolve().as_uri()}?mode=ro", uri=True)) as connection:
            try:
                return connection.execute(f"SELECT count(*) FROM vectors WHERE key IN ({query})", sources).fetchone()[0]
            except sqlite3.OperationalError as exc:
                if "no such table" not in str(exc):  # Bloqueada o dañada: decir «cero» sería mentir.
                    raise
                return 0  # Caché sin inicializar.

    def prune(self, live_keys: Iterable[str]) -> int:
        """Quita los vectores que no están entre los vigentes (``vector_key``) y su procedencia."""
        if not self.path.exists():
            return 0
        with closing(self._connect()) as connection, connection:
            connection.execute("CREATE TEMP TABLE live (key TEXT PRIMARY KEY)")
            connection.executemany("INSERT OR IGNORE INTO live VALUES (?)", [(key,) for key in live_keys])
            connection.execute("DELETE FROM uses WHERE key NOT IN (SELECT key FROM live)")
            return connection.execute("DELETE FROM vectors WHERE key NOT IN (SELECT key FROM live)").rowcount

    def count(self) -> int:
        if not self.path.exists():
            return 0
        with closing(self._connect()) as connection:
            return connection.execute("SELECT count(*) FROM vectors").fetchone()[0]
