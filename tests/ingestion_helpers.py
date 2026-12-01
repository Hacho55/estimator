"""Piezas compartidas por los tests de la ingesta: corpus pequeño, catálogo y un analizador simulado."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path
from types import SimpleNamespace

import yaml

from app.ingestion.catalog import load_catalog
from app.schemas.ingestion import CatalogSource, DataCatalog

ROOT = Path(__file__).resolve().parents[1]
_SCRIPT = ROOT / "scripts" / "seed_corpus.py"
_TURN = re.compile(r"^\[[\d:]+\]\s+([^\[\]():]+?)\s+\(")


def _seed_module():
    spec = importlib.util.spec_from_file_location("seed_corpus", _SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules.setdefault("seed_corpus", module)
    spec.loader.exec_module(module)
    return module


def build_small_corpus(out: Path) -> Path:
    """Genera el corpus ``--small`` (unos 15 proyectos) en ``out``."""
    assert _seed_module().main(["--small", "--out", str(out)]) == 0
    return out


def real_catalog() -> DataCatalog:
    return load_catalog(ROOT / "data" / "catalog" / "catalog.yaml")


def backend_budgets_source() -> CatalogSource:
    """Fuente HTTP de prueba: la exportación de presupuestos del backend de negocio (no está en el catálogo)."""
    base = real_catalog().find("historical_budgets")
    assert base is not None
    return base.model_copy(update={"name": "backend_budgets", "kind": "http", "location": "http://backend.test/api/internal/budgets"})


def seeded_identifiers(corpus: Path) -> list[str]:
    people = yaml.safe_load((corpus / "seeded_people.yaml").read_text(encoding="utf-8"))["people"]
    return [identifier for person in people for identifier in person["identifiers"]]


def seeded_names(corpus: Path) -> list[str]:
    people = yaml.safe_load((corpus / "seeded_people.yaml").read_text(encoding="utf-8"))["people"]
    return [person["name"] for person in people]


def seeded_phones(corpus: Path) -> tuple[str, ...]:
    people = yaml.safe_load((corpus / "seeded_people.yaml").read_text(encoding="utf-8"))["people"]
    return tuple(person["phone"] for person in people if person.get("phone"))


def known_person_names(corpus: Path) -> set[str]:
    """Todos los nombres de persona del corpus: contactos de los presupuestos, hablantes y sembrados."""
    names = set(seeded_names(corpus))
    for path in (corpus / "historical_budgets").glob("*.json"):
        client = json.loads(path.read_text(encoding="utf-8")).get("client") or {}
        if isinstance(client.get("contact_name"), str):
            names.add(client["contact_name"])
    for path in (corpus / "meeting_transcripts").glob("*.txt"):
        for line in path.read_text(encoding="utf-8").splitlines():
            match = _TURN.match(line)
            if match:
                names.add(match[1].strip())
    return names


def fake_analyzer(names: set[str], phones: tuple[str, ...] = ()):
    """Analizador falso: PERSON por cada nombre conocido y PHONE_NUMBER por cada teléfono dado, donde aparezcan."""
    wanted = [(name, "PERSON") for name in sorted(names, key=len, reverse=True)] + [(p, "PHONE_NUMBER") for p in phones]

    def analyze(text: str):
        found = []
        for needle, entity in wanted:
            for match in re.finditer(re.escape(needle), text):
                found.append(SimpleNamespace(entity_type=entity, start=match.start(), end=match.end(), score=0.85))
        return found

    return analyze
