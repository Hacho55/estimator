"""Bloqueo por fichero para el JSONL de ``Document``: la ingesta y el olvido no lo reescriben a la vez.

``fcntl.flock`` exclusivo sobre un hermano ``<fichero>.lock``. Quien lee, decide y reescribe lo hace
dentro del mismo bloqueo, sobre una única instantánea. Solo POSIX (el estimador corre en Linux/macOS).
"""

from __future__ import annotations

import fcntl
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


def lock_path(path: Path) -> Path:
    return path.with_name(path.name + ".lock")


@contextmanager
def file_lock(path: Path) -> Iterator[None]:
    """Bloqueo exclusivo y bloqueante mientras dura el ``with``."""
    target = lock_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
