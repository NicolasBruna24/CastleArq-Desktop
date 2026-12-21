# Copyright 2026 Nicolas Bruna
# SPDX-License-Identifier: Apache-2.0
"""HTTP client for POST /v1/run with injectable transport.

``POST /v1/run`` executes a model artifact on Core. The body carries the
logical ``model_id`` and, when the user has selected a concrete artifact, the
selectors ``artifact_id`` and/or ``content_id`` so Core resolves the exact
executable instead of guessing among the artifacts of a model.

Transport is an injectable callable returning ``(status, body_bytes)``; the
default uses stdlib ``urllib`` against the loopback Core URL.
"""

from __future__ import annotations

from castlearq_desktop.core import deb_transport


import json
import math
from dataclasses import dataclass
from typing import Any, Callable, Optional, Tuple

from urllib import request as _urllib_request
from urllib.error import HTTPError as _UrllibHTTPError
from urllib.error import URLError as _UrllibURLError

from castlearq_desktop.core.execution_info import GenerationMetrics, positive_number

RUN_PATH = "/v1/run"
DEFAULT_BASE_URL = "http://127.0.0.1:8000"
# Budget for model loading (up to 55 s in Core), evaluation and cleanup.
NON_GENERATION_BUDGET_SECONDS = 90.0
DEFAULT_EXECUTION_TIMEOUT_SECONDS = 60.0
MAX_BODY_BYTES = 8 * 1024 * 1024


class RunClientError(Exception):
    """A run request that Core refused, or that never reached Core."""

    def __init__(
        self,
        user_message: str,
        *,
        status: Optional[int] = None,
        reason: str = "error",
        detail: Optional[str] = None,
        error_code: Optional[str] = None,
        admission: Optional[dict[str, str]] = None,
    ) -> None:
        self.user_message = user_message
        self.status = status
        self.reason = reason
        self.detail = detail
        self.error_code = error_code
        self.admission = admission
        super().__init__(user_message)


@dataclass(frozen=True)
class RunResult:
    """A successful run, exactly as Core reported it."""

    model_id: str
    output: str
    exit_code: Optional[int] = None
    warnings: tuple[str, ...] = ()
    metrics: GenerationMetrics | None = None
    elapsed_seconds: float | None = None



_HTTP_ERRORS = {
    400: ("bad_request", "Solicitud de ejecución inválida."),
    403: ("not_admitted", "Core denegó la admisión del artefacto."),
    404: ("not_found", "Modelo o artefacto no encontrado en Core."),
    409: ("busy", "Otra ejecución ya está en curso en Core."),
    422: ("preparation_failed", "Core no pudo preparar la ejecución del artefacto."),
    503: ("runtime_unavailable", "Falló el runtime de ejecución de Core."),
    500: ("core_failure", "Core falló al procesar la ejecución."),
}


def translate_error(status: int, body: Optional[bytes] = None) -> RunClientError:
    try:
        payload = json.loads(body) if body else {}
    except (ValueError, UnicodeError):
        payload = {}
    if not isinstance(payload, dict):
        payload = {}
    detail = payload.get("error")
    error_code = payload.get("error_code")
    raw_admission = payload.get("admission")
    admission = None
    if isinstance(raw_admission, dict):
        admission = {key: value for key, value in raw_admission.items()
                     if key in {"status", "verdict"} and isinstance(value, str)}
    reason, message = _HTTP_ERRORS.get(status, ("http_error", "Core rechazó la ejecución."))
    if isinstance(error_code, str) and "TIMEOUT" in error_code:
        reason, message = "timeout", "Core agotó el tiempo de ejecución."
    if isinstance(detail, str) and detail:
        message += " " + detail
    return RunClientError(
        message, status=status, reason=reason,
        detail=detail if isinstance(detail, str) else None,
        error_code=error_code if isinstance(error_code, str) else None,
        admission=admission,
    )


def default_run_base_url() -> str:
    return DEFAULT_BASE_URL


def urllib_run_transport(base_url: str = DEFAULT_BASE_URL) -> Callable[..., Tuple[int, Optional[bytes]]]:
    """Build the default stdlib transport bound to *base_url*.

    The returned callable has the signature ``transport(method, path, body,
    timeout)`` and returns ``(status, body_bytes)``. HTTP error statuses are
    returned, not raised, so the caller translates them through
    :func:`translate_error`.
    """

    def _transport(
        method: str,
        path: str,
        body: Optional[bytes] = None,
        timeout: float = NON_GENERATION_BUDGET_SECONDS + DEFAULT_EXECUTION_TIMEOUT_SECONDS,
    ) -> Tuple[int, Optional[bytes]]:
        url = base_url.rstrip("/") + path
        request = _urllib_request.Request(url, data=body, method=method)
        if body is not None:
            request.add_header("Content-Type", "application/json")
        request.add_header("Accept", "application/json")
        try:
            with deb_transport.urlopen(request, timeout=timeout) as response:
                raw = response.read(MAX_BODY_BYTES + 1)
                return int(response.status), raw
        except _UrllibHTTPError as exc:
            try:
                raw = exc.read(MAX_BODY_BYTES + 1)
            except Exception:  # noqa: BLE001 - body is best effort
                raw = None
            return int(exc.code), raw
        except _UrllibURLError as exc:
            if isinstance(exc.reason, TimeoutError):
                raise RunClientError("Se agotó el tiempo de espera HTTP de Core.", reason="timeout") from exc
            raise RunClientError("No se puede conectar con CastleArq Core.", reason="unreachable") from exc
        except TimeoutError as exc:
            raise RunClientError("Se agotó el tiempo de espera HTTP de Core.", reason="timeout") from exc
        except OSError as exc:
            raise RunClientError("Se interrumpió la conexión con CastleArq Core.", reason="transport_error") from exc

    return _transport


