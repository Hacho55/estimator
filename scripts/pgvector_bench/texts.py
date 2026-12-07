"""Textos del banco y su embedding: chunks sintéticos de nuestro dominio, embedder falso y embedder de pago con caché y tope.

El embedder falso es gratis y determinista, pero sus vectores no comparten la geometría del corpus: lo que se mida con ellos
ejercita el banco y no sostiene ninguna decisión (el directo: «random vectors would be useless here»). El de pago solo llama
a la API con ``allow_spend``; lo ya pagado queda en una caché local y repetir no vuelve a pagar.
"""

from __future__ import annotations

import asyncio
import hashlib
import math
import random
import re
import sqlite3
import sys
from array import array
from collections.abc import Awaitable, Callable, Sequence
from contextlib import closing
from pathlib import Path

import numpy as np

DIMENSIONS = 1536
FAKE_WARNING = (
    "AVISO: embedder falso. Sus vectores salen de un hash del texto y no comparten la geometría de un modelo real: "
    "recall, latencias y recomendaciones de esta corrida NO sirven para decidir nada; solo prueban el banco."
)
API_BATCH = 500  # Como el directo: lotes de 500 textos por llamada.

# --- Chunks sintéticos -----------------------------------------------------------------------------------------------

PHASES = ("análisis funcional", "diseño UX/UI", "arquitectura", "desarrollo backend", "desarrollo frontend", "integraciones",
          "pruebas y QA", "despliegue", "migración de datos", "formación y soporte")
ROLES = ("jefe de proyecto", "analista funcional", "arquitecto de software", "desarrollador backend", "desarrollador frontend",
         "desarrollador móvil", "diseñador UX", "ingeniero QA", "ingeniero DevOps", "científico de datos")
TECHNOLOGIES = ("Python", "FastAPI", "Django", "Java", "Spring Boot", "Node.js", "React", "Angular", "Vue", "Flutter",
                "Kotlin", "Swift", "PostgreSQL", "MongoDB", "Redis", "Kafka", "Kubernetes", "Docker", "AWS", "Azure",
                "SAP", "Salesforce", "HubSpot", "Power BI", "Elasticsearch")
SECTORS = ("banca", "seguros", "salud", "retail", "logística", "educación", "administración pública", "energía",
           "turismo", "industria", "telecomunicaciones", "inmobiliario")
PROJECTS = ("portal de clientes", "app móvil de reservas", "plataforma de comercio electrónico", "intranet corporativa",
            "cuadro de mando analítico", "integración con el ERP", "API de pagos", "sistema de gestión documental",
            "CRM a medida", "plataforma de formación online", "motor de recomendaciones", "gestor de incidencias")
SCOPES = ("autenticación con SSO", "panel de administración", "notificaciones push", "informes exportables a PDF",
          "pasarela de pago", "multidioma", "cumplimiento del RGPD", "alta disponibilidad", "migración desde el sistema legado",
          "firma electrónica", "búsqueda avanzada", "integración con terceros por API REST", "accesibilidad WCAG 2.1",
          "modo sin conexión", "auditoría de accesos")
TEMPLATES = (
    "Fase de {phase} del {project} para el sector {sector}: {role} durante {hours} horas con {tech1} y {tech2}. Alcance: {scope}.",
    "Componente «{scope}» en un {project} ({sector}). Lo asume un {role}, {hours} h, sobre {tech1}; fase de {phase}.",
    "{project} para una empresa de {sector}. Partida de {phase}: {hours} horas de {role} usando {tech1} y {tech2}, incluye {scope}.",
    "Estimación de {hours} horas para {phase} ({role}). Proyecto: {project}, sector {sector}. Tecnologías: {tech1}, {tech2}. Alcance: {scope}.",
    "En el {project} del sector {sector}, la fase de {phase} suma {hours} horas de {role}; se apoya en {tech1} y cubre {scope}.",
)


def generator_version() -> str:
    """Huella del generador (plantillas y vocabulario): si cambian, los mismos ``seed`` y ``count`` dan otros textos."""
    parts = (PHASES, ROLES, TECHNOLOGIES, SECTORS, PROJECTS, SCOPES, TEMPLATES)
    return hashlib.sha256("\x1e".join("\x1f".join(part) for part in parts).encode("utf-8")).hexdigest()[:16]


