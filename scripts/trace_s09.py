"""Pre-work de la sesión 9: trace de una transcripción por el sistema tal como está (embedding y ``POST /search``).

    uv run python scripts/trace_s09.py [examples/transcripts/02_ambiguous.txt] [--output experiments/s09-trace/02_ambiguous.json] [--probe-k 50]

Solo es un cliente: no cambia el servicio. Paso 1, embebe la transcripción entera con el mismo modelo y el mismo tachado de PII
que usa ``/search`` (``redact_pii`` + ``llm_client.embed_many``). Paso 2, llama a ``POST /search`` con la transcripción entera y,
como el contrato admite 2000 caracteres, también con sus primeros 2000. Por defecto monta la app en el mismo proceso
(``ESTIMATOR_BASE_URL`` para ir por red; el paso 1 usa siempre el modelo configurado aquí). Llama al modelo de embeddings
(céntimos). La salida guarda la consulta sin tachar y los chunks tal como llegan: es para material sintético, no para transcripciones
reales ni para un histórico privado.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import math
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.privacy.detector import redact_pii  # noqa: E402
from app.schemas.vector_search import SearchRequest  # noqa: E402
from app.services import llm_client  # noqa: E402
from scripts.query_examples import ScriptError, connect, diagnose  # noqa: E402

DEFAULT_TRANSCRIPT = ROOT / "examples" / "transcripts" / "02_ambiguous.txt"
QUERY_LIMIT = SearchRequest.model_fields["query"].metadata[0].max_length  # El límite del contrato, no una copia.
K = 5


async def embed_transcript(text: str) -> dict:
    """Paso 1: el vector de la transcripción entera, tachada como la tacharía ``/search``."""
    redacted, entities, engine = await asyncio.to_thread(redact_pii, text)
    if engine != "presidio":  # Como /search (503 pii_unavailable): con el respaldo de regex un nombre saldría al proveedor.
        raise ScriptError("Presidio no está disponible: no se envía la transcripción al modelo de embeddings.")
    batch = await llm_client.embed_many([redacted])
    vector = batch.vectors[0]
    return {
        "pii_engine": engine,
        "pii_entities": sorted(set(entities)),
        "chars": len(text),
        "model": batch.identity.model,
        "dimensions": len(vector),
        "norm": round(math.sqrt(sum(value * value for value in vector)), 6),
        "first_component": vector[0],
        "last_component": vector[-1],
        "input_tokens": batch.input_tokens,
        "cost_usd": batch.cost_usd,
    }


async def search(client, query: str, jwt: str, k: int = K) -> dict:
    """Paso 2: la respuesta cruda de ``POST /search``; si no es 200, el estado y el cuerpo de error."""
    headers = {"Authorization": f"Bearer {jwt}"} if jwt else {}
    response = await client.post("/search", json={"query": query, "k": k}, headers=headers)
    if response.status_code == 200:
        return {"status": 200, "body": response.json()}
    body = response.json() if response.headers.get("content-type", "").startswith("application/json") else None
    return {"status": response.status_code, "summary": diagnose(response), "body": body}


def compact(result: dict) -> list[dict] | dict:
    """Una línea por resultado: dónde queda cada presupuesto más allá del top-5."""
    if result["status"] != 200:
        return result
    return [
        {"rank": rank, "chunk_id": item["chunk_id"], "document_id": item["document_id"], "chunk_type": item["chunk_type"],
         "distance": round(item["distance"], 4), "title": item["metadata"].get("title"), "sector": item["metadata"].get("sector"),
         "component": item["metadata"].get("component"), "hours": item["metadata"].get("hours")}
        for rank, item in enumerate(result["body"]["results"], start=1)
    ]


async def run(transcript: Path, output: Path | None, probe_k: int = 0) -> dict:
    text = transcript.read_text(encoding="utf-8")
    label = transcript.relative_to(ROOT).as_posix() if transcript.is_relative_to(ROOT) else transcript.name  # Sin rutas locales.
    trace: dict = {"transcript": label, "query_limit": QUERY_LIMIT}
    trace["step1_embedding"] = await embed_transcript(text)
    async with connect(os.environ.get("ESTIMATOR_BASE_URL", "").strip()) as (client, mode):
        trace["mode"] = mode
        jwt = os.environ.get("ESTIMATOR_JWT", "")
        trace["step2_search_full"] = await search(client, text, jwt)
        trace["step2_search_first_chars"] = await search(client, text[:QUERY_LIMIT], jwt)
        top = trace["step2_search_first_chars"]
        if top["status"] != 200 or not top["body"]["results"]:
            raise ScriptError(f"La búsqueda recortada no devolvió resultados ({top.get('summary', 'HTTP 200 sin resultados')}): no se guarda nada.")
        if probe_k:
            probe = await search(client, text[:QUERY_LIMIT], jwt, probe_k)
            if probe["status"] != 200 or not probe["body"]["results"]:
                reason = probe.get("summary", "HTTP 200 sin resultados")
                raise ScriptError(f"El sondeo con k={probe_k} no devolvió resultados ({reason}): no se guarda nada.")
            trace[f"probe_top{probe_k}"] = compact(probe)
    rendered = json.dumps(trace, ensure_ascii=False, indent=2) + "\n"
    print(rendered, end="")
    if output is not None:
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(rendered, encoding="utf-8")
    return trace


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("transcript", nargs="?", type=Path, default=DEFAULT_TRANSCRIPT)
    parser.add_argument("--output", type=Path, default=None, help="además de imprimir, guarda el JSON en este fichero")
    parser.add_argument("--probe-k", type=int, default=0, help="además, la misma búsqueda con este k (máx. 50), resumida")
    args = parser.parse_args(argv)
    try:
        asyncio.run(run(args.transcript.resolve(), args.output, args.probe_k))
    except ScriptError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
