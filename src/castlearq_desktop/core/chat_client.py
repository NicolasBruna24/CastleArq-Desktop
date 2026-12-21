# Copyright 2026 Nicolas Bruna
#
# SPDX-License-Identifier: Apache-2.0
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

"""HTTP client for CastleArq Core's persistent chat API.

Core owns the conversation memory. Desktop never simulates it: it opens a
**real** session on Core (``POST /v1/chat/sessions``), sends one turn at a
time (``POST /v1/chat/sessions/{id}/turns``) and closes the session
(``DELETE /v1/chat/sessions/{id}``). Because the session lives in Core, the
conversation really persists across turns: the second turn sees the first one.

The client is **synchronous** on purpose; the Qt worker that keeps it off
the GUI thread lives in :mod:`castlearq_desktop.core.chat_service`.

Transport is an injectable callable returning ``(status, body_bytes)``. The
default transport uses stdlib ``urllib``: ``httpx`` is NOT declared in
``pyproject.toml`` and new dependencies are not authorized.

Error translation is explicit and total: every HTTP status Core can answer
for these three routes is mapped to one actionable Spanish message. No new
``ErrorCode`` member is introduced: the approved stable code set (DEC-D) is
closed, so a chat failure is reported with its own typed error carrying the
observed status and a short reason, never with an invented code.
"""

from __future__ import annotations

from castlearq_desktop.core import deb_transport


import json
from contextlib import closing
from http.client import HTTPConnection, HTTPException
import re
import time
from urllib.parse import urlsplit
from dataclasses import dataclass
from typing import Any, Callable, Mapping, Optional
from urllib import request as _urllib_request
from urllib.error import HTTPError as _UrllibHTTPError
from urllib.error import URLError as _UrllibURLError

from castlearq_desktop.core.contracts.port_conflict import CORE_HOST
from castlearq_desktop.core.contracts.port_conflict import CORE_PORT

from castlearq_desktop.core.execution_info import ChatExecutionEvidence, GenerationMetrics
from castlearq_desktop.core.chat_stream import ChatStreamRejected, InvalidChatStream, read_turn

__all__ = [
    "CHAT_SESSIONS_PATH",
    "ChatClientError",
    "ChatSessionInfo",
    "ChatTurnResult",
    "CoreChatClient",
    "default_chat_base_url",
    "translate_error",
    "urllib_chat_transport",
]

#: The ratified chat collection route of Core's HTTP API.
CHAT_SESSIONS_PATH = "/v1/chat/sessions"
OBSERVED_GGUF_MODE = "observed_gguf"
OPENVINO_MODE = "openvino"
# Fallback only for older Core versions that do not advertise generation limits.
OBSERVED_CHAT_MIN_TOKENS = 1
OBSERVED_CHAT_MAX_TOKENS = 512
OBSERVED_CHAT_DEFAULT_TOKENS = 32
OBSERVED_OPEN_TIMEOUT_SECONDS = 90.0

#: Timeout for short control requests (session creation / deletion).
CONTROL_TIMEOUT_SECONDS = 30.0

#: Timeout for one turn: a generation may legitimately take minutes.
TURN_TIMEOUT_SECONDS = 600.0

#: Maximum body bytes read from a Core answer (a response may be long).
MAX_BODY_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class ChatGenerationLimits:
    min_tokens: int
    default_max_tokens: int
    max_tokens: int
    scope: str
    context_tokens: int | None = None


LEGACY_CHAT_GENERATION_LIMITS = ChatGenerationLimits(
    OBSERVED_CHAT_MIN_TOKENS, OBSERVED_CHAT_DEFAULT_TOKENS, OBSERVED_CHAT_MAX_TOKENS,
    "legacy_contract",
)


def _parse_generation_limits(raw: object) -> ChatGenerationLimits | None:
    if not isinstance(raw, Mapping):
        return None
    minimum = raw.get("min_tokens")
    default = raw.get("default_max_tokens")
    maximum = raw.get("max_tokens")
    scope = raw.get("scope")
    context = raw.get("context_tokens")
    # QSpinBox takes signed 32-bit bounds.
    if not all(type(value) is int for value in (minimum, default, maximum)):
        return None
    if not 1 <= minimum <= default <= maximum <= 2**31 - 1:
        return None
    if scope == "session_context_ceiling":
        if type(context) is not int or maximum >= context:
            return None
    elif scope != "legacy_contract" or context is not None or maximum > LEGACY_CHAT_GENERATION_LIMITS.max_tokens:
        return None
    return ChatGenerationLimits(minimum, default, maximum, scope, context)


