import pytest

from app.config import APP_VERSION


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "healthy"
    assert body["version"] == APP_VERSION
    assert body["model"] == "openrouter/openai/gpt-4o-mini"


@pytest.mark.parametrize("path", ["/estimate/stream", "/sessions"])
def test_local_front_origin_can_call_the_api(client, path):
    for origin in ("http://127.0.0.1:3000", "http://localhost:3001"):
        response = client.options(
            path,
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "content-type,authorization",
            },
        )
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == origin
        assert "DELETE" in response.headers["access-control-allow-methods"]
        assert "authorization" in response.headers["access-control-allow-headers"].lower()


EXPECTED_ROUTES = {
    ("GET", "/health"),
    ("POST", "/estimate"),
    ("POST", "/estimate/stream"),
    ("POST", "/estimate/preview"),
    ("POST", "/estimate/from-transcript"),
    ("POST", "/sessions"),
    ("GET", "/sessions/{session_id}"),
    ("POST", "/sessions/{session_id}/estimate"),
    ("POST", "/ingestion/runs"),
    ("GET", "/ingestion/jobs/{job_id}"),
    ("POST", "/embeddings/ingest"),
    ("POST", "/search"),
}


def test_api_surface_is_exactly_the_published_routes():
    from app.main import app

    # Swagger no lista las rutas ocultas (include_in_schema=False); por eso RETIRED_ROUTES las pide por HTTP.
    served = {(method.upper(), path) for path, methods in app.openapi()["paths"].items() for method in methods}
    assert served == EXPECTED_ROUTES
    assert not any(path.startswith("/api/") for _method, path in served)


RETIRED_ROUTES = [
    ("POST", "/api/v1/estimate"),
    ("POST", "/api/v2/estimate"),
    ("POST", "/api/v1/estimate/stream"),
    ("POST", "/api/v1/estimate/preview"),
    ("POST", "/api/v2/estimate/preview"),
    ("POST", "/api/v1/conversations/x/messages"),
    ("POST", "/api/v2/conversations/x/messages"),
    ("GET", "/api/v2/conversations/x"),
    ("POST", "/api/v2/estimate/stream"),
    ("POST", "/api/v1/conversations"),
    ("POST", "/api/v2/conversations"),
    ("GET", "/api/v2/prompts"),
    ("GET", "/api/v1/context"),
    ("GET", "/context"),
    ("POST", "/api/v2/ingestion/runs"),
    ("GET", "/api/v2/ingestion/jobs/x"),
]


@pytest.mark.parametrize(("method", "path"), RETIRED_ROUTES)
def test_retired_routes_answer_404(client, method, path):
    response = client.request(method, path, json={"description": "x" * 60})
    assert response.status_code == 404, (method, path, response.status_code)
