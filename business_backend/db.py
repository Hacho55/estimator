"""BBDD del negocio: usuarios con su tier y los presupuestos históricos crudos.

El esquema es del backend. El estimador no lo conoce: solo ve lo que devuelve la API.
"""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from business_backend import budgets

logger = logging.getLogger("business_backend")

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    tier TEXT NOT NULL CHECK (tier IN ('developer', 'pm', 'executive'))
);
-- La clave es (budget_id, version) y no incluye la autoridad porque la versión es global por presupuesto:
-- v1 firmado, v2 propuesta, v3 real… (el corpus no repite una versión entre autoridades). Cargar la misma
-- (budget_id, version) con otra autoridad se rechaza en ``load_budget_documents``: sería un documento distinto
-- que pisaría al anterior en silencio.
CREATE TABLE IF NOT EXISTS budget_documents (
    budget_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    authority TEXT NOT NULL,
    status TEXT NOT NULL,
    raw_json TEXT NOT NULL,
    loaded_at TEXT NOT NULL,
    PRIMARY KEY (budget_id, version)
);
"""

# Tres usuarios de demostración, uno por tier.
USERS = [
    ("u-dev", "Ana (ingeniería)", "developer"),
    ("u-pm", "Pablo (entrega)", "pm"),
    ("u-exec", "Elena (dirección)", "executive"),
]


@contextmanager
def connect(path: str):
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        yield connection
        connection.commit()
    finally:
        connection.close()


def init_db(path: str) -> None:
    """Crea el esquema y siembra los usuarios de demostración si la BBDD está vacía."""
    with connect(path) as db:
        db.executescript(SCHEMA)
        if db.execute("SELECT COUNT(*) FROM users").fetchone()[0] == 0:
            db.executemany("INSERT INTO users VALUES (?, ?, ?)", USERS)


def get_user(path: str, user_id: str) -> sqlite3.Row | None:
    with connect(path) as db:
        return db.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()


def list_users(path: str) -> list[sqlite3.Row]:
    with connect(path) as db:
        return db.execute("SELECT * FROM users ORDER BY id").fetchall()


def set_tier(path: str, user_id: str, tier: str) -> sqlite3.Row | None:
    """Cambia el tier y devuelve la fila resultante en la misma transacción."""
    with connect(path) as db:
        return db.execute("UPDATE users SET tier = ? WHERE id = ? RETURNING *", (tier, user_id)).fetchone()


def _now() -> str:
    return datetime.now(UTC).isoformat()


def _documents_in(path: Path, allowed_root: Path) -> list[Path]:
    """Archivos JSON a cargar. Un enlace simbólico se salta y todo archivo resuelto debe quedar bajo ``allowed_root``."""
    root = allowed_root.resolve()
    candidates = [path] if path.is_file() else sorted(path.glob("*.json"))
    safe = []
    for file in candidates:
        if file.is_symlink() or not file.resolve().is_relative_to(root):
            logger.warning("Archivo de presupuestos ignorado: enlace simbólico o fuera de la raíz permitida.")
            continue
        safe.append(file)
    return safe


def load_budget_documents(db_path: str, source: str | Path, allowed_root: str | Path | None = None) -> dict:
    """Upsert de los JSON crudos de un archivo o carpeta, tal cual: sin limpiar nada.

    Un archivo puede traer un objeto o una lista de objetos. Lo que no se pueda indexar
    (JSON roto, sin ``budget_id`` o sin versión legible) se salta y se cuenta, igual que una
    ``(budget_id, version)`` ya cargada con otra autoridad (``conflicts``). ``allowed_root`` (por defecto,
    la propia carpeta o el directorio del archivo) acota los archivos que se pueden leer.
    """
    loaded = skipped = conflicts = 0
    source_path = Path(source)
    root = Path(allowed_root) if allowed_root is not None else (source_path if source_path.is_dir() else source_path.parent)
    for file in _documents_in(source_path, root):
        text = file.read_text(encoding="utf-8")
        try:
            parsed = json.loads(text)
        except json.JSONDecodeError:
            skipped += 1
            continue
        items = parsed if isinstance(parsed, list) else [parsed]
        # Un objeto suelto se guarda con el texto original; una lista, objeto a objeto.
        raws = [text if not isinstance(parsed, list) else json.dumps(item, ensure_ascii=False) for item in items]
        with connect(db_path) as db:
            for item, raw in zip(items, raws, strict=True):
                budget_id = item.get("budget_id") if isinstance(item, dict) else None
                version = budgets.parse_version(item.get("version", 1)) if isinstance(item, dict) else None
                if not isinstance(budget_id, str) or not budget_id.strip() or version is None:
                    skipped += 1
                    continue
                authority = str(item.get("authority") or "")
                existing = db.execute(
                    "SELECT authority FROM budget_documents WHERE budget_id = ? AND version = ?", (budget_id, version)
                ).fetchone()
                if existing is not None and existing["authority"].strip().casefold() != authority.strip().casefold():
                    conflicts += 1  # Misma versión con otra autoridad: no se pisa el documento anterior.
                    continue
                db.execute(
                    "INSERT OR REPLACE INTO budget_documents VALUES (?, ?, ?, ?, ?, ?)",
                    (budget_id, version, authority, str(item.get("status") or ""), raw, _now()),
                )
                loaded += 1
    if skipped:
        logger.warning("Presupuestos sin indexar: %d (JSON roto, sin budget_id o sin versión).", skipped)
    if conflicts:
        logger.warning("Presupuestos rechazados: %d (misma versión con otra autoridad).", conflicts)
    return {"loaded": loaded, "skipped": skipped, "conflicts": conflicts}


def parse_since(value: str) -> datetime:
    """ISO 8601 con zona horaria, normalizado a UTC. ``ValueError`` si no es una fecha con zona."""
    parsed = datetime.fromisoformat(value.strip().replace("Z", "+00:00").replace("z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("since necesita zona horaria")
    return parsed.astimezone(UTC)


def list_budget_documents(db_path: str, *, since: datetime | None, limit: int, offset: int) -> tuple[int, list[dict]]:
    """Página de documentos crudos en orden estable ``(budget_id, version)``; ``since`` filtra por ``loaded_at``.

    ``loaded_at`` se compara como instante (``julianday`` lo lleva a UTC), no como texto.
    """
    where, params = ("WHERE julianday(loaded_at) >= julianday(?)", [since.astimezone(UTC).isoformat()]) if since else ("", [])
    with connect(db_path) as db:
        total = db.execute(f"SELECT COUNT(*) FROM budget_documents {where}", params).fetchone()[0]
        rows = db.execute(
            f"SELECT * FROM budget_documents {where} ORDER BY budget_id, version LIMIT ? OFFSET ?",
            [*params, limit, offset],
        ).fetchall()
    return total, [
        {
            "budget_id": row["budget_id"],
            "version": row["version"],
            "authority": row["authority"],
            "status": row["status"],
            "loaded_at": row["loaded_at"],
            "document": json.loads(row["raw_json"]),
        }
        for row in rows
    ]