def synthetic_texts(count: int, seed: int) -> list[str]:
    """``count`` textos distintos de presupuesto, deterministas con ``seed``. Los primeros n no cambian al pedir más."""
    if count < 0:
        raise ValueError("el número de textos no puede ser negativo")
    rng = random.Random(seed)
    seen: set[str] = set()
    texts: list[str] = []
    attempts = 0
    while len(texts) < count:
        attempts += 1
        if attempts > count * 50 + 1000:
            raise RuntimeError("las plantillas no dan tantos textos distintos")
        tech1, tech2 = rng.sample(TECHNOLOGIES, 2)
        text = rng.choice(TEMPLATES).format(
            phase=rng.choice(PHASES), role=rng.choice(ROLES), sector=rng.choice(SECTORS), project=rng.choice(PROJECTS),
            scope=rng.choice(SCOPES), tech1=tech1, tech2=tech2, hours=rng.randrange(8, 401, 4),
        )
        if text not in seen:
            seen.add(text)
            texts.append(text)
    return texts


QUERY_SEED_OFFSET = 1_000_003  # Las consultas sintéticas salen de otra semilla: no dependen del tamaño del corpus.


def synthetic_queries(count: int, seed: int, exclude: set[str]) -> list[str]:
    """``count`` textos de consulta con las mismas plantillas, iguales a cualquier escala y que no están en el corpus (``exclude``)."""
    pool = synthetic_texts(count * 2 + 100, seed + QUERY_SEED_OFFSET)
    chosen = [text for text in pool if text not in exclude][:count]
    if len(chosen) < count:
        raise RuntimeError("no hay bastantes consultas sintéticas fuera del corpus")
    return chosen


# --- Embedder falso --------------------------------------------------------------------------------------------------

_TOKEN = re.compile(r"\w+", re.UNICODE)


class FakeEmbedder:
    """Vector determinista y de norma 1 derivado del hash de cada palabra (bolsa de palabras con hashing). Gratis y sin red."""

    kind = "fake"
    label = "fake"

    def __init__(self, dimensions: int = DIMENSIONS) -> None:
        self.dimensions = dimensions
        self._tokens: dict[str, np.ndarray] = {}

    def _token(self, token: str) -> np.ndarray:
        vector = self._tokens.get(token)
        if vector is None:
            seed = int.from_bytes(hashlib.sha256(token.encode("utf-8")).digest()[:8], "big")
            vector = np.random.default_rng(seed).standard_normal(self.dimensions).astype(np.float32)
            self._tokens[token] = vector
        return vector

    def vector(self, text: str) -> np.ndarray:
        tokens = _TOKEN.findall(text.lower()) or [text]
        total = np.sum([self._token(token) for token in tokens], axis=0, dtype=np.float64)
        return (total / np.linalg.norm(total)).astype(np.float32)

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros((0, self.dimensions), dtype=np.float32)
        return np.stack([self.vector(text) for text in texts])


# --- Embedder de pago, con caché y tope de gasto ---------------------------------------------------------------------


class SpendRefused(RuntimeError):
    """Faltan vectores que habría que pagar y no se pasó ``--allow-spend``."""


