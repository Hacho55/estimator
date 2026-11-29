"""Contrato de capas (docs/architecture.md, «Capas»): quién puede importar a quién.

Un contrato sin test se incumple. La tabla es una lista cerrada: un paquete nuevo o un import nuevo
entre paquetes hace fallar el test y obliga a decidir dónde vive. No hay excepciones.
"""

from __future__ import annotations

import ast
import os
import subprocess
import sys
from collections import defaultdict
from collections.abc import Iterator
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "app"

_BASE = {"config", "errors", "domain", "schemas", "tokens", "privacy", "observability"}

# De la base hacia arriba. Cada paquete solo puede importar de los que declara.
ALLOWED: dict[str, set[str]] = {
    # Base: no sabe qué es una estimación.
    "config": set(),
    "errors": set(),
    "domain": set(),
    "privacy": {"config"},
    "observability": {"config", "privacy"},
    # Contratos y datos de referencia.
    "schemas": {"config", "domain"},
    "tokens": {"schemas"},
    "tiers": {"schemas"},
    "prompts": {"config", "schemas", "errors"},
    "context": {"config", "domain", "schemas", "tokens"},
    # Piezas: no se conocen entre sí.
    "attachments": {"config", "errors", "schemas", "observability"},
    "security": {"config", "errors", "schemas"},
    "persistence": {"config", "schemas"},
    "tools": {"config", "errors", "schemas", "observability"},
    "state": {"config", "domain", "errors", "observability", "schemas", "tokens"},
    "evaluation": {"domain", "schemas", "tiers"},
    # RAG (sesión 7): ni estado, ni revisión, ni cliente del modelo; el embedding se le inyecta.
    "rag": {"config", "domain", "schemas", "privacy", "observability", "errors"},
    # Conductor: el único sitio donde se encuentran las piezas de un turno.
    "services": _BASE | {"context", "evaluation", "prompts", "state", "tiers", "tools", "rag"},
    # Offline: no pasa por el conductor ni por HTTP.
    "ingestion": {"attachments", "config", "context", "domain", "persistence", "privacy", "schemas", "rag"},
    # Transporte.
    "routers": _BASE | {"attachments", "ingestion", "persistence", "prompts", "security", "services", "state", "tiers"},
    "main": _BASE | {"attachments", "routers"},
}

OFFLINE_ONLY = {"pandas", "pandera"}  # Solo en app/ingestion/cleaning/.
LANGFUSE_MODULES = {"app/observability.py": {"Langfuse", "get_client"}, "app/services/llm_client.py": {"AsyncOpenAI"}}


def imported_modules(tree: ast.AST) -> Iterator[str]:
    """Módulos que importa un fichero, también los diferidos dentro de funciones."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            yield from (alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            assert node.level == 0, "los imports relativos se saltan este contrato"
            module = node.module or ""
            yield from ((f"{module}.{alias.name}" for alias in node.names) if module == "app" else (module,))


def package_edges(root: Path) -> dict[tuple[str, str], set[str]]:
    edges: dict[tuple[str, str], set[str]] = defaultdict(set)
    for path in sorted(root.rglob("*.py")):
        relative = path.relative_to(root)
        source = relative.parts[0].removesuffix(".py")
        for module in imported_modules(ast.parse(path.read_text(encoding="utf-8"))):
            parts = module.split(".")
            if parts[0] == "app" and len(parts) > 1 and parts[1] != source:
                edges[(source, parts[1])].add(relative.as_posix())
    return edges


def violations(edges: dict[tuple[str, str], set[str]]) -> dict[tuple[str, str], set[str]]:
    return {edge: files for edge, files in edges.items() if edge[1] not in ALLOWED.get(edge[0], set())}


def find_cycle(edges: set[tuple[str, str]]) -> list[str] | None:
    graph: dict[str, set[str]] = defaultdict(set)
    for source, target in edges:
        graph[source].add(target)
    done: set[str] = set()

    def visit(node: str, path: list[str]) -> list[str] | None:
        if node in path:
            return [*path[path.index(node) :], node]
        if node in done:
            return None
        for target in sorted(graph[node]):
            if cycle := visit(target, [*path, node]):
                return cycle
        done.add(node)
        return None

    return next((cycle for node in sorted(list(graph)) if (cycle := visit(node, []))), None)


def test_every_package_is_in_the_contract() -> None:
    packages = {
        path.name.removesuffix(".py")
        for path in APP.iterdir()
        if (path.suffix == ".py" and path.name != "__init__.py") or (path.is_dir() and any(path.rglob("*.py")))
    }
    assert packages - set(ALLOWED) == set()


def test_packages_only_import_what_the_contract_allows() -> None:
    assert violations(package_edges(APP)) == {}


def test_there_are_no_cycles_between_packages() -> None:
    assert find_cycle(set(package_edges(APP))) is None
    declared = {(source, target) for source, targets in ALLOWED.items() for target in targets}
    assert find_cycle(declared) is None, "el propio contrato permite un ciclo"


def test_the_checker_sees_violations_and_cycles(tmp_path) -> None:
    """Si el comprobador dejara de mirar, los demás tests pasarían en vacío."""
    (tmp_path / "domain").mkdir()
    (tmp_path / "domain" / "a.py").write_text("def f():\n    from app.services import llm_client\n", encoding="utf-8")
    (tmp_path / "errors.py").write_text("from app import routers\nimport app.state.memory\n", encoding="utf-8")
    edges = package_edges(tmp_path)
    assert set(violations(edges)) == {("domain", "services"), ("errors", "routers"), ("errors", "state")}
    assert find_cycle({("a", "b"), ("b", "c"), ("c", "a")}) == ["a", "b", "c", "a"]
    assert find_cycle({("a", "b"), ("a", "c"), ("b", "c")}) is None
    with pytest.raises(AssertionError):
        list(imported_modules(ast.parse("from . import x")))


def langfuse_accesses(tree: ast.AST) -> set[str]:
    """Formas de llegar al SDK con permiso para crear o leer un cliente."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "langfuse":
            found |= {alias.name for alias in node.names} & {"get_client", "Langfuse", "AsyncOpenAI", "OpenAI", "openai", "observe", "*"}
        elif isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names if alias.name.split(".")[0] == "langfuse"}
    return found


