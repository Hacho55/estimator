"""Selección del historial que cabe en la ventana, con dos anclas."""

from __future__ import annotations

from app.errors import ContextBudgetExceededError
from app.schemas.conversation import ChatMessage
from app.tokens import count_tokens

ESTIMATION_KINDS = {"estimation", "estimation_update"}


def select_history(
    messages: list[ChatMessage],
    *,
    max_turns: int,
    room_tokens: int,
) -> tuple[list[ChatMessage], int]:
    """Devuelve los mensajes que caben y cuántos pares se descartaron.

    El primer par (la transcripción) y el último par que contiene una estimación
    no se descartan. Si ni esas anclas caben, la petición no se envía.
    """
    if not messages:
        return [], 0
    usable = messages[: len(messages) - (len(messages) % 2)]
    pairs = [(usable[index], usable[index + 1]) for index in range(0, len(usable), 2)]
    if not pairs:
        return [], 0

    anchor_indexes = {0}
    last_estimation = 0
    for index, pair in enumerate(pairs):
        if pair[1].kind in ESTIMATION_KINDS:
            last_estimation = index
    anchor_indexes.add(last_estimation)

    tail = set(range(max(0, len(pairs) - max_turns), len(pairs)))
    selected = [index for index in range(len(pairs)) if index in anchor_indexes or index in tail]

    def weight(indexes: list[int]) -> int:
        return count_tokens("\n".join(message.content for index in indexes for message in pairs[index]))

    while weight(selected) > room_tokens and any(index not in anchor_indexes for index in selected):
        for index in list(selected):
            if index not in anchor_indexes:
                selected.remove(index)
                break

    if weight(selected) > room_tokens:
        raise ContextBudgetExceededError(
            "La transcripción y la última estimación ya no caben en la ventana de contexto. "
            "Crea una sesión nueva con POST /sessions."
        )

    kept: list[ChatMessage] = []
    for index in selected:
        kept.extend(pairs[index])
    return kept, len(pairs) - len(selected)