class VectorCache:
    """Caché local de vectores (SQLite): clave sha256(modelo, dimensiones, texto). No guarda el texto."""

    def __init__(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / "vectors.sqlite3"
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS vectors (key TEXT PRIMARY KEY, dimensions INTEGER NOT NULL, vector BLOB NOT NULL)")

    @staticmethod
    def key(model: str, dimensions: int, text: str) -> str:
        return hashlib.sha256(f"{model}\x00{dimensions}\x00{text}".encode()).hexdigest()

    def has_many(self, keys: Sequence[str]) -> set[str]:
        """Qué claves están, sin leer los vectores (por lotes): para contar lo que falta no hace falta cargar los blobs."""
        present: set[str] = set()
        with closing(sqlite3.connect(self.path)) as db:
            for start in range(0, len(keys), 500):
                part = list(keys[start : start + 500])
                marks = ",".join("?" * len(part))
                present.update(key for (key,) in db.execute(f"SELECT key FROM vectors WHERE key IN ({marks})", part))  # noqa: S608
        return present

    def get_many(self, keys: Sequence[str]) -> dict[str, np.ndarray]:
        found: dict[str, np.ndarray] = {}
        with closing(sqlite3.connect(self.path)) as db:
            for start in range(0, len(keys), 500):
                part = list(keys[start : start + 500])
                marks = ",".join("?" * len(part))
                for key, blob in db.execute(f"SELECT key, vector FROM vectors WHERE key IN ({marks})", part):  # noqa: S608
                    found[key] = np.frombuffer(blob, dtype=np.float32).copy()
        return found

    def put_many(self, items: dict[str, Sequence[float]]) -> None:
        rows = [(key, len(vector), array("f", vector).tobytes()) for key, vector in items.items()]
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executemany("INSERT OR REPLACE INTO vectors VALUES (?, ?, ?)", rows)


# Precio ESTIMADO de text-embedding-3-small que ya usa el proyecto (docs/plan-session-7.md: «≈ 0,002 USD (a 0,02 USD/M)»). No es
# el de la factura: el coste real lo da LiteLLM en cada respuesta, y se va sumando contra el tope durante la corrida.
EMBEDDING_PRICE_USD_PER_MTOK = 0.02


def check_cap(max_spend_usd: float | None) -> float:
    """El tope tiene que ser un número finito y positivo (``nan`` o ``inf`` desactivarían todas las comparaciones)."""
    if max_spend_usd is None or not math.isfinite(max_spend_usd) or max_spend_usd <= 0:
        raise SpendRefused(f"--max-spend-usd tiene que ser un número finito y positivo: {max_spend_usd!r}")
    return max_spend_usd


EmbedMany = Callable[[list[str]], Awaitable[tuple[list[list[float]], int, float | None]]]


async def _project_embed_many(texts: list[str]) -> tuple[list[list[float]], int, float | None]:
    """El embedding del proyecto (``llm_client.embed_many``, vía LiteLLM). Solo se importa si hay que pagar."""
    from app.services.llm_client import embed_many

    batch = await embed_many(texts)
    return batch.vectors, batch.input_tokens, batch.cost_usd


def count_tokens(texts: Sequence[str]) -> int:
    """Tokens del modelo de embeddings (``cl100k_base``, ``app/rag/tokens.py``)."""
    from app.rag.tokens import count_tokens as tokens

    return sum(tokens(text) for text in texts)


class PaidEmbedder:
    """Embedding real (``text-embedding-3-small`` del proyecto) con caché, tope de gasto y permiso explícito.

    Sin ``allow_spend`` solo sirve lo ya cacheado. Con él, antes de cada llamada comprueba que lo gastado más lo que costaría
    ese lote (tokens × precio estimado) no pasa de ``max_spend_usd``; lo gastado es el coste que devuelve LiteLLM o, si no
    llega, la estimación. Después de cada lote, si lo gastado (real o estimado) ya pasa del tope, lo marca (``cap_exceeded``),
    avisa por stderr y no llama más.
    """

    kind = "openai"

    def __init__(self, *, model: str, dimensions: int, cache_dir: Path, allow_spend: bool, max_spend_usd: float | None = None,
                 price_usd_per_mtok: float = EMBEDDING_PRICE_USD_PER_MTOK, embed_many: EmbedMany | None = None) -> None:
        if allow_spend or max_spend_usd is not None:
            check_cap(max_spend_usd)
        self.model, self.dimensions, self.allow_spend = model, dimensions, allow_spend
        self.max_spend_usd, self.price = max_spend_usd, price_usd_per_mtok
        self.cache = VectorCache(cache_dir)
        self._embed_many = embed_many or _project_embed_many
        self.api_calls = 0
        self.api_texts = 0
        self.api_tokens = 0
        self.cached_texts = 0
        self.known_cost_usd = 0.0
        self.unknown_cost_calls = 0
        self.spent_usd = 0.0  # Coste conocido o, si falta, estimado: lo que cuenta contra el tope.
        self.cap_exceeded = False
        # Un solo bucle para todas las llamadas: el cliente del proyecto queda atado al bucle donde se creó.
        self._loop: asyncio.AbstractEventLoop | None = None

    @property
    def label(self) -> str:
        return f"openai:{self.model}"

    def cost(self, tokens: int) -> float:
        return tokens * self.price / 1_000_000

    def pending(self, texts: Sequence[str]) -> list[str]:
        """Textos distintos que faltan en la caché (habría que pagarlos). Solo lee las claves, no los vectores."""
        unique = {self.cache.key(self.model, self.dimensions, text): text for text in texts}
        found = self.cache.has_many(sorted(unique))
        return [text for key, text in unique.items() if key not in found]

    def missing(self, texts: Sequence[str]) -> int:
        return len(self.pending(texts))

    def estimate(self, texts: Sequence[str]) -> dict[str, float | int]:
        """Lo que costaría embeber ``texts``: cuántos faltan, sus tokens y el coste a precio del proyecto."""
        pending = self.pending(texts)
        tokens = count_tokens(pending)
        return {"texts": len(set(texts)), "missing_texts": len(pending), "missing_tokens": tokens,
                "estimated_cost_usd": round(self.cost(tokens), 6), "estimated_price_usd_per_mtok": self.price,
                "max_spend_usd": self.max_spend_usd}

    def check_budget(self, texts: Sequence[str]) -> dict[str, float | int]:
        """Estimación previa a cualquier llamada; ``SpendRefused`` si falta permiso o si pasa del tope."""
        estimate = self.estimate(texts)
        if estimate["missing_texts"] and not self.allow_spend:
            raise SpendRefused(f"faltan {estimate['missing_texts']} vectores en la caché (≈ {estimate['estimated_cost_usd']:.4f} USD): "
                               "repite con --allow-spend y --max-spend-usd si quieres gastarlo.")
        if self.allow_spend and estimate["estimated_cost_usd"] > self.max_spend_usd:
            raise SpendRefused(f"la estimación ({estimate['estimated_cost_usd']:.4f} USD, {estimate['missing_tokens']} tokens) "
                               f"pasa del tope de {self.max_spend_usd} USD")
        return estimate

    def embed(self, texts: Sequence[str]) -> np.ndarray:
        keys = [self.cache.key(self.model, self.dimensions, text) for text in texts]
        found = self.cache.get_many(keys)
        missing = {key: text for key, text in zip(keys, texts, strict=True) if key not in found}
        self.cached_texts += len(texts) - len(missing)
        if missing and not self.allow_spend:
            raise SpendRefused(
                f"faltan {len(missing)} vectores que habría que pagar al proveedor de embeddings; "
                "repite con --allow-spend y --max-spend-usd si quieres gastarlo (lo pagado queda en la caché)."
            )
        pending = list(missing.items())
        for start in range(0, len(pending), API_BATCH):
            if self.cap_exceeded:
                raise SpendRefused(f"el gasto ya pasó del tope de {self.max_spend_usd} USD: no se llama más (lo pagado queda en la caché)")
            part = pending[start : start + API_BATCH]
            texts_part = [text for _, text in part]
            next_cost = self.cost(count_tokens(texts_part))
            if self.spent_usd + next_cost > self.max_spend_usd:
                raise SpendRefused(f"el siguiente lote llevaría el gasto a {self.spent_usd + next_cost:.4f} USD, por encima del tope de "
                                   f"{self.max_spend_usd} USD (lo pagado hasta ahora queda en la caché)")
            if self._loop is None:
                self._loop = asyncio.new_event_loop()
            vectors, tokens, cost = self._loop.run_until_complete(self._embed_many(texts_part))
            if len(vectors) != len(part) or any(len(vector) != self.dimensions for vector in vectors):
                raise RuntimeError("el proveedor devolvió un número de vectores o una dimensión inesperados")
            self.api_calls += 1
            self.api_texts += len(part)
            self.api_tokens += tokens
            if cost is None:
                self.unknown_cost_calls += 1
                self.spent_usd += self.cost(tokens)
            else:
                self.known_cost_usd += cost
                self.spent_usd += cost
            batch = {key: vector for (key, _), vector in zip(part, vectors, strict=True)}
            self.cache.put_many(batch)  # Lo pagado se guarda en cuanto llega: un fallo después no lo pierde.
            found.update({key: np.asarray(vector, dtype=np.float32) for key, vector in batch.items()})
            self._check_after_batch()
        if not texts:
            return np.zeros((0, self.dimensions), dtype=np.float32)
        return np.stack([found[key] for key in keys])

    def _check_after_batch(self) -> None:
        """Lo real (LiteLLM) y lo estimado (tokens × precio estimado): si cualquiera pasa del tope, también en el último lote."""
        spent = max(self.spent_usd, self.cost(self.api_tokens))
        if spent > self.max_spend_usd and not self.cap_exceeded:
            self.cap_exceeded = True
            print(f"\n!!! TOPE DE GASTO SUPERADO: {spent:.6f} USD (real o estimado) > {self.max_spend_usd} USD. "
                  "No se harán más llamadas. !!!\n", file=sys.stderr, flush=True)

    def usage(self) -> dict[str, float | int | bool]:
        return {"api_calls": self.api_calls, "api_texts": self.api_texts, "api_tokens": self.api_tokens, "cached_texts": self.cached_texts,
                "known_cost_usd": round(self.known_cost_usd, 6), "calls_without_cost": self.unknown_cost_calls,
                "spent_usd": round(self.spent_usd, 6), "estimated_cost_usd": round(self.cost(self.api_tokens), 6),
                "estimated_price_usd_per_mtok": self.price, "max_spend_usd": self.max_spend_usd, "cap_exceeded": self.cap_exceeded}