class ChatClientError(Exception):
    """A chat operation that Core refused, or that never reached Core.

    ``status`` is the observed HTTP status and ``reason`` is a local token.
    The UI may also display an approved protocol code, phase and action.
    """

    def __init__(
        self,
        user_message: str,
        *,
        status: Optional[int] = None,
        reason: str = "error",
        detail: Optional[str] = None,
        core_code: Optional[str] = None,
        phase: Optional[str] = None,
        action: Optional[str] = None,
    ) -> None:
        self.user_message = user_message
        self.status = status
        self.reason = reason
        self.detail = detail
        self.core_code = core_code
        self.phase = phase
        self.action = action
        super().__init__(user_message)

    def __str__(self) -> str:
        lines = [self.user_message]
        context = " · ".join(filter(None, (self.phase, self.core_code)))
        if context:
            lines.append(context)
        if self.action:
            lines.append(self.action)
        return "\n".join(lines)


class CoreChatClient:
    """Synchronous client of Core's three chat routes.

    The transport is injectable so tests never open a socket. Every method
    raises :class:`ChatClientError` on any non-success status, and returns a
    typed DTO on success.
    """

    def __init__(
        self,
        base_url: Optional[str] = None,
        *,
        transport: Optional[Callable[..., tuple[int, Optional[bytes]]]] = None,
    ) -> None:
        self._base_url = base_url or default_chat_base_url()
        self._transport = transport or urllib_chat_transport(self._base_url)

    @property
    def base_url(self) -> str:
        """The Core base URL this client talks to."""
        return self._base_url

    # -- routes ------------------------------------------------------------

    def create_session(
        self,
        model_id: str,
        *,
        filename: Optional[str] = None,
        quantization: Optional[str] = None,
        device: Optional[str] = None,
        artifact_id: Optional[str] = None,
        content_id: Optional[str] = None,
        observed_gguf: bool = False,
        openvino: bool = False,
        initial_history: tuple[dict[str, str], ...] | None = None,
        device_fingerprint: str | None = None,
        context_size: int | None = None,
    ) -> ChatSessionInfo:
        """Open a chat session on Core for *model_id*.

        ``filename`` and ``quantization`` are the logical selectors Core
        itself uses to pick the artifact; ``artifact_id`` and ``content_id``
        select one concrete executable artifact when several share the model.
        Desktop passes exactly what Core reported for the selected artifact
        and never invents a path.
        """
        if not isinstance(model_id, str) or not model_id.strip():
            raise ChatClientError(
                "No hay un modelo seleccionado para iniciar el chat.",
                reason="invalid_request",
            )
        payload: dict[str, Any] = {"model_id": model_id}
        if filename:
            payload["filename"] = filename
        if quantization:
            payload["quantization"] = quantization
        if device:
            payload["device"] = device
        if artifact_id:
            payload["artifact_id"] = artifact_id
        if content_id:
            payload["content_id"] = content_id

        vulkan = isinstance(device, str) and re.fullmatch(r"Vulkan[0-9]+", device) is not None
        if observed_gguf:
            if not content_id or (device != "CPU" and not vulkan):
                raise ChatClientError("El chat GGUF observado requiere un dispositivo explícito y content_id.", reason="invalid_request")
            payload["mode"] = OBSERVED_GGUF_MODE
        if openvino:
            if observed_gguf or not artifact_id or not content_id or device not in ("CPU", "GPU") or device_fingerprint is not None:
                raise ChatClientError("OpenVINO requiere identidad exacta y un dispositivo anunciado.", reason="invalid_request")
            payload["mode"] = OPENVINO_MODE
        if initial_history is not None:
            if not (observed_gguf or openvino) or not artifact_id or (vulkan and not device_fingerprint):
                raise ChatClientError("Falta la identidad del modelo o del dispositivo original.", reason="invalid_request")
            payload["initial_history"] = initial_history
        if device_fingerprint is not None:
            payload["device_fingerprint"] = device_fingerprint
        if context_size is not None:
            if not observed_gguf or type(context_size) is not int or context_size <= 0:
                raise ChatClientError("La ventana de contexto debe ser un entero positivo del chat GGUF.", reason="invalid_request")
            payload["context_size"] = context_size
        status, body = self._request(
            "POST", CHAT_SESSIONS_PATH, payload,
            OBSERVED_OPEN_TIMEOUT_SECONDS if observed_gguf or openvino else CONTROL_TIMEOUT_SECONDS,
        )
        if status != 201:
            error = translate_error(status, body, phase="Preparación de sesión")
            if initial_history is not None and error.reason == "context_exceeded":
                raise ChatClientError(
                    "El historial supera la ventana de contexto seleccionada. Elige una ventana mayor.",
                    status=status, reason=error.reason, core_code=error.core_code, phase=error.phase,
                )
            raise error
        data = _decode_body(body)
        if not isinstance(data, Mapping):
            raise ChatClientError(
                "El Core respondió con una sesión de chat ilegible.",
                status=status,
                reason="malformed_response",
            )
        session_id = data.get("session_id")
        if not isinstance(session_id, str) or not session_id:
            raise ChatClientError(
                "El Core respondió sin identificador de sesión de chat.",
                status=status,
                reason="malformed_response",
            )
        if observed_gguf and data.get("mode") != OBSERVED_GGUF_MODE:
            self.delete_session(session_id)
            raise ChatClientError("Core no confirmó el modo de chat GGUF persistente.", reason="observed_unavailable")
        if observed_gguf and vulkan and (data.get("device") != device or data.get("cancel_supported") is not True):
            self.delete_session(session_id)
            raise ChatClientError("Core no confirmó el dispositivo Vulkan y el cierre seguro de la sesión.", reason="observed_unavailable")
        reported_model = data.get("model_id")
        limits = _parse_generation_limits(data.get("generation_limits")) if observed_gguf or openvino else None
        if openvino and (
            data.get("mode") != OPENVINO_MODE or data.get("backend") != OPENVINO_MODE
            or data.get("status") != "ready" or reported_model != model_id
            or data.get("artifact_id") != artifact_id or data.get("content_id") != content_id
            or data.get("device") != device or type(data.get("cancel_supported")) is not bool
            or (device != "CPU" and data.get("cancel_supported") is not False)
            or limits is None or limits.context_tokens is not None
        ):
            self.delete_session(session_id)
            raise ChatClientError("Core no confirmó la sesión OpenVINO solicitada.", reason="openvino_unconfirmed")
        if initial_history is not None:
            restored = data.get("restored_turn_count")
            if (
                type(restored) is not int or restored != len(initial_history) // 2
                or data.get("device") != device or reported_model != model_id
                or (observed_gguf and data.get("cancel_supported") is not True)
            ):
                self.delete_session(session_id)
                raise ChatClientError("Core no confirmó la restauración del historial.", reason="restore_unconfirmed")
        if device_fingerprint is not None and data.get("device_fingerprint") != device_fingerprint:
            self.delete_session(session_id)
            raise ChatClientError("Core no confirmó la identidad del dispositivo Vulkan.", reason="restore_unconfirmed")
        if context_size is not None and (
            type(data.get("context_size")) is not int or data["context_size"] != context_size
            or limits is None or limits.context_tokens != context_size
        ):
            self.delete_session(session_id)
            raise ChatClientError("Core no confirmó la ventana de contexto solicitada.", reason="context_unverified")
        turn_count = data.get("turn_count")
        return ChatSessionInfo(
            session_id=session_id,
            model_id=reported_model if isinstance(reported_model, str) else model_id,
            status=data.get("status") if isinstance(data.get("status"), str) else "",
            turn_count=len(initial_history) // 2 if openvino and initial_history is not None else (
                turn_count if not openvino and isinstance(turn_count, int) else 0
            ),
            cancel_supported=(observed_gguf or (openvino and device == "CPU"))
            and data.get("cancel_supported") is True,
            generation_limits=limits,
            execution_evidence=ChatExecutionEvidence.from_payload(data.get("execution_evidence")) if observed_gguf else None,
            openvino_metrics_supported=(
                openvino and device == "CPU" and data.get("runtime_metrics_supported") is True
            ),
        )

    def send_turn(
        self, session_id: str, prompt: str, *,
        operation_id: Optional[str] = None, max_tokens: int = OBSERVED_CHAT_DEFAULT_TOKENS,
        generation_limits: ChatGenerationLimits | None = None,
        expected_turn_count: int | None = None,
        openvino_metrics: bool = False,
    ) -> ChatTurnResult:
        """Run one turn on an existing session and return Core's answer."""
        if not isinstance(session_id, str) or not session_id:
            raise ChatClientError("No hay una sesión de chat abierta.", reason="no_session")
        if not isinstance(prompt, str) or not prompt.strip():
            raise ChatClientError(
                "Escribe un mensaje antes de enviarlo.", reason="empty_prompt"
            )
        path = f"{CHAT_SESSIONS_PATH}/{session_id}/turns"
        request: dict[str, Any] = {"prompt": prompt}
        if operation_id is not None or expected_turn_count is not None:
            limits = generation_limits or LEGACY_CHAT_GENERATION_LIMITS
            if type(max_tokens) is not int or not limits.min_tokens <= max_tokens <= limits.max_tokens:
                raise ChatClientError(
                    f"Indica un máximo de tokens entero entre {limits.min_tokens} y {limits.max_tokens}.",
                    reason="invalid_token_limit",
                )
            request["max_tokens"] = max_tokens
        if operation_id is not None:
            request["operation_id"] = operation_id
        status, body = self._request(
            "POST", path, request, 90.0 if operation_id else TURN_TIMEOUT_SECONDS,
        )
        if status != 200:
            error = translate_error(status, body, phase="Generación")
            if expected_turn_count is not None and error.reason == "turn_interrupted":
                data = _decode_body(body)
                if (
                    status == 409 and operation_id is not None and isinstance(data, Mapping)
                    and data.get("operation_id") == operation_id and data.get("session_id") == session_id
                    and data.get("session_status") == "ready" and type(data.get("turn_count")) is int
                    and data["turn_count"] == expected_turn_count - 1
                ):
                    raise ChatClientError(
                        "Generación cancelada. Puedes continuar la conversación.",
                        status=status, reason="openvino_turn_cancelled",
                    )
            if expected_turn_count is not None and error.reason == "context_exceeded":
                raise ChatClientError(
                    "El mensaje y el historial superan el límite de OpenVINO. Acorta el mensaje.",
                    status=status, reason=error.reason, core_code=error.core_code, phase=error.phase,
                )
            raise error
        data = _decode_body(body)
        if not isinstance(data, Mapping):
            raise ChatClientError(
                "El Core respondió con un turno ilegible.",
                status=status,
                reason="malformed_response",
            )
        if operation_id is not None and data.get("operation_id") != operation_id:
            raise ChatClientError("Core respondió a una operación distinta.", reason="malformed_response")
        response = data.get("response")
        turn_count = data.get("turn_count")
        if expected_turn_count is not None and (
            data.get("session_id") != session_id or type(turn_count) is not int
            or turn_count != expected_turn_count or not isinstance(response, str) or not response.strip()
        ):
            raise ChatClientError("Core no confirmó el turno OpenVINO esperado.", reason="malformed_response")
        metrics = GenerationMetrics.from_payload(
            data.get("runtime_metrics"), legacy_generated_tokens=data.get("generated_tokens"),
        )
        if metrics is not None and (
            (metrics.source == "openvino_genai") != (expected_turn_count is not None)
            or (metrics.source == "openvino_genai" and not openvino_metrics)
        ):
            metrics = None
        finish = data.get("finish_reason")
        return ChatTurnResult(
            session_id=session_id,
            response=response if isinstance(response, str) else "",
            turn_count=turn_count if isinstance(turn_count, int) else 0,
            metrics=metrics,
            finish_reason=finish if finish in ("stop", "length") else None,
        )

    def send_stream(
        self, session_id: str, prompt: str, *, operation_id: str, max_tokens: int,
        generation_limits: ChatGenerationLimits, turn_count_before: int,
        on_delta: Callable[[str], None],
    ) -> ChatTurnResult:
        """Use only the native pilot route. An SSE error never resends the prompt."""
        if (
            not _is_uuid4(session_id) or not _is_uuid4(operation_id)
            or not prompt.strip() or type(max_tokens) is not int
            or not generation_limits.min_tokens <= max_tokens <= generation_limits.max_tokens
        ):
            raise ChatClientError("Datos de streaming no válidos.", reason="invalid_token_limit")
        url = urlsplit(self._base_url)
        if url.scheme != "http" or url.hostname != "127.0.0.1" or url.username or url.password or url.path not in ("", "/"):
            raise ChatClientError("SSE necesita el Core privado en loopback.", reason="observed_unavailable")
        deadline = time.monotonic() + 250.0
        request = json.dumps({"prompt": prompt, "max_tokens": max_tokens, "operation_id": operation_id}).encode("utf-8")
        try:
            with closing(deb_transport.stream_connection(HTTPConnection, url.hostname, url.port or 80, timeout=250.0)) as connection:
                connection.connect()
                socket = connection.sock

                def before_read() -> None:
                    remaining = deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError
                    socket.settimeout(remaining)

                connection.request("POST", f"{CHAT_SESSIONS_PATH}/{session_id}/turns/stream",
                                   body=request, headers={"Accept": "text/event-stream", "Content-Type": "application/json"})
                before_read()
                with connection.getresponse() as response:
                    if response.status != 200:
                        raise translate_error(response.status, response.read(65536), phase="Generación")
                    if response.getheader("Content-Type", "").split(";", 1)[0].strip().lower() != "text/event-stream":
                        raise InvalidChatStream("Tipo SSE inesperado")
                    text, count, tokens = read_turn(
                        response, operation_id, turn_count_before, max_tokens, on_delta, before_read,
                    )
        except ChatStreamRejected as error:
            code = str(error)
            raise translate_error(409 if code == "CHAT_TURN_INTERRUPTED" else 503,
                                  json.dumps({"error_code": code}), phase="Generación") from error
        except (InvalidChatStream, OSError, HTTPException) as error:
            raise ChatClientError("La respuesta progresiva se interrumpió sin confirmar el turno.",
                                  reason="stream_interrupted") from error
        return ChatTurnResult(session_id=session_id, response=text, turn_count=count,
                              metrics=GenerationMetrics.from_payload(None, legacy_generated_tokens=tokens))

    def cancel_turn(self, session_id: str, operation_id: str, *, openvino: bool = False) -> None:
        path = f"{CHAT_SESSIONS_PATH}/{session_id}/cancel"
        begin = time.monotonic()
        deadline = begin + 12.0
        while (remaining := deadline - time.monotonic()) > 0:
            status, body = self._request("POST", path, {"operation_id": operation_id}, remaining)
            data = _decode_body(body)
            if (
                status == 409 and time.monotonic() < begin + 1.0
                and isinstance(data, Mapping) and data.get("operation_status") == "not_started"
            ):
                time.sleep(0.1)
                continue
            if status not in (200, 202):
                raise translate_error(status, body)
            if isinstance(data, Mapping) and data.get("operation_id") == operation_id:
                terminal_session_status = "ready" if openvino else "closed"
                if status == 200 and data.get("status") == "cancelled" and data.get("session_status") == terminal_session_status:
                    return
                if status == 202 and data.get("status") == "pending":
                    if openvino and data.get("session_status") == "canceling":
                        # The original turn response supplies the terminal result.
                        return
                    if openvino:
                        break
                    time.sleep(min(0.2, max(0.0, deadline - time.monotonic())))
                    continue
            raise ChatClientError("Core devolvió una confirmación de cancelación inválida.", reason="cancel_unconfirmed")
        raise ChatClientError("Core no confirmó la cancelación a tiempo.", reason="cancel_unconfirmed")

    def delete_session(self, session_id: str) -> None:
        """Close the session on Core so it releases its runtime."""
        if not isinstance(session_id, str) or not session_id:
            return
        path = f"{CHAT_SESSIONS_PATH}/{session_id}"
        status, body = self._request("DELETE", path, None, CONTROL_TIMEOUT_SECONDS)
        if status in (204, 404):
            # 404: the session is already gone; closing is idempotent.
            return
        raise translate_error(status, body)

    # -- internals ---------------------------------------------------------

    def _request(
        self,
        method: str,
        path: str,
        payload: Optional[Mapping[str, Any]],
        timeout: float,
    ) -> tuple[int, Optional[bytes]]:
        body = None
        if payload is not None:
            body = json.dumps(payload).encode("utf-8")
        try:
            return self._transport(method, path, body, timeout)
        except ChatClientError:
            raise
        except Exception as exc:  # noqa: BLE001 - never leak internals
            raise ChatClientError(
                "No se pudo completar la operación de chat con CastleArq Core.",
                reason="transport_error",
            ) from exc