class CoreRunClient:
    """Client for Core's ``POST /v1/run`` route.

    Only process-safe selection fields are sent: ``model_id`` (required),
    ``prompt`` (required), and the optional artifact selectors
    ``artifact_id`` and ``content_id``. Core validates identity and resolves
    the artifact; Desktop never performs a second local resolution.
    """

    def __init__(
        self,
        base_url: str = DEFAULT_BASE_URL,
        transport: Optional[Callable[..., Tuple[int, Optional[bytes]]]] = None,
    ) -> None:
        self._base_url = base_url.rstrip("/")
        self._transport = transport or urllib_run_transport(self._base_url)

    def run(
        self,
        model_id: str,
        prompt: str,
        *,
        artifact_id: Optional[str] = None,
        content_id: Optional[str] = None,
        quantization: Optional[str] = None,
        filename: Optional[str] = None,
        timeout: Optional[float] = None,
        max_tokens: Optional[int] = None,
        backend: Optional[str] = None,
    ) -> RunResult:
        if not isinstance(model_id, str) or not model_id.strip():
            raise RunClientError("model_id es obligatorio.", reason="validation")
        if not isinstance(prompt, str) or not prompt.strip():
            raise RunClientError("prompt es obligatorio.", reason="validation")
        if artifact_id is not None and (not isinstance(artifact_id, str) or not artifact_id.strip()):
            raise RunClientError("artifact_id debe ser un texto no vacío.", reason="validation")
        if content_id is not None and (not isinstance(content_id, str) or not content_id.strip()):
            raise RunClientError("content_id debe ser un texto no vacío.", reason="validation")

        body: dict[str, Any] = {"model_id": model_id.strip(), "prompt": prompt}
        if artifact_id:
            body["artifact_id"] = artifact_id
        if content_id:
            body["content_id"] = content_id
        if quantization:
            body["quantization"] = quantization
        if filename:
            body["filename"] = filename
        if timeout is not None:
            body["timeout"] = timeout
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        if backend:
            body["backend"] = backend

        execution_timeout = DEFAULT_EXECUTION_TIMEOUT_SECONDS if timeout is None else timeout
        if (
            isinstance(execution_timeout, bool) or not isinstance(execution_timeout, (int, float))
            or not math.isfinite(execution_timeout) or execution_timeout <= 0
        ):
            raise RunClientError("El tiempo de ejecución debe ser positivo y finito.", reason="validation")
        transport_timeout = execution_timeout + NON_GENERATION_BUDGET_SECONDS
        raw = json.dumps(body).encode("utf-8")
        try:
            status, resp = self._transport("POST", RUN_PATH, raw, transport_timeout)
        except RunClientError:
            raise
        except TimeoutError as exc:
            raise RunClientError("Se agotó el tiempo de espera HTTP de Core.", reason="timeout") from exc
        except Exception as exc:  # noqa: BLE001 - defensive boundary
            raise RunClientError(
                "No se pudo completar la operación de ejecución.",
                status=None,
                reason="transport_error",
            ) from exc
        if status != 200:
            raise translate_error(status, resp)
        try:
            payload = json.loads((resp or b"").decode("utf-8"))
        except Exception:
            raise RunClientError("Respuesta inválida de Core.", status=status, reason="invalid_response")
        if not isinstance(payload, dict):
            raise RunClientError("Respuesta inválida de Core.", status=status, reason="invalid_response")
        mid = payload.get("model_id")
        output = payload.get("output")
        if not isinstance(mid, str) or mid != model_id.strip() or not isinstance(output, str):
            raise RunClientError("Respuesta inválida de Core.", status=status, reason="invalid_response")
        if not output.strip():
            raise RunClientError("Core devolvió una respuesta vacía.", status=status, reason="empty_response")
        exit_code = payload.get("exit_code")
        if exit_code is not None and (isinstance(exit_code, bool) or not isinstance(exit_code, int)):
            exit_code = None
        warnings = payload.get("warnings")
        if not isinstance(warnings, list) or not all(isinstance(w, str) for w in warnings):
            warnings = ()
        execution = payload.get("execution")
        return RunResult(
            model_id=mid,
            output=output,
            exit_code=exit_code,
            warnings=tuple(warnings),
            metrics=GenerationMetrics.from_payload(payload.get("runtime_metrics")),
            elapsed_seconds=positive_number(execution.get("elapsed_seconds")) if isinstance(execution, dict) else None,
        )


__all__ = [
    "CoreRunClient",
    "RunClientError",
    "RunResult",
    "RUN_PATH",
    "translate_error",
    "urllib_run_transport",
    "default_run_base_url",
]
