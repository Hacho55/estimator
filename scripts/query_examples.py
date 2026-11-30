"""Ejercicio de la sesión 8: ingesta idempotente y búsqueda semántica por HTTP (``POST /embeddings/ingest`` y ``POST /search``).

    uv run python scripts/query_examples.py [--output output_examples.txt]
    docker compose run --rm ai_service python query_examples.py

Por defecto monta la app en el mismo proceso con ``httpx.ASGITransport``, sin el lifespan; solo va por red a la URL que se
indique en ``ESTIMATOR_BASE_URL`` (p. ej. ``http://localhost:8000``), porque le envía el token de ingesta y los documentos
(la ingesta no necesita Presidio; la búsqueda sí, y lo carga en la primera consulta). Llama al modelo de
embeddings (céntimos). Necesita ``INGESTION_SERVICE_TOKEN`` (≥ 32 caracteres) y, si el corpus no existe, ``PSEUDONYM_HASH_SALT``.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import subprocess
import sys
import time
from collections import defaultdict
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.config import get_settings  # noqa: E402
from app.rag.chunking.source import best_budget  # noqa: E402
from app.schemas.ingestion import Document  # noqa: E402

CORPUS_FILE = "historical_budgets.jsonl"
CANDIDATES: tuple[str, ...] = ()  # Nada de sondear: el token y los documentos solo van a una URL elegida a mano.
DUPLICATE = "Document already ingested"
KNOWN_ERRORS = frozenset(
    {"not_in_corpus", "index_identity_mismatch", "ingest_conflict", "forget_pending", "corpus_not_registered",
     "embedding_unavailable", "pii_unavailable", "validation_error", "unauthorized", "ingestion_disabled"}
)
PLAIN_HTTP_HOSTS = frozenset({"localhost", "127.0.0.1", "::1", "ai_service"})
PREVIEW_CHARS = 120
K = 5

QUERIES: tuple[tuple[str, str], ...] = (
    ("Componente directo conocido (sanity check)", "App móvil de gestión de citas para una cadena de clínicas con cumplimiento del RGPD"),
    ("Reformulación semántica", "aplicación para que los pacientes reserven consulta médica desde el teléfono"),
    ("Dominio distinto (no está en el corpus)", "videojuego multijugador de estrategia para consolas"),
    ("Consulta ambigua", "integración con un sistema externo"),
    ("Consulta muy específica", "migración de un monolito a microservicios con Kubernetes"),
    ("Enunciado · componente directo", "REST API development with JWT authentication for financial sector"),
    ("Enunciado · reformulación semántica", "secure backend service with token-based access control for banking applications"),
    ("Enunciado · dominio distinto", "mobile application for restaurant reservations"),
    ("Enunciado · consulta ambigua", "integration with external system"),
    ("Enunciado · consulta muy específica", "migration from monolith to microservices architecture using Kubernetes"),
)


class ScriptError(RuntimeError):
    """Algo impide seguir: el mensaje sale por stderr y el código de salida es 1."""


def pick_documents(documents: Sequence[Document]) -> list[Document]:
    """Un documento por original (``source_id``): el de mayor autoridad, con el criterio del troceado."""
    groups: dict[str, list[Document]] = defaultdict(list)
    for document in documents:
        groups[document.metadata.source_id].append(document)
    return [best_budget(groups[key]) for key in sorted(groups)]


def read_corpus(directory: Path) -> list[Document]:
    """Lee el JSONL del histórico; si falta, lo genera con la ingesta offline."""
    path = directory / CORPUS_FILE
    if not path.is_file():
        print(f"No existe {path}: se genera con la ingesta offline.", flush=True)
        done = subprocess.run([sys.executable, "-m", "app.ingestion.run", "historical_budgets"], cwd=ROOT, check=False)  # noqa: S603
        if done.returncode != 0 or not path.is_file():
            raise ScriptError(
                "No se pudo generar el corpus (`python -m app.ingestion.run historical_budgets`): revisa PSEUDONYM_HASH_SALT en `.env`."
            )
    with path.open(encoding="utf-8", newline="") as handle:
        documents = [Document.model_validate_json(line) for line in handle if line.strip()]
    if not documents:
        raise ScriptError(f"{path} está vacío.")
    return documents


def diagnose(response: httpx.Response) -> str:
    """Solo el estado y, si es uno de nuestros códigos, su ``error``; nunca ``detail`` ni texto libre del servidor."""
    parts = [f"HTTP {response.status_code}"]
    try:
        body = response.json()
    except ValueError:
        return f"{parts[0]} (cuerpo no JSON)"
    if isinstance(body, dict):
        if isinstance(body.get("error"), str) and body["error"] in KNOWN_ERRORS:
            parts.append(f"error={body['error']}")
        elif body.get("detail") == DUPLICATE:
            parts.append(f"detail={DUPLICATE}")
    return " ".join(parts)


def check_base_url(base_url: str) -> None:
    """El token y los documentos solo viajan por https, salvo a la propia máquina o al servicio de compose."""
    if not base_url:
        return
    parts = urlsplit(base_url)
    if parts.username or parts.password or parts.query or parts.fragment:
        raise ScriptError("ESTIMATOR_BASE_URL no admite credenciales ni parámetros: se imprimirían en la salida.")
    if parts.scheme == "https" and parts.hostname:
        return
    if parts.scheme == "http" and parts.hostname in PLAIN_HTTP_HOSTS:
        return
    raise ScriptError("ESTIMATOR_BASE_URL debe ser https://, o http:// solo para localhost, 127.0.0.1, ::1 o ai_service.")


def is_duplicate(response: httpx.Response) -> bool:
    """Solo el 409 literal de duplicado; cualquier otro conflicto es un fallo."""
    if response.status_code != 409:
        return False
    try:
        body = response.json()
    except ValueError:
        return False
    return isinstance(body, dict) and body.get("detail") == DUPLICATE and isinstance(body.get("document_id"), int) and not isinstance(
        body["document_id"], bool
    )


async def ingest_all(client: httpx.AsyncClient, documents: Sequence[Document], token: str) -> dict[str, int]:
    """``POST /embeddings/ingest`` por documento: 200 es nuevo, el 409 literal es «ya ingerido», lo demás aborta."""
    if len(token) < 32:
        raise ScriptError("Falta INGESTION_SERVICE_TOKEN (mínimo 32 caracteres) en el entorno o en `.env`.")
    started, new, existing, chunks = time.perf_counter(), 0, 0, 0
    for document in documents:
        body = {"source_path": document.id, "document_type": "historical_budget", "content": document.model_dump(mode="json")}
        response = await client.post("/embeddings/ingest", json=body, headers={"Authorization": f"Bearer {token}"})
        if response.status_code == 200:
            new, chunks = new + 1, chunks + int(response.json()["chunks_created"])
        elif is_duplicate(response):
            existing += 1
        else:
            raise ScriptError(f"La ingesta de {document.id} falló: {diagnose(response)}")
    return {"new": new, "existing": existing, "chunks": chunks, "seconds": round(time.perf_counter() - started, 1)}


def one_line(text: str, limit: int = PREVIEW_CHARS) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1].rstrip() + "…"


def format_query(number: int, angle: str, query: str, response: dict) -> str:
    """Cabecera de la consulta y una línea por resultado."""
    lines = [f"[{number}] {angle} · «{query}» · search_time_ms={response['search_time_ms']}"]
    for result in response["results"]:
        lines.append(
            f"    chunk_id={result['chunk_id']} distance={result['distance']:.4f} chunk_type={result['chunk_type']} "
            f"{one_line(result['content'])}"
        )
    if not response["results"]:
        lines.append("    (sin resultados)")
    return "\n".join(lines)


async def search_all(client: httpx.AsyncClient, queries: Sequence[tuple[str, str]], jwt: str = "") -> list[str]:
    headers = {"Authorization": f"Bearer {jwt}"} if jwt else {}
    blocks = []
    for number, (angle, query) in enumerate(queries, start=1):
        response = await client.post("/search", json={"query": query, "k": K}, headers=headers)
        if response.status_code != 200:
            raise ScriptError(f"La consulta {number} falló: {diagnose(response)}")
        blocks.append(format_query(number, angle, query, response.json()))
    return blocks


async def _responds(url: str) -> bool:
    try:
        async with httpx.AsyncClient(base_url=url, timeout=3.0, trust_env=url.startswith("https")) as probe:
            return (await probe.get("/health")).status_code == 200
    except httpx.HTTPError:
        return False


@asynccontextmanager
async def connect(base_url: str = "", candidates: Sequence[str] = CANDIDATES) -> AsyncIterator[tuple[httpx.AsyncClient, str]]:
    """Cliente HTTP hacia el API accesible o, si no hay ninguno, hacia la app en el mismo proceso."""
    check_base_url(base_url)
    found = None
    for url in [base_url] if base_url else candidates:
        if await _responds(url):
            found = url
            break
    if found:
        async with httpx.AsyncClient(base_url=found, timeout=120.0, trust_env=found.startswith("https")) as client:
            yield client, f"servidor {found}"
        return
    if base_url:
        raise ScriptError(f"ESTIMATOR_BASE_URL={base_url} no responde en /health.")
    from app.main import app  # Sin lifespan: la primera búsqueda carga Presidio.

    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://estimator", timeout=120.0) as client:
        yield client, "en proceso (ASGITransport)"


async def run(output: Path | None, *, base_url: str = "", candidates: Sequence[str] = CANDIDATES) -> list[str]:
    settings = get_settings()
    token = settings.INGESTION_SERVICE_TOKEN.get_secret_value().strip()
    if len(token) < 32:
        raise ScriptError("Falta INGESTION_SERVICE_TOKEN (mínimo 32 caracteres) en el entorno o en `.env`.")
    documents = pick_documents(read_corpus(Path(settings.INGESTION_DOCUMENTS_DIR)))
    async with connect(base_url, candidates) as (client, mode):
        lines = [f"Modo: {mode}", f"Documentos a ingerir: {len(documents)} (uno por original)"]
        summary = await ingest_all(client, documents, token)
        lines.append(
            f"Ingesta: {summary['new']} nuevos, {summary['existing']} ya ingeridos, {summary['chunks']} chunks creados, {summary['seconds']} s"
        )
        lines += ["", *[block + "\n" for block in await search_all(client, QUERIES, os.environ.get("ESTIMATOR_JWT", ""))]]
    text = "\n".join(lines).rstrip() + "\n"
    print(text, end="")
    if output is not None:
        output.write_text(text, encoding="utf-8")
    return lines


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--output", type=Path, default=None, help="además de imprimir, escribe la salida en este fichero (UTF-8)")
    args = parser.parse_args(argv)
    try:
        asyncio.run(run(args.output, base_url=os.environ.get("ESTIMATOR_BASE_URL", "").strip()))
    except ScriptError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
