"""HMAC con sal para valores personales e ids citables opacos.

Un HMAC-SHA256 con sal secreta **no es reversible**: solo permite comprobar si un valor
conocido ya está en la tabla (lo que necesita el derecho al olvido). Sin la sal, ni siquiera
eso. Rotar la sal rompe esa comprobación, y con ella la consistencia del corpus.
"""

from __future__ import annotations

import hashlib
import hmac
import re

from app.config import get_settings

_SPACES = re.compile(r"\s+")


def _salt_bytes(salt: str | None) -> bytes:
    return (salt if salt is not None else get_settings().PSEUDONYM_HASH_SALT.get_secret_value()).encode("utf-8")


def normalize_value(value: str) -> str:
    """``casefold`` y espacios colapsados; los acentos se conservan (María ≠ Maria)."""
    return _SPACES.sub(" ", value.strip()).casefold()


def value_hmac(entity_type: str, value: str, *, salt: str | None = None) -> str:
    """HMAC-SHA256 hexadecimal (64 caracteres) del valor normalizado, separado por tipo."""
    message = f"{entity_type}\x1f{normalize_value(value)}".encode()
    return hmac.new(_salt_bytes(salt), message, hashlib.sha256).hexdigest()


def opaque_id(source_name: str, original_id: str, *, salt: str | None = None) -> str:
    """Id citable estable (``ref-`` + 12 hex). No lleva numeración ni deja ver ``BUDGET-AAAA-NNNN``."""
    message = f"opaque-id\x1f{source_name}\x1f{original_id}".encode()
    return "ref-" + hmac.new(_salt_bytes(salt), message, hashlib.sha256).hexdigest()[:12]
