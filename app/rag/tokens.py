"""Tokens del modelo de embeddings. No es el tokenizador del generador (``app/tokens.py`` usa ``o200k_base``)."""

from __future__ import annotations

from functools import lru_cache

import tiktoken

EMBEDDING_ENCODING = "cl100k_base"  # text-embedding-3-*. Por nombre: ``encoding_for_model`` no conoce los alias del proxy.
MAX_INPUT_TOKENS = 8191  # Por entrada, en text-embedding-3-* (oct-2026).


@lru_cache(maxsize=1)
def _encoder() -> tiktoken.Encoding:
    return tiktoken.get_encoding(EMBEDDING_ENCODING)


def count_tokens(text: str) -> int:
    return len(_encoder().encode(text, disallowed_special=())) if text else 0


def bounded(text: str, limit: int = MAX_INPUT_TOKENS) -> str:
    """El principio del texto que cabe en ``limit`` tokens."""
    starts = token_offsets(text)
    return text if len(starts) <= limit else text[: starts[limit]]


def token_offsets(text: str) -> list[int]:
    """Posición del carácter donde empieza cada token: se corta el texto y nunca los bytes de un carácter."""
    encoder = _encoder()
    return encoder.decode_with_offsets(encoder.encode(text, disallowed_special=()))[1]
