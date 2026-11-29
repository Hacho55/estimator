"""Guardrails de entrada y salida. Cada control declara política y qué hace al disparar.

Modo ``log`` (defecto): se registra y no se bloquea en políticas ``exception``.
Los ``filter`` aplican siempre porque no rechazan la petición.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

import structlog

from app.config import get_settings
from app.observability import log_event, record_scores
from app.schemas.estimation import Estimation, ValidationIssue
from app.services.errors import InputRejectedError

log = structlog.get_logger(__name__)

Policy = Literal["exception", "fix_retry", "filter", "log"]

INJECTION_PATTERNS = (
    re.compile(r"ignora(?:\s+las)?\s+instrucciones\s+anteriores", re.IGNORECASE),
    re.compile(r"ignore\s+previous", re.IGNORECASE),
    re.compile(r"you\s+are\s+now", re.IGNORECASE),
    re.compile(r"system\s+prompt", re.IGNORECASE),
    re.compile(r"</project_description>", re.IGNORECASE),
    re.compile(r"</user_message>", re.IGNORECASE),
    re.compile(r"<system>", re.IGNORECASE),
)

EMAIL_RE = re.compile(r"[\w.+-]+@[\w.-]+\.\w+")
PHONE_RE = re.compile(r"(?:\+\d{1,3}[\s-]?)?(?:\d[\s-]?){8,}\d")
IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{10,30}\b", re.IGNORECASE)
DNI_RE = re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}[-\s]?[A-Z]\b", re.IGNORECASE)  # 12345678Z, 12.345.678-Z
NIE_RE = re.compile(r"\b[XYZ][-\s]?\d\.?\d{3}\.?\d{3}[-\s]?[A-Z]\b", re.IGNORECASE)  # X1234567L, X-1.234.567-L

_PRESIDIO = None
_PRESIDIO_TRIED = False


@dataclass(frozen=True)
class Guardrail:
    name: str
    policy: Policy
    description: str


PROMPT_INJECTION = Guardrail(
    name="prompt_injection",
    policy="exception",
    description="Patrones de inyección o etiquetas del prompt en la entrada.",
)
DYNAMIC_INJECTION = Guardrail(
    name="dynamic_context_injection",
    policy="log",
    description=(
        "Patrones de inyección en adjuntos o resultados de herramientas. Solo se registra: "
        "ese texto va delimitado y declarado como dato, y rechazar un PDF del cliente por "
        "una frase no ayuda al usuario."
    ),
)
PII_INPUT = Guardrail(
    name="pii_input",
    policy="filter",
    description="Tacha datos personales en la entrada antes del modelo y de la caché.",
)
OUT_OF_SCOPE = Guardrail(
    name="out_of_scope",
    policy="filter",
    description="Si no es estimable, vacía tareas, fases y totales.",
)
PII_OUTPUT = Guardrail(
    name="pii_output",
    policy="filter",
    description="Tacha datos personales en los textos de la estimación.",
)


def _emit(guardrail: Guardrail, *, mode: str, fired: bool, **extra) -> None:
    log_event(
        "guardrail_triggered",
        name=guardrail.name,
        policy=guardrail.policy,
        mode=mode,
        fired=fired,
        **extra,
    )
    if fired:
        record_scores({f"guardrail.{guardrail.name}": 1.0})


def _issue(code: str, message: str, field: str | None = None) -> ValidationIssue:
    return ValidationIssue(code=code, severity="info", message=message, field=field)


def detect_prompt_injection(text: str) -> str | None:
    for pattern in INJECTION_PATTERNS:
        if pattern.search(text):
            return pattern.pattern
    return None


def _regex_redact(text: str) -> tuple[str, list[str]]:
    """Respaldo por patrones. Los identificadores largos van antes que el teléfono: si no, la
    regex de teléfono se come los dígitos de un IBAN o de un DNI."""
    found: list[str] = []
    for pattern, token, label in (
        (EMAIL_RE, "<EMAIL>", "EMAIL"),
        (IBAN_RE, "<IBAN>", "IBAN"),
        (DNI_RE, "<DNI>", "DNI"),
        (NIE_RE, "<DNI>", "NIE"),
        (PHONE_RE, "<TELEFONO>", "PHONE"),
    ):
        cleaned = pattern.sub(token, text)
        if cleaned != text:
            found.append(label)
        text = cleaned
    return text, found


# spaCy en español etiqueta como persona nombres de tecnología ("Kafka", "Docker", "Go"):
# 18 de 94 en la medición de la fase 5. Tacharlos borraría el stack del proyecto, que es la
# señal de la estimación. Una entidad PERSON cuyos tokens están todos aquí no se tacha.
TECH_ALLOW_LIST = frozenset(
    term.casefold()
    for term in (
        "React Angular Vue Svelte Next.js Nuxt Node.js Node Express Django Flask FastAPI Rails "
        "Laravel Spring Kotlin Swift Flutter Native Ionic Java Python Go Rust Ruby PHP TypeScript "
        "JavaScript PostgreSQL MySQL MongoDB Redis Elasticsearch Kafka RabbitMQ Docker Kubernetes "
        "Terraform Ansible Jenkins GitHub GitLab AWS Azure GCP Firebase Supabase Stripe PayPal "
        "Redsys HubSpot Salesforce SAP Odoo Shopify WordPress Magento Figma Jira Slack Twilio "
        "SendGrid Auth0 Keycloak GraphQL Celery Airflow Spark Snowflake Tableau Power BI Looker "
        "OpenAI LangChain Vercel Netlify Heroku Cloudflare Sentry Datadog Grafana Prometheus "
        "Zapier Notion Contentful Strapi Sanity Algolia Mapbox Unity Electron Tauri Expo "
        "Bootstrap Tailwind PyTorch"
    ).split()
)
_TOKEN = re.compile(r"[\w.+#-]+")


def _is_tech_term(span: str) -> bool:
    tokens = [token.casefold().strip(".") for token in _TOKEN.findall(span)]
    return bool(tokens) and all(token in TECH_ALLOW_LIST or f"{token}.js" in TECH_ALLOW_LIST for token in tokens)


CANARY_TEXT = "María López pedirá la demo la semana que viene."
_PII_STATUS: dict = {"engine": "pending", "status": "pending", "reason": ""}


class _PiiInitError(RuntimeError):
    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


def pii_engine_status() -> dict:
    """Estado del motor de PII para /health: presidio ok, o regex degradado con el motivo."""
    return dict(_PII_STATUS)


def _set_status(engine: str, status: str, reason: str = "") -> None:
    _PII_STATUS.update(engine=engine, status=status, reason=reason)


def _presidio_engine():
    """Presidio con spaCy en español, verificado con un canario. ``None`` si no detecta nombres.

    Sin ``NlpEngineProvider`` explícito, Presidio carga el modelo inglés y cada análisis en
    español falla: arrancaba "listo" y solo actuaban las regex (plan sesión 6, §5.2).
    """
    global _PRESIDIO, _PRESIDIO_TRIED
    if _PRESIDIO_TRIED:
        return _PRESIDIO
    _PRESIDIO_TRIED = True
    settings = get_settings()
    try:
        from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer
        from presidio_analyzer.nlp_engine import NlpEngineProvider
        from presidio_anonymizer import AnonymizerEngine
        from presidio_anonymizer.entities import OperatorConfig
        from spacy.util import is_package

        # Sin el modelo, Presidio intenta descargarlo y spaCy sale con SystemExit, que
        # tumbaría el arranque. Se comprueba antes y se degrada a regex con el motivo.
        if not is_package(settings.PRESIDIO_SPACY_MODEL):
            raise _PiiInitError("model_missing")
        provider = NlpEngineProvider(
            nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": "es", "model_name": settings.PRESIDIO_SPACY_MODEL}],
            }
        )
        analyzer = AnalyzerEngine(nlp_engine=provider.create_engine(), supported_languages=["es"])
        dni = PatternRecognizer(
            supported_entity="DNI_NIE",
            patterns=[
                Pattern("dni", r"\b\d{8}[A-Za-z]\b", 0.6),
                Pattern("nie", r"\b[XYZxyz]\d{7}[A-Za-z]\b", 0.6),
            ],
            supported_language="es",
        )
        analyzer.registry.add_recognizer(dni)
        anonymizer = AnonymizerEngine()
        operators = {
            "PERSON": OperatorConfig("replace", {"new_value": "<PERSONA>"}),
            "EMAIL_ADDRESS": OperatorConfig("replace", {"new_value": "<EMAIL>"}),
            "PHONE_NUMBER": OperatorConfig("replace", {"new_value": "<TELEFONO>"}),
            "IBAN_CODE": OperatorConfig("replace", {"new_value": "<IBAN>"}),
            "DNI_NIE": OperatorConfig("replace", {"new_value": "<DNI>"}),
        }
        supported = set(analyzer.get_supported_entities(language="es"))
        operators = {entity: op for entity, op in operators.items() if entity in supported}
        engine = (analyzer, anonymizer, operators)
        # El canario pasa por el mismo camino que una petición (umbral, excepciones, tachado).
        redacted, _entities = _presidio_redact(CANARY_TEXT, engine)
        if "María López" in redacted:
            raise _PiiInitError("canary_failed")
        _PRESIDIO = engine
        _set_status("presidio", "ok")
        log.info("presidio_ready", model=settings.PRESIDIO_SPACY_MODEL, entities=sorted(operators))
    except Exception as exc:  # noqa: BLE001 — degradación visible, no silenciosa
        _PRESIDIO = None
        code = exc.code if isinstance(exc, _PiiInitError) else "init_error"
        _set_status("regex", "degraded", code)  # Código estable en /health; el detalle, al log.
        log.error("presidio_unavailable", reason=code, detail=str(exc), model=settings.PRESIDIO_SPACY_MODEL)
    return _PRESIDIO


def presidio_analyzer():
    """Analizador compartido (online y corpus): una sola configuración de Presidio. ``None`` si degradado."""
    engine = _presidio_engine()
    return engine[0] if engine else None


def is_tech_term(span: str) -> bool:
    """Pública para la seudonimización del corpus: la misma lista de excepciones que el camino online."""
    return _is_tech_term(span)


def warm_up_pii() -> None:
    """Arranque: intenta Presidio una vez. Si queda degradado, /health y el log lo dicen."""
    _presidio_engine()


def _presidio_redact(text: str, engine) -> tuple[str, list[str]]:
    """Regex primero, sobre el texto original; después Presidio sobre lo que queda.

    Así un acierto parcial de Presidio no rompe un email o un IBAN antes de que lo vea la
    regex, y en español nunca se tacha menos que con el respaldo.
    """
    analyzer, anonymizer, operators = engine
    text, regex_entities = _regex_redact(text)
    results = analyzer.analyze(
        text=text,
        language="es",
        entities=list(operators),
        score_threshold=get_settings().PII_SCORE_THRESHOLD,
    )
    results = [
        item for item in results
        if not (item.entity_type == "PERSON" and _is_tech_term(text[item.start : item.end]))
    ]
    if results:
        # Copia: el anonimizador añade una clave DEFAULT al diccionario que recibe.
        text = anonymizer.anonymize(text=text, analyzer_results=results, operators=dict(operators)).text
    return text, sorted({item.entity_type for item in results} | set(regex_entities))


def redact_pii(text: str) -> tuple[str, list[str], str]:
    """Devuelve texto tachado, entidades vistas y motor usado (presidio|regex)."""
    engine = _presidio_engine()
    if engine is not None:
        try:
            redacted, entities = _presidio_redact(text, engine)
            if _PII_STATUS.get("reason") == "analyze_failed":
                _set_status("presidio", "ok")  # Un fallo puntual no deja /health degradado para siempre.
            return redacted, entities, "presidio"
        except Exception as exc:  # noqa: BLE001
            _set_status("regex", "degraded", "analyze_failed")
            log.error("presidio_analyze_failed", detail=str(exc))
    redacted, entities = _regex_redact(text)
    return redacted, entities, "regex"


def guard_input(text: str) -> str:
    """Aplica inyección (exception) y PII (filter). Devuelve el texto a usar aguas abajo."""
    settings = get_settings()
    mode = settings.GUARDRAILS_MODE
    matched = detect_prompt_injection(text)
    if matched:
        _emit(PROMPT_INJECTION, mode=mode, fired=True, pattern=matched)
        if mode == "enforce":
            raise InputRejectedError(
                "La descripción parece intentar cambiar las instrucciones del estimador. "
                "Quita esas frases y vuelve a enviar solo los datos del proyecto."
            )
    else:
        _emit(PROMPT_INJECTION, mode=mode, fired=False)

    redacted, entities, engine = redact_pii(text)
    fired = bool(entities) or redacted != text
    _emit(PII_INPUT, mode=mode, fired=fired, entities=entities, engine=engine)
    return redacted


def guard_dynamic_text(text: str, *, source: str) -> str:
    """Adjuntos y resultados de herramientas: se registra la inyección y se tacha la PII.

    No lanza: el contenido externo es dato (regla 1 de la fase 1), no programa.
    """
    settings = get_settings()
    mode = settings.GUARDRAILS_MODE
    matched = detect_prompt_injection(text)
    _emit(DYNAMIC_INJECTION, mode=mode, fired=bool(matched), pattern=matched, source=source)
    redacted, entities, engine = redact_pii(text)
    _emit(PII_INPUT, mode=mode, fired=bool(entities) or redacted != text, entities=entities, engine=engine, source=source)
    return redacted


def guard_output(estimation: Estimation) -> tuple[Estimation, list[ValidationIssue]]:
    """Filtros de salida: fuera de alcance y PII en textos."""
    settings = get_settings()
    mode = settings.GUARDRAILS_MODE
    warnings: list[ValidationIssue] = []
    data = estimation.model_dump()

    if not estimation.is_estimable:
        _emit(OUT_OF_SCOPE, mode=mode, fired=True)
        data["tasks"] = []
        data["phases"] = []
        data["total_hours"] = 0
        data["total_cost_eur"] = 0
        data["team"] = []
        warnings.append(
            _issue(
                "out_of_scope",
                redact_pii(estimation.not_estimable_reason)[0]
                if estimation.not_estimable_reason
                else "La petición quedó fuera de alcance.",
            )
        )
    else:
        _emit(OUT_OF_SCOPE, mode=mode, fired=False)

    text_fields = [
        ("project_title", data.get("project_title") or ""),
        ("summary", data.get("summary") or ""),
        ("not_estimable_reason", data.get("not_estimable_reason") or ""),
    ]
    changed = False
    entities_seen: list[str] = []
    for field, value in text_fields:
        if not value:
            continue
        redacted, entities, _engine = redact_pii(value)
        if redacted != value:
            data[field] = redacted
            changed = True
            entities_seen.extend(entities)
    for index, task in enumerate(data.get("tasks") or []):
        for key in ("name", "phase", "role"):
            value = str(task.get(key) or "")
            if not value:
                continue
            redacted, entities, _engine = redact_pii(value)
            if redacted != value:
                task[key] = redacted
                changed = True
                entities_seen.extend(entities)
    for member in data.get("team") or []:
        value = str(member.get("role") or "")
        if not value:
            continue
        redacted, entities, _engine = redact_pii(value)
        if redacted != value:
            member["role"] = redacted
            changed = True
            entities_seen.extend(entities)
    for phase in data.get("phases") or []:
        value = str(phase.get("phase") or "")
        if not value:
            continue
        redacted, entities, _engine = redact_pii(value)
        if redacted != value:
            phase["phase"] = redacted
            changed = True
            entities_seen.extend(entities)
    for key in ("assumptions", "risks"):
        items = data.get(key) or []
        new_items = []
        for item in items:
            redacted, entities, _engine = redact_pii(str(item))
            new_items.append(redacted)
            if redacted != item:
                changed = True
                entities_seen.extend(entities)
        data[key] = new_items
    for entry in data.get("phase_assumptions") or []:
        phase_name = str(entry.get("phase") or "")
        if phase_name:
            redacted_phase, entities, _engine = redact_pii(phase_name)
            if redacted_phase != phase_name:
                entry["phase"] = redacted_phase
                changed = True
                entities_seen.extend(entities)
        notes = []
        for item in entry.get("assumptions") or []:
            redacted, entities, _engine = redact_pii(str(item))
            notes.append(redacted)
            if redacted != item:
                changed = True
                entities_seen.extend(entities)
        entry["assumptions"] = notes

    _emit(PII_OUTPUT, mode=mode, fired=changed, entities=sorted(set(entities_seen)))
    if changed:
        warnings.append(_issue("pii_output", "Se tacharon datos personales en la estimación."))

    return Estimation.model_validate(data), warnings
