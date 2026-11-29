"""Bloqueos de la ingesta y el olvido: uno por corpus (toda la operación) y otro por fichero JSONL de ``Document``.

``fcntl.flock`` exclusivo sobre un hermano ``<fichero>.lock``. Quien lee, decide y reescribe lo hace
dentro del mismo bloqueo, sobre una única instantánea. Solo POSIX (el estimador corre en Linux/macOS).
"""

from __future__ import annotations

import fcntl
from collections.abc import Iterator
from contextlib import ExitStack, contextmanager
from pathlib import Path


def lock_path(path: Path) -> Path:
    return path.with_name(path.name + ".lock")


def corpus_lock_target(documents_dir: Path) -> Path:
    """Hermano de la carpeta de documentos: bloquear no la crea (el olvido exige que exista)."""
    resolved = documents_dir.resolve()
    return resolved.with_name(f"{resolved.name}.corpus")


@contextmanager
def corpus_lock(*documents_dirs: Path) -> Iterator[None]:
    """Serializa ingesta y olvido completos: desde las correspondencias hasta publicar o purgar.

    Se toma **antes** que ``file_lock``, y en orden fijo si hay varias carpetas: no hay interbloqueo.
    """
    targets = sorted({corpus_lock_target(d) for d in documents_dirs})
    with ExitStack() as stack:
        for target in targets:
            stack.enter_context(file_lock(target))
        yield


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