def default_chat_base_url() -> str:
    """Return the fixed loopback base URL of Core (DEC-G constants)."""
    return f"http://{CORE_HOST}:{CORE_PORT}"


def _decode_body(raw: Any) -> Any:
    """Decode a JSON body, returning ``None`` when it is not usable JSON."""
    if raw is None:
        return None
    if isinstance(raw, (bytes, bytearray)):
        try:
            raw = raw.decode("utf-8", "replace")
        except Exception:  # noqa: BLE001 - defensive only
            return None
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def _is_uuid4(value: str) -> bool:
    return isinstance(value, str) and bool(re.fullmatch(
        r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", value,
    ))


def translate_error(status: int, body: Any = None, *, phase=None) -> ChatClientError:
    """Present known protocol diagnostics without exposing raw server text."""
    payload = _decode_body(body)
    code = payload.get("error_code") if isinstance(payload, Mapping) else None
    observed_errors = {
        "CHAT_STREAM_UNSUPPORTED": ("observed_unavailable", "Core no admite streaming en esta sesión."),
        "CHAT_STREAM_INVALID": ("stream_interrupted", "Core interrumpió el flujo SSE antes de confirmar el turno."),
        "CHAT_STREAM_BACKPRESSURE": ("stream_interrupted", "Core interrumpió la entrega de texto provisional."),
        "CHAT_OPERATION_NOT_ACTIVE": ("operation_not_active", "El turno indicado ya no está activo."),
        "CHAT_CANCEL_UNSUPPORTED": ("cancel_unconfirmed", "Core no admite cancelar esta sesión."),
        "CHAT_CANCEL_UNCONFIRMED": ("cancel_unconfirmed", "Core no pudo confirmar que el runtime se detuvo."),
        "CHAT_TURN_INTERRUPTED": ("turn_interrupted", "El turno fue interrumpido."),
        "CHAT_OBSERVED_UNAVAILABLE": ("observed_unavailable", "Core no tiene configurado el chat persistente para este GGUF."),
        "CHAT_VULKAN_UNAVAILABLE": ("observed_unavailable", "Core no ofrece el dispositivo Vulkan solicitado para este GGUF."),
        "CHAT_INVALID_HISTORY": ("invalid_request", "Core rechazó el historial. Debe contener turnos completos dentro del límite de la sesión."),
        "CHAT_VULKAN_IDENTITY_MISMATCH": ("observed_unavailable", "La identidad PCI del dispositivo Vulkan ha cambiado."),
        "CHAT_VULKAN_LOAD_FAILED": ("runtime_failed", "Core no pudo cargar y verificar el modelo en el dispositivo Vulkan."),
        "CHAT_CONTEXT_NOT_SUPPORTED": ("context_not_supported", "La ventana de contexto solicitada no está habilitada para este modelo y dispositivo."),
        "CHAT_CONTEXT_UNVERIFIED": ("context_unverified", "Core no pudo verificar la ventana de contexto solicitada."),
        "CHAT_CONTEXT_MISMATCH": ("context_unverified", "El runtime informó un contexto distinto del solicitado."),
        "CHAT_CONTEXT_RESOURCES_UNAVAILABLE": ("runtime_failed", "El runtime no pudo reservar memoria para esta ventana de contexto. Elige una menor."),
        "CHAT_CONTEXT_EXCEEDED": ("context_exceeded", "La conversación supera el contexto del modelo. Reduce el máximo de tokens o acorta el mensaje."),
        "CHAT_OUTPUT_LIMIT": ("output_limit", "Se agotó el máximo de tokens de salida antes de obtener texto visible."),
        "CHAT_NO_VISIBLE_RESPONSE": ("no_visible_response", "El runtime terminó sin devolver texto visible."),
        "CHAT_INVALID_TOKEN_LIMIT": ("invalid_token_limit", "El máximo de tokens solicitado excede el rango de esta sesión."),
        "CHAT_OBSERVED_AUTHORIZATION_FAILED": ("not_admitted", "Se perdió la autorización del chat GGUF."),
        "ADMISSION_INSUFFICIENT_EVIDENCE": ("not_admitted", "Core no pudo verificar la evidencia necesaria para autorizar el chat."),
    }
    known_errors = {
        "CHAT_GGUF_SELECTION_REQUIRED": ("invalid_request", "Falta identificar el artefacto GGUF exacto.",
                                         "Selección", "Actualiza la biblioteca y selecciona el modelo."),
        "CHAT_GGUF_ARTIFACT_INVALID": ("preparation_failed", "Los archivos registrados no pasaron la verificación de Core.",
                                       "Evaluación", "Revisa la integridad del artefacto en Biblioteca."),
        "CHAT_GGUF_FORMAT_UNSUPPORTED": ("preparation_failed", "Core requiere un GGUF individual con una plantilla de chat legible.",
                                         "Evaluación", "Selecciona otro archivo GGUF."),
        "CHAT_VULKAN_IDENTITY_MISMATCH": ("invalid_request", "La identidad del dispositivo Vulkan cambió.",
                                          "Selección", "Actualiza la biblioteca y selecciona el dispositivo ofrecido."),
        "RUNTIME_NOT_FOUND": ("runtime_unavailable", "No se encontró el runtime exigido por Core.",
                              "Configuración", "Verifica el ejecutable local en Hardware y runtimes."),
        "RUNTIME_UNUSABLE": ("runtime_unavailable", "El ejecutable detectado no cumple el contrato del runtime.",
                             "Configuración", "Revisa el diagnóstico de Hardware y runtimes."),
        "ADMISSION_NOT_EVALUATED": ("evaluation_pending", "Core aún no ha evaluado este artefacto para ejecutar.",
                                    "Evaluación", "Usa un perfil de ejecución acreditado para este artefacto."),
        "ADMISSION_INSUFFICIENT_EVIDENCE": ("not_admitted", "Core carece de evidencia para autorizar este artefacto.",
                                           "Admisión", "Si existe un perfil observado acreditado, inicia la sesión con ese perfil."),
        "MODEL_INCOMPATIBLE": ("not_admitted", "Core clasificó el artefacto como incompatible.",
                               "Admisión", "Revisa la compatibilidad del artefacto con el runtime y el dispositivo."),
        "EVALUATION_ERROR": ("evaluation_failed", "Core no pudo completar la evaluación.",
                             "Evaluación", "Consulta el diagnóstico de Core antes de abrir otra sesión."),
        "EXECUTION_DESTINATION_UNAVAILABLE": ("preparation_failed", "Core no pudo resolver el destino ejecutable exacto.",
                                              "Preparación", "Comprueba el artefacto y su ruta efectiva en Biblioteca."),
        "EXECUTION_PREPARATION_FAILED": ("preparation_failed", "Core no pudo preparar el artefacto para este perfil.",
                                         "Preparación", "Revisa la admisión y el runtime del artefacto antes de abrir otra sesión."),
        "EXECUTION_FAILED": (
            "generation_failed" if phase == "Generación" else "runtime_unavailable",
            "Core no pudo completar la generación." if phase == "Generación" else "Core no pudo iniciar el runtime.",
            phase, "Consulta el diagnóstico del runtime antes de volver a ejecutar.",
        ),
        "REQUEST_INVALID": ("invalid_request", "Core rechazó la configuración de la operación.",
                            phase, "Comprueba el modelo, dispositivo, contexto y límite de tokens seleccionados."),
    }
    if isinstance(code, str) and code in known_errors:
        # This sealed Core may encode a policy denial under the generic 422.
        # Recognize its exact messages without rendering any server text.
        policy_denials = {
            "Execution denied by evaluation admission; deny-by-default applies (verdict='insufficient_evidence')":
                "ADMISSION_INSUFFICIENT_EVIDENCE",
            "Execution denied by evaluation admission; deny-by-default applies (verdict='incompatible')":
                "MODEL_INCOMPATIBLE",
            "Execution denied: evaluation did not produce an evaluated outcome (status='not_evaluated')":
                "ADMISSION_NOT_EVALUATED",
        }
        category = code
        detail = payload.get("error")
        if code == "EXECUTION_PREPARATION_FAILED" and isinstance(detail, str):
            category = policy_denials.get(detail, code)
        reason, message, stage, action = known_errors[category]
        return ChatClientError(message, status=status, reason=reason, core_code=code,
                               phase=stage, action=action)
    if isinstance(code, str) and code in observed_errors:
        reason, message = observed_errors[code]
        if code == "CHAT_CONTEXT_MISMATCH":
            requested, effective = payload.get("requested_context_size"), payload.get("effective_context_size")
            if all(type(size) is int and 0 < size <= 2**31 - 1 for size in (requested, effective)):
                message = f"Se solicitaron {requested} tokens y el runtime informó {effective}. Elige otra ventana de contexto."
        return ChatClientError(message, status=status, reason=reason, core_code=code, phase=phase)
    fallback = {
        400: ("invalid_request", "Core rechazó la petición del chat (datos no válidos)."),
        403: ("not_admitted", "Core no autorizó el artefacto. Revisa su compatibilidad."),
        404: ("not_found", "Core no encontró el modelo o el artefacto indicado."),
        409: ("busy", "Core está ocupado con otra operación de chat. Espera a que termine."),
        422: ("preparation_failed", "Core no pudo preparar el artefacto para este perfil."),
        500: ("core_failure", "Core falló al procesar la operación de chat."),
        503: ("runtime_unavailable", "El runtime de chat no está disponible en este momento."),
        204: ("empty_response", "Core respondió sin contenido a una operación de chat."),
    }
    reason, message = fallback.get(status, ("http_error", "Core rechazó la operación de chat."))
    public_codes = ("MODEL_NOT_FOUND", "CHAT_SESSION_NOT_FOUND", "ROUTE_NOT_FOUND",
                    "LOCK_BUSY", "INTERNAL_ERROR")
    return ChatClientError(message, status=status, reason=reason, phase=phase,
                           core_code=code if code in public_codes else None)


