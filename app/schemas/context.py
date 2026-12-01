"""Modelos de los datos de referencia, del bloque de contexto y de su presupuesto de tokens."""

from pydantic import BaseModel, ConfigDict, Field


class RateCardEntry(BaseModel):
    role: str
    rate_eur_hour: float = Field(gt=0)
    min_eur_hour: float = Field(gt=0)
    max_eur_hour: float = Field(gt=0)


class ContextBlock(BaseModel):
    """Lo estable del CAG: la tabla de tarifas y los ejemplos fijos, tal cual van al prompt."""

    model_config = ConfigDict(frozen=True)  # Se comparte entre llamadas (lru_cache): nadie lo modifica.

    static_text: str
    examples_text: str

    @property
    def text(self) -> str:
        return f"{self.static_text}\n\n{self.examples_text}".strip()


class TokenBlock(BaseModel):
    name: str
    tokens: int


class TokenBudget(BaseModel):
    blocks: list[TokenBlock]
    total_input: int
    reserved_output: int
    safety_margin: int
    window: int
    fits: bool
    exact: bool
    per_thousand_calls: int
    cacheable_tokens: int

    def tokens_of(self, name: str) -> int:
        return next((block.tokens for block in self.blocks if block.name == name), 0)
