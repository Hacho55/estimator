"""Estimación de un turno: /estimate con y sin formulario, versión de prompt y contrato."""

from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.config import get_settings
from app.context.preprocessing import get_context_block
from app.schemas.estimation import (
    DetailLevel,
    DraftTask,
    DraftTeamMember,
    FormEstimationRequest,
    OutputFormat,
    ProjectType,
)
from app.services.prompt_builder import build_messages, prompt_version, system_text_of
from app.state.response_cache import cache_key
from tests.llm_fakes import estimation_turn

TRANSCRIPTION = DESCRIPTION = (
    "En la reunión con el equipo de marketing, el cliente explicó que necesita una landing "
    "con formulario de contacto, integración con HubSpot y una sección de blog. "
    "El diseño ya existe en Figma y el plazo ideal es de cuatro semanas."
)


def test_estimate_returns_markdown_and_metadata(client, fake_llm):
    response = client.post("/estimate", json={"description": TRANSCRIPTION})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["estimation"].startswith("## Estimación:")
    assert body["model"] == "openrouter/openai/gpt-4o-mini"
    assert body["provider"] == "openai"
    assert body["gateway"] == "litellm"
    assert body["estimation_structured"]["total_hours"] == 100
    assert body["prompt_version"].startswith("v1-")
    assert "inv-2024" in body["context"]["examples"]
    assert body["token_budget"]["fits"] is True
    assert body["usage"]["input_tokens"] == 1200
    assert response.headers["x-request-id"]
    assert fake_llm["calls"][0]["name"] == "generate-estimate"


def test_short_description_is_rejected(client):
    response = client.post("/estimate", json={"description": "demasiado corta"})
    assert response.status_code == 422


def test_repair_then_success(client, fake_llm):
    fake_llm["scripts"][:] = [
        {"content": "esto no es json", "finish_reason": "stop"},
        {"content": estimation_turn(), "finish_reason": "stop", "input_tokens": 100, "output_tokens": 50},
    ]
    response = client.post("/estimate", json={"description": TRANSCRIPTION})
    assert response.status_code == 200, response.text
    assert response.json()["usage"]["input_tokens"] == 1300
    assert [call["name"] for call in fake_llm["calls"]] == ["generate-estimate", "repair-estimate"]


def test_answer_is_rejected_on_single_turn(client, fake_llm):
    fake_llm["scripts"][:] = [
        {"content": estimation_turn("answer"), "finish_reason": "stop"},
        {"content": estimation_turn("answer"), "finish_reason": "stop"},
    ]
    response = client.post("/estimate", json={"description": TRANSCRIPTION})
    assert response.status_code == 502
    assert response.json()["error"] == "invalid_llm_output"


def test_truncated_output(client, fake_llm):
    fake_llm["scripts"][:] = [{"content": "{", "finish_reason": "length"}]
    response = client.post("/estimate", json={"description": TRANSCRIPTION})
    assert response.status_code == 502
    assert response.json()["error"] == "llm_output_truncated"


def test_budget_overflow_returns_413(client, fake_llm, monkeypatch):
    monkeypatch.setattr(get_settings(), "MODEL_CONTEXT_WINDOW", 100)
    response = client.post("/estimate", json={"description": TRANSCRIPTION})
    assert response.status_code == 413
    assert response.json()["error"] == "context_budget_exceeded"
    assert fake_llm["calls"] == []


def test_preview_is_development_only(client, monkeypatch):
    ok = client.post("/estimate/preview", json={"description": TRANSCRIPTION})
    assert ok.status_code == 200
    assert "<project_description>" in ok.json()["messages"][-1]["content"]
    monkeypatch.setattr(get_settings(), "APP_ENV", "production")
    hidden = client.post("/estimate/preview", json={"description": TRANSCRIPTION})
    assert hidden.status_code == 404
    unknown_version = client.post(
        "/estimate/preview", params={"prompt_version": "v999"}, json={"description": TRANSCRIPTION}
    )
    assert unknown_version.status_code == 404


def test_context_endpoint_lists_examples_and_cache(client):
    response = client.get("/context")
    assert response.status_code == 200
    body = response.json()
    assert "web-2017" not in body["examples_included"]
    assert any(item["id"] == "web-2017" for item in body["examples_excluded"])
    assert body["prompt_cache_strategy"] == "implicit"
    assert body["text"] is None
    with_text = client.get("/context", params={"include_text": True})
    assert "ESTIMACIÓN DE REFERENCIA" in with_text.json()["text"]


def test_llm_failure_is_a_service_error(client, monkeypatch):
    from app.errors import LLMUnavailableError

    async def explode(*args, **kwargs):
        raise LLMUnavailableError("proxy caído")

    monkeypatch.setattr("app.services.llm_client.complete", explode)
    response = client.post("/estimate", json={"description": TRANSCRIPTION})
    assert response.status_code == 502
    assert response.json()["error"] == "llm_unavailable"


FORM = {
    "description": DESCRIPTION,
    "project_type": "web_saas",
    "detail_level": "medium",
    "output_format": "phases_table",
}


def test_form_request_rejects_unknown_enum():
    with pytest.raises(ValidationError):
        FormEstimationRequest(**{**FORM, "project_type": "erp"})


def test_form_request_rejects_short_description():
    with pytest.raises(ValidationError):
        FormEstimationRequest(**{**FORM, "description": "corta"})


def test_draft_task_rejects_negative_hours():
    with pytest.raises(ValidationError):
        DraftTask(name="x", phase="Frontend", role="frontend", hours=-1, rate_eur=55, cost_eur=0)