def urllib_chat_transport(
    base_url: str,
) -> Callable[..., tuple[int, Optional[bytes]]]:
    """Build the default stdlib transport bound to *base_url*.

    The returned callable has the signature
    ``transport(method, path, body, timeout)`` and returns
    ``(status, body_bytes)``. HTTP error statuses are **not** raised: they
    are returned, so the caller can translate them through
    :func:`translate_error`.
    """

    def _transport(
        method: str,
        path: str,
        body: Optional[bytes] = None,
        timeout: float = CONTROL_TIMEOUT_SECONDS,
    ) -> tuple[int, Optional[bytes]]:
        url = base_url.rstrip("/") + path
        request = _urllib_request.Request(url, data=body, method=method)
        if body is not None:
            request.add_header("Content-Type", "application/json")
        request.add_header("Accept", "application/json")
        try:
            with deb_transport.urlopen(
                request, timeout=max(0.0, float(timeout))
            ) as response:
                raw = response.read(MAX_BODY_BYTES + 1)
                return int(response.status), raw
        except _UrllibHTTPError as exc:
            try:
                raw = exc.read(MAX_BODY_BYTES + 1)
            except Exception:  # noqa: BLE001 - body is best effort
                raw = None
            return int(exc.code), raw
        except _UrllibURLError as exc:
            raise ChatClientError(
                "No se puede conectar con CastleArq Core.",
                status=None,
                reason="unreachable",
            ) from exc
        except (TimeoutError, OSError) as exc:
            raise ChatClientError(
                "No se pudo completar la operación de chat con CastleArq Core.",
                status=None,
                reason="transport_error",
            ) from exc

    return _transport



@dataclass(frozen=True)
class ChatSessionInfo:
    """Core's own view of an opened session (never paths or processes)."""

    session_id: str
    model_id: str
    status: str
    turn_count: int = 0
    cancel_supported: bool = False
    generation_limits: ChatGenerationLimits | None = None
    execution_evidence: ChatExecutionEvidence | None = None
    openvino_metrics_supported: bool = False


@dataclass(frozen=True)
class ChatTurnResult:
    """The completed turn, exactly as Core reported it."""

    session_id: str
    response: str
    turn_count: int
    metrics: GenerationMetrics | None = None
    finish_reason: str | None = None
