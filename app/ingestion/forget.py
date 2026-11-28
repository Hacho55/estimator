"""CLI del derecho al olvido.

    python -m app.ingestion.forget --name "Laura Fernández" --operator dpo [--documents ruta | --no-documents] [--dry-run]

Usa Postgres (``DATABASE_URL``) o, con ``--in-memory``, una tabla vacía de demostración.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import asdict

from app.ingestion.pii import ForgetError, forget_subject
from app.persistence.repositories import InMemoryMappingStore, MappingStore


def _store(in_memory: bool) -> tuple[MappingStore, object | None]:
    if in_memory:
        return InMemoryMappingStore(), None
    from sqlalchemy import text

    from app.persistence.database import get_session_factory
    from app.persistence.repositories import SqlMappingStore

    session = get_session_factory()()
    try:
        session.execute(text("SELECT 1"))
    except Exception as exc:  # noqa: BLE001
        session.close()
        raise SystemExit(f"Postgres no disponible (DATABASE_URL): {type(exc).__name__}. Usa --in-memory para una demo.") from exc
    return SqlMappingStore(session), session


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.ingestion.forget", description=__doc__)
    parser.add_argument("--name", action="append", required=True, help="variante del nombre (repetible)")
    parser.add_argument("--operator", required=True, help="quién ejecuta el olvido (auditoría)")
    parser.add_argument("--documents", help="volcado JSONL de Documents (fichero o carpeta); por defecto INGESTION_DOCUMENTS_DIR")
    parser.add_argument("--no-documents", action="store_true", help="olvidar solo la tabla, sin tocar documentos (explícito)")
    parser.add_argument("--dry-run", action="store_true", help="solo informa, no borra ni audita")
    parser.add_argument("--in-memory", action="store_true", help="tabla en memoria (demo)")
    args = parser.parse_args(argv)
    if args.documents and args.no_documents:
        parser.error("--documents y --no-documents se excluyen")
    store, session = _store(args.in_memory)
    try:
        report = forget_subject(
            args.name, store=store, documents_dir=args.documents, skip_documents=args.no_documents,
            operator=args.operator, dry_run=args.dry_run,
        )
    except ForgetError as exc:
        print(f"{exc.code}: {exc}", file=sys.stderr)
        return 2
    finally:
        if session is not None:
            session.close()
    print(json.dumps(asdict(report), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
