"""El registro de ejemplos del prompt que usa la regla de duplicados de la ingesta (ADR 0012)."""

from __future__ import annotations

import pytest

from app.ingestion.cleaning import validate


@pytest.fixture
def registry(tmp_path, monkeypatch):
    path = tmp_path / "prompt_examples.yaml"
    monkeypatch.setattr(validate, "PROMPT_EXAMPLES_PATH", path)
    validate._prompt_examples.cache_clear()
    yield path
    validate._prompt_examples.cache_clear()


def test_the_committed_registry_is_valid():
    validate._prompt_examples.cache_clear()
    assert {item["id"] for item in validate._prompt_examples()} >= {"inv-2024", "web-2017"}


def test_empty_registry_is_an_empty_list(registry):
    registry.write_text("# sin ejemplos\n", encoding="utf-8")
    assert validate._prompt_examples() == []


@pytest.mark.parametrize(
    "content",
    [
        "{id: x}\n",
        "- {id: x, client_nam: Cliente, title: Título}\n",
        "- {id: x, client_name: '', title: Título}\n",
    ],
)
def test_a_malformed_registry_fails_loudly(registry, content):
    registry.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match="prompt_examples.yaml"):
        validate._prompt_examples()