def test_draft_task_rejects_dedication_above_one():
    with pytest.raises(ValidationError):
        DraftTeamMember(role="frontend", count=1, dedication=1.5)


def test_estimate_with_form_returns_phases(client, fake_llm):
    response = client.post("/estimate", json=FORM)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["prompt_version"].startswith("v1-")
    phases = body["estimation_structured"]["phases"]
    assert phases
    assert {p["phase"] for p in phases} == {"Frontend", "Backend", "Calidad"}
    frontend = next(p for p in phases if p["phase"] == "Frontend")
    assert frontend["hours"] == 60
    assert frontend["cost_eur"] == 3300
    user = fake_llm["calls"][0]["messages"][-1]["content"]
    assert "<project_type>web saas</project_type>" in user
    assert "<project_description>" in user


def test_estimate_with_v2_prompt(client, fake_llm):
    response = client.post("/estimate", params={"prompt_version": "v2"}, json=FORM)
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["prompt_version"].startswith("v2-")
    system = fake_llm["calls"][0]["messages"][0]["content"]
    if isinstance(system, list):
        system = " ".join(part.get("text", "") for part in system)
    assert "nombra el ejemplo de referencia" in system.lower() or "ejemplo de referencia" in system.lower()


def test_unknown_prompt_version_is_422(client):
    response = client.post("/estimate", params={"prompt_version": "v999"}, json=FORM)
    assert response.status_code == 422
    body = response.json()
    assert body["error"] == "unknown_prompt_version"
    assert "v999" in body["detail"]


def test_unknown_prompt_version_on_stream_is_422(client):
    response = client.post("/estimate/stream", params={"prompt_version": "v999"}, json=FORM)
    assert response.status_code == 422
    assert response.json()["error"] == "unknown_prompt_version"


def test_prompt_versions_have_distinct_hashes_and_cache_keys():
    block = get_context_block(DESCRIPTION)
    settings = get_settings()
    messages_v1 = build_messages(
        DESCRIPTION,
        block,
        prompt_label="v1",
        detail_level=DetailLevel.MEDIUM,
        output_format=OutputFormat.PHASES_TABLE,
        project_type=ProjectType.WEB_SAAS,
    )
    messages_v2 = build_messages(
        DESCRIPTION,
        block,
        prompt_label="v2",
        detail_level=DetailLevel.MEDIUM,
        output_format=OutputFormat.PHASES_TABLE,
        project_type=ProjectType.WEB_SAAS,
    )
    version_v1 = prompt_version(system_text_of(messages_v1), "v1")
    version_v2 = prompt_version(system_text_of(messages_v2), "v2")
    assert version_v1 != version_v2
    assert version_v1.startswith("v1-")
    assert version_v2.startswith("v2-")
    key_v1 = cache_key(
        transcription=DESCRIPTION,
        model=settings.LLM_MODEL,
        temperature=settings.LLM_TEMPERATURE,
        prompt_version=version_v1,
        history=[],
    )
    key_v2 = cache_key(
        transcription=DESCRIPTION,
        model=settings.LLM_MODEL,
        temperature=settings.LLM_TEMPERATURE,
        prompt_version=version_v2,
        history=[],
    )
    assert key_v1 != key_v2


def test_estimate_without_form_uses_defaults(client, fake_llm):
    response = client.post("/estimate", json={"description": DESCRIPTION})
    assert response.status_code == 200, response.text
    assert response.json()["prompt_version"].startswith("v1-")
    assert response.json()["estimation_structured"]["total_hours"] == 100


def test_form_fields_are_optional():
    request = FormEstimationRequest(description=DESCRIPTION)
    assert request.project_type is None and request.detail_level is None and request.output_format is None


def _spy_overrides(monkeypatch) -> list:
    from app.routers import estimations as estimations_router

    seen = []
    real = estimations_router.generate_estimation

    async def spy(description, *, overrides):
        seen.append(overrides)
        return await real(description, overrides=overrides)

    monkeypatch.setattr(estimations_router, "generate_estimation", spy)
    return seen


def test_form_fields_reach_the_prompt_overrides(client, fake_llm, monkeypatch):
    seen = _spy_overrides(monkeypatch)
    body = {
        "description": DESCRIPTION,
        "project_type": "data_pipeline",
        "detail_level": "detailed",
        "output_format": "narrative",
    }
    response = client.post("/estimate", params={"prompt_version": "v2"}, json=body)
    assert response.status_code == 200, response.text
    overrides = seen[0]
    assert overrides.project_type == ProjectType.DATA_PIPELINE
    assert overrides.form_detail_level == DetailLevel.DETAILED
    assert overrides.output_format == OutputFormat.NARRATIVE
    assert overrides.prompt_version == "v2"
    messages = fake_llm["calls"][0]["messages"]
    assert "<project_type>data pipeline</project_type>" in messages[-1]["content"]
    system = messages[0]["content"]
    if isinstance(system, list):
        system = " ".join(part.get("text", "") for part in system)
    assert 'detail_level = "detailed"' in system
    assert 'output_format = "narrative"' in system


def test_partial_form_leaves_the_other_fields_unset(client, fake_llm, monkeypatch):
    seen = _spy_overrides(monkeypatch)
    response = client.post("/estimate", json={"description": DESCRIPTION, "output_format": "line_items"})
    assert response.status_code == 200, response.text
    overrides = seen[0]
    assert overrides.output_format == OutputFormat.LINE_ITEMS
    assert overrides.project_type is None
    assert overrides.form_detail_level is None
    assert overrides.prompt_version == get_settings().LLM_PROMPT_VERSION
