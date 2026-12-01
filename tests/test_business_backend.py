"""Backend de negocio: JWT del usuario con su tier y la API interna solo con el token de servicio."""

from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import get_settings
from app.errors import AuthenticationError
from app.security.caller import caller_from_token
from business_backend.config import get_business_settings

SECRET = "k" * 40
INTERNAL = "i" * 40
ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def backend(monkeypatch, tmp_path):
    monkeypatch.setenv("BUSINESS_DB_PATH", str(tmp_path / "business.db"))
    monkeypatch.setenv("AI_SERVICE_SECRET", SECRET)
    monkeypatch.setenv("BUSINESS_INTERNAL_TOKEN", INTERNAL)
    get_business_settings.cache_clear()
    from business_backend.main import app

    with TestClient(app) as client:
        yield client
    get_business_settings.cache_clear()


def _login(backend, user_id: str) -> dict:
    response = backend.post("/api/auth/demo-login", json={"user_id": user_id})
    assert response.status_code == 200
    return response.json()


def test_login_token_is_accepted_by_the_estimator(backend, monkeypatch) -> None:
    monkeypatch.setenv("AUTH_MODE", "jwt")
    get_settings.cache_clear()
    body = _login(backend, "u-exec")
    caller = caller_from_token(body["token"])
    assert caller.user_id == "u-exec" and caller.tier.value == "executive"


def test_tier_changes_in_the_backend_and_comes_back_signed(backend, monkeypatch) -> None:
    monkeypatch.setenv("AUTH_MODE", "jwt")
    get_settings.cache_clear()
    token = _login(backend, "u-dev")["token"]
    changed = backend.patch("/api/me/tier", json={"tier": "executive"}, headers={"Authorization": f"Bearer {token}"})
    assert changed.status_code == 200
    assert caller_from_token(changed.json()["token"]).tier.value == "executive"
    assert {user["id"]: user["tier"] for user in backend.get("/api/users").json()}["u-dev"] == "executive"


def test_a_token_signed_with_another_secret_is_rejected_by_the_estimator(backend, monkeypatch) -> None:
    monkeypatch.setenv("AUTH_MODE", "jwt")
    monkeypatch.setenv("AI_SERVICE_SECRET", "z" * 40)
    get_settings.cache_clear()
    get_business_settings.cache_clear()
    token = backend.post("/api/auth/demo-login", json={"user_id": "u-pm"}).json()["token"]
    monkeypatch.setenv("AI_SERVICE_SECRET", "y" * 40)
    get_settings.cache_clear()
    with pytest.raises(AuthenticationError):
        caller_from_token(token)


def test_unknown_user_and_unknown_tier_are_rejected(backend) -> None:
    assert backend.post("/api/auth/demo-login", json={"user_id": "nadie"}).status_code == 404
    token = _login(backend, "u-dev")["token"]
    bad = backend.patch("/api/me/tier", json={"tier": "ceo"}, headers={"Authorization": f"Bearer {token}"})
    assert bad.status_code == 422


def test_internal_api_requires_the_service_token(backend) -> None:
    assert backend.get("/api/internal/budgets").status_code == 401
    user_token = _login(backend, "u-dev")["token"]  # Un token de usuario no vale para la API interna.
    assert backend.get("/api/internal/budgets", headers={"Authorization": f"Bearer {user_token}"}).status_code == 401
    assert backend.get("/api/internal/budgets", headers={"Authorization": f"Bearer {INTERNAL}"}).status_code == 200


def test_the_estimator_never_imports_the_business_backend() -> None:
    offenders = [
        str(path.relative_to(ROOT))
        for path in (ROOT / "app").rglob("*.py")
        if "business_backend" in path.read_text(encoding="utf-8")
    ]
    assert offenders == []


def test_tier_change_rejects_tokens_without_exp_or_sub(backend) -> None:
    import jwt as pyjwt

    no_exp = pyjwt.encode({"sub": "u-dev", "tier": "pm", "aud": "estimador"}, SECRET, algorithm="HS256")
    no_sub = pyjwt.encode({"tier": "pm", "aud": "estimador", "exp": 4_102_444_800}, SECRET, algorithm="HS256")
    for token in (no_exp, no_sub):
        response = backend.patch("/api/me/tier", json={"tier": "pm"}, headers={"Authorization": f"Bearer {token}"})
        assert response.status_code == 401
