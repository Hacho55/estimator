"""Parejas de la prueba de cordura de los embeddings (``evals/embedding_pairs.yaml``)."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

Expect = Literal["near", "hard", "far", "open"]


class Pair(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str
    group: str
    expect: Expect
    a: str = Field(min_length=1)
    b: str = Field(min_length=1)


class PairSet(BaseModel):
    model_config = ConfigDict(extra="forbid")

    pairs: list[Pair] = Field(min_length=1)

    @model_validator(mode="after")
    def _coherent(self) -> PairSet:
        ids = [pair.id for pair in self.pairs]
        if len(ids) != len(set(ids)):
            raise ValueError("ids de pareja repetidos")
        for group in {p.group for p in self.pairs if p.expect in ("hard", "far")}:
            if sum(p.group == group and p.expect == "near" for p in self.pairs) != 1:
                raise ValueError(f"el grupo {group} necesita una sola pareja cercana con la que comparar")
        return self

    @property
    def texts(self) -> list[str]:
        return list(dict.fromkeys(text for pair in self.pairs for text in (pair.a, pair.b)))
