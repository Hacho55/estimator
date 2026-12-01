"""Detector de PII: regex, Presidio con spaCy en español, canario y lista de tecnologías.

Solo detecta y tacha. Qué hacer con lo detectado lo deciden los guardrails (``app/services/guardrails.py``),
las trazas (``app/observability.py``) y la seudonimización del corpus (``app/ingestion/pii/``).
"""

from __future__ import annotations

import re
import threading

import structlog

from app.config import get_settings

log = structlog.get_logger(__name__)

EMAIL_RE = re.compile(r"[\w.+-]+@[\w.-]+\.\w+")
PHONE_RE = re.compile(r"(?:\+\d{1,3}[\s-]?)?(?:\d[\s-]?){8,}\d")
IBAN_RE = re.compile(r"\b[A-Z]{2}\d{2}[A-Z0-9]{10,30}\b", re.IGNORECASE)
DNI_RE = re.compile(r"\b\d{2}\.?\d{3}\.?\d{3}[-\s]?[A-Z]\b", re.IGNORECASE)  # 12345678Z, 12.345.678-Z
NIE_RE = re.compile(r"\b[XYZ][-\s]?\d\.?\d{3}\.?\d{3}[-\s]?[A-Z]\b", re.IGNORECASE)  # X1234567L, X-1.234.567-L

_PRESIDIO = None
_PRESIDIO_TRIED = False
_PRESIDIO_LOCK = threading.Lock()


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


# spaCy también toma por persona un imperativo con pronombre pegado al empezar frase («Dímelo»,
# «Confírmame», «Coméntamelo»): el modelo cierra así sus respuestas y salía «<PERSONA> y reajusto».
# Lista cerrada de verbos, no una regla por terminación: «Ángela» o «Rómulo» también acaban en -la/-lo.
# Solo se aplica al texto que escribe el modelo (``keep_imperatives``): en lo que entra, una forma
# rara que coincida (un nombre como «Dila») se tacha igual.
_IMPERATIVE_WITH_CLITIC = re.compile(
    r"(?:d[ií]|d[ií]g[ae]|conf[ií]rm[ae]|ind[ií]c[ae]|com[eé]nt[ae]|av[ií]s[ae]|cu[eé]nt[ae]|acl[aá]r[ae]"
    r"|expl[ií]c[ae]|p[aá]s[ae]|env[ií][ae]|m[aá]nd[ae]|comp[aá]rt[ae]|det[aá]ll[ae]|especif[ií]c[ae]"
    r"|prec[ií]s[ae]|concr[eé]t[ae]|escr[ií]b[ae]|resp[oó]nd[ae])"
    r"(?:(?:me|te|se|nos)(?:lo|la|los|las|le|les)?|lo|la|los|las|le|les)",
    re.IGNORECASE,
)


def _is_imperative_with_clitic(span: str) -> bool:
    return _IMPERATIVE_WITH_CLITIC.fullmatch(span.strip()) is not None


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
    global _PRESIDIO_TRIED
    if not _PRESIDIO_TRIED:
        with _PRESIDIO_LOCK:  # Quien llega durante la carga espera: no puede tomar por caído un motor que aún arranca.
            if not _PRESIDIO_TRIED:
                try:
                    _load_presidio()
                finally:
                    _PRESIDIO_TRIED = True
    return _PRESIDIO


def _load_presidio() -> None:
    global _PRESIDIO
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


def _presidio_redact(text: str, engine, *, keep_imperatives: bool = False) -> tuple[str, list[str]]:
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
        if not (
            item.entity_type == "PERSON"
            and (
                _is_tech_term(text[item.start : item.end])
                or (keep_imperatives and _is_imperative_with_clitic(text[item.start : item.end]))
            )
        )
    ]
    if results:
        # Copia: el anonimizador añade una clave DEFAULT al diccionario que recibe.
        text = anonymizer.anonymize(text=text, analyzer_results=results, operators=dict(operators)).text
    return text, sorted({item.entity_type for item in results} | set(regex_entities))


def redact_pii(text: str, *, keep_imperatives: bool = False) -> tuple[str, list[str], str]:
    """Devuelve texto tachado, entidades vistas y motor usado (presidio|regex).

    ``keep_imperatives`` solo para la salida del modelo: no tacha «Dímelo» o «Confírmame».
    """
    engine = _presidio_engine()
    if engine is not None:
        try:
            redacted, entities = _presidio_redact(text, engine, keep_imperatives=keep_imperatives)
            if _PII_STATUS.get("reason") == "analyze_failed":
                _set_status("presidio", "ok")  # Un fallo puntual no deja /health degradado para siempre.
            return redacted, entities, "presidio"
        except Exception as exc:  # noqa: BLE001
            _set_status("regex", "degraded", "analyze_failed")
            log.error("presidio_analyze_failed", detail=str(exc))
    redacted, entities = _regex_redact(text)
    return redacted, entities, "regex"
