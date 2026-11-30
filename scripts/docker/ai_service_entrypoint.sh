#!/bin/sh
# Así `docker compose run --rm ai_service python query_examples.py` también prepara entorno y esquema.
set -eu
uv sync --frozen
alembic upgrade head
exec "$@"
