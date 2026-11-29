"""HMAC con sal para valores personales e ids citables opacos.

Un HMAC-SHA256 con sal secreta **no es reversible**: solo permite comprobar si un valor
conocido ya está en la tabla (lo que necesita el derecho al olvido). Sin la sal, ni siquiera
eso. Rotar la sal rompe esa comprobación, y con ella la consistencia del corpus.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import unicodedata
from itertools import product

from app.config import DEMO_PSEUDONYM_SALT, MIN_SALT_CHARS, get_settings
from app.domain.normalize import client_key

_SPACES = re.compile(r"\s+")
# Fuente dueña de los ``BUDGET-…``: citar un presupuesto desde otra fuente da su mismo id opaco.
BUDGETS_SOURCE = "historical_budgets"


class InsecureSaltError(Exception):
    """La sal configurada es pública o demasiado corta para guardar correspondencias reales."""


def require_private_salt() -> None:
    """Exige una sal propia: con la del repositorio cualquiera podría comprobar si un email o DNI está en la tabla."""
    salt = get_settings().PSEUDONYM_HASH_SALT.get_secret_value().strip()
    # Mínimo estructural, no prueba de aleatoriedad: generarla con ``openssl rand -hex 32``.
    repeated = any(len(salt) % n == 0 and salt == salt[:n] * (len(salt) // n) for n in range(1, len(salt) // 2 + 1))
    if salt == DEMO_PSEUDONYM_SALT or len(salt) < MIN_SALT_CHARS or len(set(salt)) < 8 or repeated:
        raise InsecureSaltError(f"define PSEUDONYM_HASH_SALT con {MIN_SALT_CHARS}+ caracteres aleatorios")


def _salt_bytes(salt: str | None) -> bytes:
    return (salt if salt is not None else get_settings().PSEUDONYM_HASH_SALT.get_secret_value()).encode("utf-8")


def normalize_value(value: str) -> str:
    """``casefold`` y espacios colapsados; los acentos se conservan (María ≠ Maria)."""
    return _SPACES.sub(" ", value.strip()).casefold()


def canonical_value(entity_type: str, value: str) -> str:
    """Forma única por tipo: teléfonos sin separadores ni prefijo español, DNI/NIE sin separadores; el resto, ``normalize_value``."""
    if entity_type == "PHONE":
        digits = re.sub(r"\D", "", value)
        digits = digits.removeprefix("00")
        if len(digits) == 11 and digits.startswith("34"):
            digits = digits[2:]
        return digits or normalize_value(value)
    if entity_type == "DNI":
        return re.sub(r"[\W_]", "", value).casefold() or normalize_value(value)
    return normalize_value(value)


def _hmac(entity_type: str, normalized: str, salt: str | None) -> str:
    return hmac.new(_salt_bytes(salt), f"{entity_type}\x1f{normalized}".encode(), hashlib.sha256).hexdigest()


def value_hmac(entity_type: str, value: str, *, salt: str | None = None) -> str:
    """HMAC-SHA256 hexadecimal (64 caracteres) del valor canónico, separado por tipo."""
    return _hmac(entity_type, canonical_value(entity_type, value), salt)


def legacy_value_hmac(entity_type: str, value: str, *, salt: str | None = None) -> str:
    """HMAC anterior a ``canonical_value``: el olvido también lo busca, para las filas ya guardadas."""
    return _hmac(entity_type, normalize_value(value), salt)


def legacy_variants(entity_type: str, value: str) -> list[str]:
    """Otras formas con las que pudo guardarse el valor: las anteriores a ``canonical_value`` y, en personas, la clave
    con la que se guardan los autónomos del histórico (sin acentos, guiones ni puntuación)."""
    canonical = canonical_value(entity_type, value)
    variants = [value]
    if entity_type == "PHONE" and len(canonical) == 9:
        for groups in ((9,), (3, 3, 3), (3, 2, 2, 2), (2, 3, 2, 2)):
            parts, at = [], 0
            for size in groups:
                parts.append(canonical[at : at + size])
                at += size
            # Cada hueco con su propio separador, como admitía el reconocedor (``612 345-678``).
            for seps in product(("", " ", "-", "."), repeat=len(parts) - 1):
                body = parts[0] + "".join(sep + part for sep, part in zip(seps, parts[1:], strict=True))
                variants += [f"{prefix}{body}" for prefix in ("", "+34", "+34 ", "+34-")]
    elif entity_type == "DNI":
        variants += [canonical, f"{canonical[:-1]}-{canonical[-1]}", f"{canonical[:-1]} {canonical[-1]}"]
    elif entity_type == "PERSON":
        variants.append("".join(c for c in unicodedata.normalize("NFD", canonical) if not unicodedata.combining(c)))
        variants += _initials(client_key(value))
    return list(dict.fromkeys(variants))


def _initials(key: str) -> list[str]:
    """La clave y sus iniciales juntas o separadas: el directorio reconoce «J.R. Pérez» y «J. R. Pérez» como el mismo registro."""
    words = key.split()
    together = re.sub(r"\b(\w) (?=\w\b)", r"\1", key)
    apart = [" ".join([*words[:i], *word, *words[i + 1 :]]) for i, word in enumerate(words) if 1 < len(word) < 4]
    return [variant for variant in (key, together, *apart) if variant]


def opaque_id(source_name: str, original_id: str, *, salt: str | None = None) -> str:
    """Id citable estable (``ref-`` + 12 hex). No lleva numeración ni deja ver ``BUDGET-AAAA-NNNN``."""
    message = f"opaque-id\x1f{source_name}\x1f{original_id}".encode()
    return "ref-" + hmac.new(_salt_bytes(salt), message, hashlib.sha256).hexdigest()[:12]


def budget_ref(budget_id: str, *, salt: str | None = None) -> str:
    """Id opaco de un presupuesto citado en un texto: el mismo que tiene su ``Document``, así que enlaza."""
    return opaque_id(BUDGETS_SOURCE, budget_id, salt=salt)
