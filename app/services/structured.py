"""Llamadas que devuelven un JSON con esquema: el ``response_format`` y la lectura de la respuesta."""

from __future__ import annotations

import json
import re
from typing import TypeVar

from pydantic import BaseModel

from app.config import get_settings

T = TypeVar("T", bound=BaseModel)
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")


def response_format(name: str, schema: type[BaseModel]) -> dict:
    if get_settings().LLM_RESPONSE_FORMAT == "json_object":
        return {"type": "json_object"}
    return {"type": "json_schema", "json_schema": {"name": name, "schema": schema.model_json_schema(), "strict": False}}


def parse(schema: type[T], content: str) -> T:
    """``ValueError`` si no cumple el esquema o trae caracteres de control.

    Algunos modelos escriben mal los códigos de las tildes en este modo (``\\u00003`` por ``\\u00f3``; medido con gpt-4.1, 17 de 20).
    El JSON es válido, pero faltan letras: no se puede reparar, hay que repetir."""
    raw = json.loads(content)  # Antes de validar: el esquema cambia por ``None`` una etiqueta que no conoce.
    if any(_CONTROL.search(text) for text in _texts(raw)):
        raise ValueError("la respuesta trae caracteres de control")
    return schema.model_validate(raw)


def _texts(value: object):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict | list):
        for item in value.values() if isinstance(value, dict) else value:
            yield from _texts(item)