def test_langfuse_is_only_reached_through_the_masked_client() -> None:
    """Un ``get_client`` suelto mandaría trazas sin las máscaras de PII."""
    paths = (path for folder in ("app", "scripts", "evals") for path in (ROOT / folder).rglob("*.py"))
    found = {p.relative_to(ROOT).as_posix(): langfuse_accesses(ast.parse(p.read_text(encoding="utf-8"))) for p in paths}
    assert {path: names for path, names in found.items() if names} == LANGFUSE_MODULES
    for code in ("import langfuse.openai as t", "from langfuse import openai", "from langfuse import get_client as g"):
        assert langfuse_accesses(ast.parse(code))


FAKE_LANGFUSE = """
import sys, types
events = []
sdk, wrapper = types.ModuleType("langfuse"), types.ModuleType("langfuse.openai")
class Langfuse:
    def __init__(self, **kwargs):
        masked = kwargs["mask"](data={"a": ["escribe a ana@acme.es"]})
        events.append(("client", masked, callable(kwargs["mask_otel_spans"])))
class AsyncOpenAI:
    def __init__(self, **kwargs):
        events.append(("wrapper",))
sdk.Langfuse, wrapper.AsyncOpenAI = Langfuse, AsyncOpenAI
sdk.get_client = lambda: events.append(("get_client",))
sys.modules.update({"langfuse": sdk, "langfuse.openai": wrapper})
"""


@pytest.mark.parametrize(
    ("first", "then"),
    [("import app.services.llm_client", "wrapper"), ("from app.observability import langfuse_client; langfuse_client()", "get_client")],
)
def test_pii_masks_are_registered_before_the_first_use_of_langfuse(first, then) -> None:
    env = {**os.environ, "LANGFUSE_PUBLIC_KEY": "pk-test", "LANGFUSE_SECRET_KEY": "sk-test", "LITELLM_API_KEY": "x"}
    done = run_python(f"{FAKE_LANGFUSE}\n{first}\nprint([e[0] for e in events], events[0][1:])", env)
    assert f"['client', '{then}']" in done and "ana@acme.es" not in done and "True" in done


def run_python(code: str, env: dict[str, str] | None = None) -> str:
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, check=False, timeout=120)
    assert done.returncode == 0, done.stderr[-2000:]
    return done.stdout.strip().splitlines()[-1]


def test_offline_libraries_are_only_imported_by_the_cleaning() -> None:
    offenders = {
        path.relative_to(APP).as_posix()
        for path in APP.rglob("*.py")
        if OFFLINE_ONLY & {module.split(".")[0] for module in imported_modules(ast.parse(path.read_text(encoding="utf-8")))}
    }
    assert {path for path in offenders if not path.startswith("ingestion/cleaning/")} == set()
    # Y arrancar la aplicación no los carga de forma transitiva.
    assert run_python(f"import sys, app.main, app.services.llm_service; print([m for m in {sorted(OFFLINE_ONLY)!r} if m in sys.modules])") == "[]"
