"""Atajo para el comando del enunciado: ``docker compose run --rm ai_service python query_examples.py``."""

import runpy
from pathlib import Path

if __name__ == "__main__":
    runpy.run_path(str(Path(__file__).resolve().parent / "scripts" / "query_examples.py"), run_name="__main__")
