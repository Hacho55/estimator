"""Huella de cada versión del prompt para una entrada fija (ADR 0012).

Los ejemplos son texto fijo (``app/prompts/estimation/examples.md``) compartido por todas las
versiones. Si esta prueba falla, el prompt cambió: hazlo a propósito, actualiza las huellas y
anótalo en CHANGELOG.md (las evals ya hechas dejan de valer para esa versión).
"""

from __future__ import annotations

from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
TRANSCRIPT = ROOT / "data" / "transcripcion_reunion.md"
FORM = {"project_type": "web_saas", "detail_level": "medium", "output_format": "phases_table"}

FINGERPRINTS = {
    "v1": "v1-8fd56e8a",
    "v2": "v2-2c3bd375",
    "v3": "v3-2c3bd375",
    "v4": "v4-89c518fe",
}


@pytest.mark.parametrize(("version", "expected"), sorted(FINGERPRINTS.items()))
def test_the_prompt_of_each_version_keeps_its_fingerprint(client, version: str, expected: str) -> None:
    body = {"description": TRANSCRIPT.read_text(encoding="utf-8"), **FORM}
    response = client.post("/estimate/preview", params={"prompt_version": version}, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["prompt_version"] == expected
