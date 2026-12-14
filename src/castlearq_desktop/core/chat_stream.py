"""Reader for Core B2-R1 native observed GGUF pilot events."""

import json
from collections.abc import Callable
from typing import BinaryIO

PILOT_MODEL = "qwen3.8-27b"
PILOT_CONTENT_ID = "e00082f779fa385cee8c68a3ec8833a75778cc87272240b942f74e0b8243e520"
PILOT_CONTEXT = 16384
PILOT_MAX_TOKENS = 1536

MAX_LINE_BYTES = 8192
MAX_STREAM_BYTES = 8 * 1024 * 1024
MAX_TEXT_BYTES = 1024 * 1024
ERROR_CODES = frozenset({
    "CHAT_TURN_INTERRUPTED", "CHAT_OBSERVED_AUTHORIZATION_FAILED",
    "CHAT_STREAM_INVALID", "CHAT_STREAM_BACKPRESSURE", "EXECUTION_FAILED",
})


class InvalidChatStream(ValueError):
    """The stream ended without a trustworthy terminal."""


class ChatStreamRejected(Exception):
    """Core sent an explicit terminal error."""


def _parse_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise InvalidChatStream("Campo repetido")
        result[key] = value
    return result


def read_turn(
    body: BinaryIO, operation_id: str, before: int, maximum: int,
    on_delta: Callable[[str], None], before_read: Callable[[], None] = lambda: None,
) -> tuple[str, int, int]:
    """Return only committed text, turn count and generated tokens."""
    counted_bytes = 0
    text_bytes = 0
    started = False
    deltas = []
    while counted_bytes < MAX_STREAM_BYTES:
        before_read()
        event = body.readline(MAX_LINE_BYTES + 1)
        before_read()
        data = body.readline(MAX_LINE_BYTES + 1)
        before_read()
        blank = body.readline(MAX_LINE_BYTES + 1)
        counted_bytes += len(event) + len(data) + len(blank)
        if (
            counted_bytes > MAX_STREAM_BYTES or not event.startswith(b"event: ")
            or not data.startswith(b"data: ") or blank != b"\n"
            or not event.endswith(b"\n") or not data.endswith(b"\n")
            or max(len(event), len(data)) > MAX_LINE_BYTES
        ):
            raise InvalidChatStream("Marco SSE incompleto o inválido")
        try:
            payload = json.loads(data[6:-1].decode("utf-8"), object_pairs_hook=_parse_object)
        except (UnicodeError, ValueError) as error:
            raise InvalidChatStream("Datos SSE inválidos") from error
        if not isinstance(payload, dict) or payload.get("operation_id") != operation_id:
            raise InvalidChatStream("Operación SSE distinta")
        kind = event[7:-1]
        if kind == b"start" and not started:
            count = payload.get("turn_count_before")
            if type(count) is not int or count != before:
                raise InvalidChatStream("Conteo inicial distinto")
            started = True
        elif kind == b"delta" and started:
            seq, text = payload.get("seq"), payload.get("text")
            if (
                type(seq) is not int or seq != len(deltas) + 1
                or payload.get("provisional") is not True or not isinstance(text, str) or not text
            ):
                raise InvalidChatStream("Fragmento provisional inválido")
            try:
                text_bytes += len(text.encode("utf-8"))
            except UnicodeError as error:
                raise InvalidChatStream("Texto SSE inválido") from error
            if text_bytes > MAX_TEXT_BYTES:
                raise InvalidChatStream("Respuesta SSE demasiado grande")
            deltas.append(text)
            on_delta(text)
        elif kind == b"commit" and started:
            count, tokens = payload.get("turn_count"), payload.get("generated_tokens")
            if (
                type(count) is not int or count != before + 1 or type(tokens) is not int
                or not 1 <= tokens <= maximum or payload.get("finish_reason") != "stop" or not deltas
            ):
                raise InvalidChatStream("Confirmación SSE inválida")
            return "".join(deltas), count, tokens
        elif kind == b"error" and started:
            code = payload.get("error_code")
            if payload.get("committed") is not False or not isinstance(code, str) or code not in ERROR_CODES:
                raise InvalidChatStream("Error terminal SSE inválido")
            raise ChatStreamRejected(code)
        else:
            raise InvalidChatStream("Evento SSE fuera de secuencia")
    raise InvalidChatStream("Flujo SSE demasiado grande")
