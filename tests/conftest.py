"""Variables de prueba antes de importar la app, y un cliente LLM falso."""

import os

os.environ["LITELLM_API_KEY"] = "test-key"
os.environ["LITELLM_BASE_URL"] = "https://example.invalid"
os.environ["APP_ENV"] = "development"
os.environ["PSEUDONYM_HASH_SALT"] = "sal-solo-para-tests-0123456789-abcdef"
os.environ["LANGFUSE_PUBLIC_KEY"] = ""
os.environ["LANGFUSE_SECRET_KEY"] = ""
os.environ["LANGFUSE_TRACING_ENABLED"] = "false"
os.environ["LLM_MODEL"] = "openrouter/openai/gpt-4o-mini"
os.environ["LLM_FALLBACK_MODEL"] = ""
os.environ["LLM_ROUTING"] = "off"
os.environ["LOG_LEVEL"] = "WARNING"
os.environ["LOG_PROMPTS"] = "false"
os.environ.setdefault("SEMANTIC_CACHE_MODE", "off")
os.environ.setdefault("REDIS_URL", "")
# Los tests nunca tocan la BBDD de desarrollo: TRUNCATE en ella borraría la tabla de
# correspondencias real (y con ella el olvido y la consistencia de los seudónimos).
os.environ["DATABASE_URL"] = os.environ.get(
    "TEST_DATABASE_URL", "postgresql+psycopg://estimador:estimador@localhost:5433/estimador_test"
)

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.main import app
from app.services.llm_client import LLMResult
from app.state.response_cache import clear_response_cache
from app.state.sessions import reset_session_store
from tests.llm_fakes import estimation_turn


@pytest.fixture(autouse=True)
def _clear_settings_cache(monkeypatch, request):
    get_settings.cache_clear()
    clear_response_cache()
    reset_session_store()
    # Evita cargar spaCy en el job principal: la vía regex basta para los tests.
    if "presidio" not in request.keywords:
        import app.privacy.detector as detector

        monkeypatch.setattr(detector, "_PRESIDIO", None)
        monkeypatch.setattr(detector, "_PRESIDIO_TRIED", True)
    yield
    get_settings.cache_clear()
    clear_response_cache()
    reset_session_store()


@pytest.fixture
def client():
    with TestClient(app) as test_client:
        yield test_client


@pytest.fixture
def fake_llm(monkeypatch):
    scripts: list[dict] = [{"content": estimation_turn(), "finish_reason": "stop"}]
    calls: list[dict] = []

    async def complete(messages, response_format, *, name, metadata=None, model=None, estimated_input_tokens=None):
        calls.append({"name": name, "messages": messages, "model": model, "metadata": metadata})
        script = scripts[min(len(calls) - 1, len(scripts) - 1)]
        return LLMResult(
            content=script["content"],
            model=model or "openrouter/openai/gpt-4o-mini",
            finish_reason=script.get("finish_reason", "stop"),
            input_tokens=script.get("input_tokens", 1200),
            output_tokens=script.get("output_tokens", 400),
            total_tokens=script.get("input_tokens", 1200) + script.get("output_tokens", 400),
            cached_tokens=script.get("cached_tokens", 0),
            cache_creation_tokens=None,
            cost_usd=script.get("cost_usd", 0.001),
            latency_ms=script.get("latency_ms", 25),
        )

    monkeypatch.setattr("app.services.llm_client.complete", complete)
    return {"scripts": scripts, "calls": calls}


@pytest.fixture
def presidio_ready(monkeypatch):
    """Búsqueda con el detector disponible, sin cargar spaCy: el tachado real por regex, declarado como Presidio."""
    import app.services.rag_estimator as rag_estimator
    import app.services.vector_search as vector_search
    from app.privacy.detector import _regex_redact

    for module in (vector_search, rag_estimator):
        monkeypatch.setattr(module, "redact_pii", lambda text: (*_regex_redact(text), "presidio"))


TEST_TABLES = "ingestion_jobs, pseudonym_mappings, forget_audit_log, chunks, documents, vector_forget_pending"


def truncate_test_tables(session) -> None:
    """Vacía las tablas solo si la BBDD es de test (nombre terminado en ``_test``)."""
    from sqlalchemy import text

    database = session.execute(text("SELECT current_database()")).scalar_one()
    assert database.endswith("_test"), f"TRUNCATE rechazado fuera de una BBDD de test: {database}"
    session.execute(text(f"TRUNCATE {TEST_TABLES} RESTART IDENTITY"))
    session.commit()


@pytest.fixture(scope="session")
def postgres_test_database():
    """Crea ``*_test`` si falta y aplica las migraciones. Salta si Postgres no responde."""
    from alembic.config import Config
    from sqlalchemy import create_engine, text
    from sqlalchemy.engine import make_url

    from alembic import command
    from app.config import sync_database_url

    url = make_url(sync_database_url(os.environ["DATABASE_URL"]))
    assert url.database and url.database.endswith("_test")
    try:
        admin = create_engine(url.set(database="postgres"), isolation_level="AUTOCOMMIT")
        with admin.connect() as conn:
            exists = conn.execute(text("SELECT 1 FROM pg_database WHERE datname = :n"), {"n": url.database}).first()
            if not exists:
                conn.execute(text(f'CREATE DATABASE "{url.database}"'))
        admin.dispose()
    except Exception as exc:  # noqa: BLE001
        pytest.skip(f"Postgres no disponible: {exc}")
    get_settings.cache_clear()
    command.upgrade(Config("alembic.ini"), "head")
    return url


@pytest.fixture(autouse=True)
def _postgres_marked(request):
    if "postgres" in request.keywords:
        request.getfixturevalue("postgres_test_database")
    yield
