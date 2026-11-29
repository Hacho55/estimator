"""Contratos de la evaluación de recuperación (sesión 7, F4). No llevan texto: se pueden versionar."""

from __future__ import annotations

from pydantic import BaseModel, ConfigDict, Field


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


class EvalFingerprint(_Strict):
    """Dos ejecuciones solo se comparan si coinciden corpus, preguntas y presupuestos."""

    corpus: str
    questions: str
    budgets: list[int]
    k: int
    depth: int


class QuestionResult(_Strict):
    id: str
    first_hit: int | None = Field(default=None, ge=1)  # Posición del primer acierto entre lo recuperado.
    hit_at: dict[int, bool]  # Presupuesto de contexto en tokens → acierto.
    precision: float | None = Field(default=None, ge=0, le=1)  # Solo con relevancia por etiqueta.


class RetrievalRun(_Strict):
    name: str
    corpus_name: str
    retriever: str
    strategy: str
    fingerprint: EvalFingerprint
    chunks: int
    questions: list[QuestionResult]

    @property
    def answered(self) -> int:
        return len(self.questions)

    def hit_rate(self, budget: int) -> float:
        return sum(q.hit_at[budget] for q in self.questions) / self.answered if self.questions else 0.0

    @property
    def mrr(self) -> float:
        return sum(1 / q.first_hit for q in self.questions if q.first_hit) / self.answered if self.questions else 0.0

    @property
    def precision(self) -> float | None:
        values = [q.precision for q in self.questions if q.precision is not None]
        return sum(values) / len(values) if values else None

    @property
    def point(self) -> float:
        """Lo que vale una pregunta, en puntos."""
        return 100 / self.answered if self.questions else 0.0


class Baseline(_Strict):
    """Línea base: agregados y qué preguntas acertaba. Sin textos."""

    name: str
    fingerprint: EvalFingerprint
    strategy: str
    retriever: str
    budget: int
    hit_rate: float
    mrr: float
    hits: list[str]
