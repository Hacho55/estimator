"""Mensaje de chat que viaja al modelo. El estado de la conversación vive en las sesiones."""

from typing import Literal

from pydantic import BaseModel


class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str
    kind: str | None = None
    anchor: bool = False
