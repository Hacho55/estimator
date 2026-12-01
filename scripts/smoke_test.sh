#!/usr/bin/env bash
# Prueba local contra el LLM real. No se ejecuta en CI.
# Uso: ./scripts/smoke_test.sh [base_url]
# Con AUTH_MODE=jwt, /sessions exige un JWT del backend de negocio: TOKEN=<jwt> ./scripts/smoke_test.sh
set -euo pipefail

BASE="${1:-http://127.0.0.1:8000}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TRANSCRIPT="$(cat "$ROOT/data/transcripcion_reunion.md")"

echo "== health =="
curl --fail --silent "$BASE/health"
echo

echo "== context =="
curl --fail --silent "$BASE/context" | python3 -m json.tool | head -n 40
echo

post_estimate() {
  python3 - "$BASE" "$TRANSCRIPT" << 'PY'
import json, os, sys, urllib.request

class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Con TOKEN no se sigue una redirección: urllib copiaría Authorization a otro dominio."""

    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(NoRedirect)

base, transcript = sys.argv[1], sys.argv[2]
body = json.dumps({"description": transcript}).encode()
headers = {"Content-Type": "application/json"}
if os.environ.get("TOKEN"):
    headers["Authorization"] = f"Bearer {os.environ['TOKEN']}"
request = urllib.request.Request(f"{base}/estimate", data=body, headers=headers)
with OPENER.open(request, timeout=120) as response:
    payload = json.load(response)
usage = payload["usage"]
print(
    f"model={payload['model']} provider={payload['provider']} "
    f"prompt={payload['prompt_version']} warnings={len(payload['warnings'])} "
    f"in={usage['input_tokens']} cached={usage['cached_tokens']} "
    f"cost={payload['cost_usd']} latency_ms={payload['latency_ms']:.0f} "
    f"trace={payload.get('trace_id')}"
)
PY
}

echo "== estimate 1 =="
post_estimate
echo "== estimate 2 (debería reutilizar caché) =="
post_estimate

echo "== sesión =="
python3 - "$BASE" "$TRANSCRIPT" << 'PY'
import json, os, sys, urllib.request
import uuid

class NoRedirect(urllib.request.HTTPRedirectHandler):
    """Con TOKEN no se sigue una redirección: urllib copiaría Authorization a otro dominio."""

    def redirect_request(self, *args, **kwargs):
        return None


OPENER = urllib.request.build_opener(NoRedirect)

base, transcript = sys.argv[1], sys.argv[2]
token = os.environ.get("TOKEN")


def request(path, *, data=None, headers=None, method=None):
    headers = dict(headers or {})
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(base + path, data=data, headers=headers, method=method)
    with OPENER.open(req, timeout=120) as response:
        return json.load(response)


def turn(session_id, text, **fields):
    """POST multipart /sessions/{id}/estimate: transcript, project_type y detail_level."""
    boundary = uuid.uuid4().hex
    parts = [("transcript", text), *fields.items()]
    body = b"".join(
        f'--{boundary}\r\nContent-Disposition: form-data; name="{name}"\r\n\r\n{value}\r\n'.encode()
        for name, value in parts
    ) + f"--{boundary}--\r\n".encode()
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    return request(f"/sessions/{session_id}/estimate", data=body, headers=headers, method="POST")


session = request("/sessions", data=b"{}", headers={"Content-Type": "application/json"}, method="POST")
session_id = session["session_id"]
first = turn(session_id, transcript, project_type="web_saas", detail_level="medium")
print(f"turno 1 kind={first['kind']} cached={first['usage']['cached_tokens']}")
second = turn(session_id, "Sube el diseño a 60 horas y añade una fase de testing.")
print(f"turno 2 kind={second['kind']} cached={second['usage']['cached_tokens']}")
third = turn(session_id, "¿Cuál sería el equipo ideal para esto?")
print(f"turno 3 kind={third['kind']} message={third.get('message')}")
PY
