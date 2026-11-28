"""Transcripciones: formato etiquetado (un turno por línea) o heredado (párrafos).

Cabecera opcional ``# TR-YYYY-NNNN · sector · fecha``. Con el formato etiquetado se genera una
unidad por turno (hablante, rol y marca de tiempo en ``extra``); con el heredado, una por párrafo.
"""

from __future__ import annotations

import re
from datetime import date
from typing import Any

from app.ingestion.loaders.base import Blob
from app.ingestion.parsers.base import ParsedUnit, ParseError, ParseResult, file_identity

_TURN = re.compile(r"^\[(?P<ts>\d{1,2}:\d{2}:\d{2})\]\s+(?P<speaker>[^\[\]():]+?)\s+\((?P<role>[^()]+)\):\s*(?P<text>.*)$")
_HEADER = re.compile(r"^#\s*(?P<id>[^·]+?)\s*·\s*(?P<sector>[^·]+?)\s*·\s*(?P<date>\d{4}-\d{2}-\d{2})\s*$")
MIN_TAGGED_LINES = 3


def parse_header(line: str) -> dict[str, Any] | None:
    match = _HEADER.match(line.strip())
    if match is None:
        return None
    try:
        when = date.fromisoformat(match["date"])
    except ValueError:
        when = None
    return {"id": match["id"].strip(), "sector": match["sector"].strip(), "date": when}


def is_tagged(lines: list[str]) -> bool:
    return sum(1 for line in lines if _TURN.match(line)) >= MIN_TAGGED_LINES


class TranscriptTxtParser:
    name = "transcript_txt"
    version = "1"
    format = "txt"

    def parse(self, blob: Blob) -> ParseResult:
        try:
            text = blob.data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise ParseError("invalid_encoding") from exc
        lines = text.splitlines()
        header = parse_header(lines[0]) if lines else None
        body = lines[1:] if header else lines
        original_id = (header or {}).get("id") or file_identity(blob.path)
        base: dict[str, Any] = {}
        if header:
            base["sector"] = header["sector"]
            base["valid_from"] = header["date"]
        tagged = is_tagged(body)
        units = self._tagged(body, original_id, base) if tagged else self._legacy(body, original_id, base)
        if not units:
            raise ParseError("empty_transcript")
        return ParseResult(units=units)

    @staticmethod
    def _tagged(lines: list[str], original_id: str, base: dict[str, Any]) -> list[ParsedUnit]:
        turns: list[dict[str, Any]] = []
        for line in lines:
            match = _TURN.match(line)
            if match:
                turns.append({"ts": match["ts"], "speaker": match["speaker"].strip(), "role": match["role"].strip(), "text": [match["text"].strip()]})
            elif line.strip() and turns:  # Continuación del turno anterior.
                turns[-1]["text"].append(line.strip())
        units = []
        for number, turn in enumerate(turns, start=1):
            body = " ".join(part for part in turn["text"] if part)
            if not body:
                continue
            extra = {"format": "tagged", "turn": number, "speaker": turn["speaker"], "role": turn["role"], "timestamp": turn["ts"]}
            # El hablante va en el texto para que el retrieval vea quién dice qué; el seudonimizador lo trata como el resto.
            text = f"{turn['speaker']} ({turn['role']}): {body}"
            units.append(ParsedUnit(original_id, f"turn-{number:04d}", text, {**base, "extra": extra}))
        return units

    @staticmethod
    def _legacy(lines: list[str], original_id: str, base: dict[str, Any]) -> list[ParsedUnit]:
        paragraphs = [" ".join(chunk.split()) for chunk in re.split(r"\n\s*\n", "\n".join(lines))]
        return [
            ParsedUnit(original_id, f"turn-{number:04d}", paragraph, {**base, "extra": {"format": "legacy", "turn": number}})
            for number, paragraph in enumerate((p for p in paragraphs if p), start=1)
        ]
