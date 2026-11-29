"""CLI de la ingesta: ``python -m app.ingestion.run <fuente> [--in-memory]``.

Síncrono. Con Postgres (por defecto) deja el job y los seudónimos en la BBDD; con ``--in-memory``
usa repositorios en memoria y escribe en ``data/ingestion/demo``, nunca en la carpeta canónica: sin correspondencias
guardadas esos documentos no se podrían olvidar.
"""

from __future__ import annotations

import argparse
import json
import sys

from app.ingestion.catalog import get_catalog
from app.ingestion.loaders import LoaderError, loader_for
from app.ingestion.orchestrator import IngestionError, IngestionRejected, run_ingestion
from app.ingestion.parsers import default_registry
from app.persistence.repositories import InMemoryJobsRepository, InMemoryMappingStore, SqlJobsRepository, SqlMappingStore


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Ingesta una fuente del catálogo y escribe sus Document en JSONL.")
    parser.add_argument("source_name")
    parser.add_argument("--in-memory", action="store_true", help="repositorios en memoria (sin Postgres)")
    args = parser.parse_args(argv)
    catalog = get_catalog()
    source = catalog.find(args.source_name)
    try:
        if source is None:
            raise IngestionRejected("unknown_source")
        loader = loader_for(source)
        if args.in_memory:
            result = run_ingestion(
                args.source_name, catalog=catalog, loader=loader, registry=default_registry(),
                jobs=InMemoryJobsRepository(), mapping_store=InMemoryMappingStore(),
            )
        else:
            from app.persistence.database import get_session_factory

            with get_session_factory()() as session:
                result = run_ingestion(
                    args.source_name, catalog=catalog, loader=loader, registry=default_registry(),
                    jobs=SqlJobsRepository(session), mapping_store=SqlMappingStore(session),
                )
    except IngestionRejected as exc:
        print(f"Rechazada: {exc.reason} {exc.decision or ''} {exc.decision_reason}".strip(), file=sys.stderr)
        return 1
    except (IngestionError, LoaderError) as exc:
        print(f"Falló: {exc.code}: {exc}", file=sys.stderr)
        return 1
    summary = {"job_id": str(result.job_id), "counts": result.counts.__dict__, "output": str(result.output_path), "report": result.report}
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
