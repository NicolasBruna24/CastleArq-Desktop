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

"""Qt service driving Core's persistent chat from the Desktop UI.

The conversation lives in Core, not in the UI: the service opens a **real**
session on Core and sends turns through it, so the history the user sees is
the history Core actually holds.

Every HTTP call runs on a ``QThreadPool`` worker, so the GUI thread is never
blocked while a model generates. Two invariants are enforced here:

* **Single flight.** Only one chat operation runs at a time; a second
  request while one is in flight is refused instead of racing.
* **No stale results.** Each operation carries a generation number. When the
  view closes, the model changes, or a new operation supersedes the previous
  one, the generation advances and late deliveries are dropped.

Closing the service deletes the session on Core, so no runtime outlives the
Desktop window.
"""

from __future__ import annotations

import logging
import threading
from uuid import uuid4
from typing import Any, Optional, TYPE_CHECKING

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from castlearq_desktop.core.chat_stream import PILOT_CONTEXT, PILOT_MAX_TOKENS, PILOT_MODEL
from castlearq_desktop.core.chat_client import (
    ChatClientError,
    ChatGenerationLimits,
    ChatSessionInfo,
    ChatTurnResult,
    CoreChatClient,
    OBSERVED_CHAT_DEFAULT_TOKENS,
)
from castlearq_desktop.core.execution_info import ChatExecutionEvidence, GenerationMetrics
from castlearq_desktop.core.run_client import CoreRunClient, RunClientError

if TYPE_CHECKING:
    from castlearq_desktop.core.download_service import LocalArtifact

_GGUF_MAX_TOKENS = 32
_GGUF_EXECUTION_TIMEOUT = 45.0

__all__ = ["ChatService"]

_logger = logging.getLogger(__name__)


class _OpenSessionGuard:
    """Coordinate invalidation with a worker that may still open a session."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._invalidated = False
        self._info: Optional[ChatSessionInfo] = None
        self._cleanup_claimed = False

    def complete(self, info: ChatSessionInfo) -> tuple[bool, bool]:
        """Return (may_publish, must_clean_up_here) for an open result."""
        with self._lock:
            self._info = info
            if not self._invalidated:
                return True, False
            if self._cleanup_claimed:
                return False, False
            self._cleanup_claimed = True
            return False, True

    def invalidate(self) -> Optional[ChatSessionInfo]:
        """Retire this open and claim cleanup if its result already arrived."""
        with self._lock:
            self._invalidated = True
            if self._info is None or self._cleanup_claimed:
                return None
            self._cleanup_claimed = True
            return self._info


def _delete_session_safely(client: CoreChatClient, session_id: str) -> None:
    try:
        client.delete_session(session_id)
    except Exception:  # noqa: BLE001 - cleanup must not revive stale state
        _logger.warning("Could not clean up an invalidated Chat session", exc_info=True)


class _SessionCleanupRunnable(QRunnable):
    """Delete a session without involving the current Chat UI generation."""

    def __init__(self, client: CoreChatClient, session_id: str) -> None:
        super().__init__()
        self._client = client
        self._session_id = session_id

    def run(self) -> None:
        _delete_session_safely(self._client, self._session_id)


class _SessionWork(QRunnable):
    """Keep ownership operations visible to shutdown even after UI invalidation."""

    def __init__(self, work: QRunnable, finished: Any) -> None:
        super().__init__()
        self.work = work
        self.finished = finished

    def run(self) -> None:
        try:
            self.work.run()
        finally:
            self.finished.emit()


class _ChatBridge(QObject):
    """Qt-side conduit delivering a worker result to the owning thread.

    The bridge carries the generation of the operation it serves, so a late
    failure of a superseded operation can never be mistaken for the failure
    of the operation running now.
    """

    resolved = Signal(object)
    failed = Signal(int, object)  # generation, user message or RunClientError
    delta = Signal(int, str)

    def __init__(self, generation: int, parent: Optional[QObject] = None) -> None:
        super().__init__(parent)
        self._generation = generation

    def deliver(self, payload: Any) -> None:
        self.resolved.emit(payload)

    def report_failure(self, message: str | RunClientError | ChatClientError) -> None:
        self.failed.emit(self._generation, message)


class _ChatRunnable(QRunnable):
    """Worker performing one chat operation against Core."""

    def __init__(
        self,
        bridge: _ChatBridge,
        generation: int,
        operation: str,
        client: CoreChatClient,
        run_client: CoreRunClient,
        *,
        model_id: Optional[str] = None,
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

        session_id: Optional[str] = None,
        prompt: Optional[str] = None,
        operation_id: Optional[str] = None,
        max_tokens: int = OBSERVED_CHAT_DEFAULT_TOKENS,
        generation_limits: ChatGenerationLimits | None = None,
        expected_turn_count: int | None = None,
        stream_before: int | None = None,
        openvino_metrics: bool = False,
        open_guard: Optional[_OpenSessionGuard] = None,
    ) -> None:
        super().__init__()
        self._bridge = bridge
        self._generation = generation
        self._operation = operation
        self._client = client
        self._run_client = run_client
        self._model_id = model_id
        self._filename = filename
        self._quantization = quantization
        self._device = device
        self._artifact_id = artifact_id
        self._content_id = content_id
        self._observed_gguf = observed_gguf
        self._openvino = openvino
        self._expected_turn_count = expected_turn_count
        self._stream_before = stream_before
        self._openvino_metrics = openvino_metrics
        self._initial_history = initial_history
        self._device_fingerprint = device_fingerprint
        self._context_size = context_size

        self._session_id = session_id
        self._prompt = prompt
        self._operation_id = operation_id
        self._max_tokens = max_tokens
        self._generation_limits = generation_limits
        self._open_guard = open_guard
        self.setAutoDelete(True)

    def run(self) -> None:
        try:
            if self._operation == "open":
                info = self._client.create_session(
                    self._model_id or "",
                    filename=self._filename,
                    quantization=self._quantization,
                    device=self._device,
                    artifact_id=self._artifact_id,
                    content_id=self._content_id,
                    **({"observed_gguf": True} if self._observed_gguf else {}),
                    **({"openvino": True} if self._openvino else {}),
                    **({"initial_history": self._initial_history} if self._initial_history is not None else {}),
                    **({"device_fingerprint": self._device_fingerprint} if self._device_fingerprint is not None else {}),
                    **({"context_size": self._context_size} if self._context_size is not None else {}),
                )
                if self._open_guard is not None:
                    may_publish, clean_up_here = self._open_guard.complete(info)
                    if not may_publish:
                        if clean_up_here:
                            _delete_session_safely(self._client, info.session_id)
                        return
                payload = (self._generation, "opened", info, None)
            elif self._operation == "turn":
                options = {"operation_id": self._operation_id, "max_tokens": self._max_tokens} if self._operation_id else {}
                if self._expected_turn_count is not None:
                    options.update(expected_turn_count=self._expected_turn_count, max_tokens=self._max_tokens)
                if options and self._generation_limits is not None:
                    options["generation_limits"] = self._generation_limits
                if self._openvino_metrics:
                    options["openvino_metrics"] = True
                if self._stream_before is None:
                    result = self._client.send_turn(self._session_id or "", self._prompt or "", **options)
                else:
                    result = self._client.send_stream(
                        self._session_id or "", self._prompt or "", operation_id=self._operation_id,
                        max_tokens=self._max_tokens, generation_limits=self._generation_limits,
                        turn_count_before=self._stream_before,
                        on_delta=lambda text: self._bridge.delta.emit(self._generation, text),
                    )
                payload = (self._generation, "turn", result, None)
            elif self._operation == "cancel":
                self._client.cancel_turn(
                    self._session_id or "", self._operation_id or "",
                    **({"openvino": True} if self._openvino else {}),
                )
                payload = (self._generation, "cancelled", None, None)
            elif self._operation == "run":
                result = self._run_client.run(
                    self._model_id, self._prompt,
                    artifact_id=self._artifact_id, content_id=self._content_id,
                    filename=self._filename, quantization=self._quantization,
                    backend="CPU", max_tokens=_GGUF_MAX_TOKENS, timeout=_GGUF_EXECUTION_TIMEOUT,
                )
                payload = (self._generation, "run", result, None)
            elif self._operation == "close":
                self._client.delete_session(self._session_id or "")
                payload = (self._generation, "closed", None, None)
            else:  # pragma: no cover - defensive
                raise ChatClientError(
                    "Operación de chat desconocida.", reason="invalid_request"
                )
        except RunClientError as exc:
            self._bridge.report_failure(exc)
            return
        except ChatClientError as exc:
            if self._operation == "close":
                _logger.warning("Chat session deletion failed", exc_info=True)
            self._bridge.report_failure(exc if self._operation_id else exc.user_message)
            return
        except Exception:  # noqa: BLE001 - never leak internals
            if self._operation == "close":
                _logger.warning("Unexpected Chat session deletion failure", exc_info=True)
            self._bridge.report_failure(
                "No se pudo completar la operación de chat con CastleArq Core."
            )
            return
        self._bridge.deliver(payload)


class ChatService(QObject):
    """Asynchronous facade over :class:`CoreChatClient`."""

    session_opened = Signal(str, str)  # session_id, model_id
    turn_completed = Signal(str, int)  # response, turn_count
    provisional_delta = Signal(str)
    turn_cancelled = Signal(str)
    close_failed = Signal(str)
    run_completed = Signal(object)  # RunResult
    run_failed = Signal(object)  # RunClientError
    open_session_refused = Signal(str)  # reason opening was refused locally
    failed = Signal(str)  # user message
    busy_changed = Signal(bool)
    closed = Signal()
    _session_work_finished = Signal()
    session_work_drained = Signal()

    def __init__(
        self,
        *,
        client: Optional[CoreChatClient] = None,
        run_client: Optional[CoreRunClient] = None,
        thread_pool_factory: Optional[Any] = None,
        parent: Optional[QObject] = None,
        streaming_profile: bool = False,
    ) -> None:
        super().__init__(parent)
        self._client = client or CoreChatClient()
        self._streaming_profile = streaming_profile
        self._run_client = run_client or CoreRunClient()
        self._discard_run = False
        self.execution_evidence: ChatExecutionEvidence | None = None
        self.last_turn_metrics: GenerationMetrics | None = None
        self.last_finish_reason: str | None = None
        self.has_observed_chat = False
        self.has_openvino_chat = False
        self._turn_count = 0
        self.supports_cancel = False
        self.openvino_metrics_supported = False
        self.session_usable = True
        self._turn_operation_id: Optional[str] = None
        self._cancel_bridge: Optional[_ChatBridge] = None
        self._cancel_outcome: bool | ChatClientError | None = None
        self._deferred_turn: Optional[tuple[str, Any]] = None
        if thread_pool_factory is None:
            # Retain the PySide wrapper while chat and history workers share the pool.
            pool = QThreadPool.globalInstance()
            self._thread_pool_factory = lambda: pool
        else:
            self._thread_pool_factory = thread_pool_factory
        self._session_work = 0
        self._session_work_finished.connect(self._finish_session_work)
        self._generation = 0
        self._active_generation = 0
        self._session_id: Optional[str] = None
        self.generation_limits: ChatGenerationLimits | None = None
        self._model_id: Optional[str] = None
        self._bridge: Optional[_ChatBridge] = None
        self._shutting_down = False
        self._active_operation: Optional[str] = None
        self._pending_open_guard: Optional[_OpenSessionGuard] = None

    # -- public state ------------------------------------------------------

    @property
    def session_id(self) -> Optional[str]:
        """The Core session currently open, if any."""
        return self._session_id

    @property
    def model_id(self) -> Optional[str]:
        """The model the open session belongs to."""
        return self._model_id

    @property
    def has_session(self) -> bool:
        """Whether a session is open on Core."""
        return self._session_id is not None

    @property
    def is_busy(self) -> bool:
        """Whether a chat operation is currently running."""
        return self._active_generation > 0

    @property
    def is_running_gguf(self) -> bool:
        return self._active_operation == "run"

    # -- operations --------------------------------------------------------

    def open_session(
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

    ) -> bool:
        """Open a chat session on Core. Returns False when refused."""
        if self._shutting_down:
            self.open_session_refused.emit(
                "Chat se está cerrando y no puede abrir otra sesión."
            )
            return False
        if self.is_busy:
            messages = {
                "open": "Ya se está abriendo una sesión de chat; espera a que termine.",
                "turn": "Hay un turno de chat en curso; espera a que termine.",
                "close": "La sesión de chat se está cerrando; espera a que termine.",
            }
            self.open_session_refused.emit(
                messages.get(
                    self._active_operation,
                    "Chat está ocupado; espera a que termine la operación actual.",
                )
            )
            return False
        if self.has_session:
            self.open_session_refused.emit(
                "Ya hay una sesión activa. Puedes continuarla o cerrarla antes de iniciar otra."
            )
            return False
        if not isinstance(model_id, str) or not model_id.strip():
            self.failed.emit("No hay un modelo seleccionado para iniciar el chat.")
            return False
        self._generation += 1
        self._active_generation = self._generation
        open_guard = _OpenSessionGuard()
        self._pending_open_guard = open_guard
        self.has_observed_chat = observed_gguf
        self.has_openvino_chat = openvino
        self._start(
            "open",
            model_id=model_id,
            filename=filename,
            quantization=quantization,
            device=device,
            artifact_id=artifact_id,
            content_id=content_id,
            observed_gguf=observed_gguf,
            openvino=openvino,
            initial_history=initial_history,
            device_fingerprint=device_fingerprint,
            context_size=context_size,
            open_guard=open_guard,

        )
        return True

    @property
    def can_cancel_turn(self) -> bool:
        return self._turn_operation_id is not None and self._cancel_bridge is None

    def send_turn(self, prompt: str, *, max_tokens: int = OBSERVED_CHAT_DEFAULT_TOKENS) -> bool:
        """Send one prompt on the open session. Returns False when refused."""
        if self._shutting_down or self.is_busy or not self.session_usable:
            return False
        if self._session_id is None:
            self.failed.emit("No hay una sesión de chat abierta.")
            return False
        if not isinstance(prompt, str) or not prompt.strip():
            self.failed.emit("Escribe un mensaje antes de enviarlo.")
            return False
        if self._streaming_profile:
            limits, evidence = self.generation_limits, self.execution_evidence
            if (
                not self.has_observed_chat or not self.supports_cancel or self._model_id != PILOT_MODEL
                or limits is None or limits.context_tokens != PILOT_CONTEXT or limits.max_tokens != PILOT_MAX_TOKENS
                or evidence is None or evidence.acceleration != "Vulkan" or evidence.requested_device != "Vulkan0"
            ):
                self.failed.emit("Core no confirmó esta sesión para streaming. No se envió el turno.")
                return False
        self.last_turn_metrics = None
        self._generation += 1
        self._active_generation = self._generation
        self._turn_operation_id = str(uuid4()) if self.supports_cancel else None
        self._start("turn", session_id=self._session_id, prompt=prompt,
                    operation_id=self._turn_operation_id, max_tokens=max_tokens,
                    generation_limits=self.generation_limits,
                    openvino_metrics=self.openvino_metrics_supported,
                    expected_turn_count=self._turn_count + 1 if self.has_openvino_chat else None,
                    stream_before=self._turn_count if self._streaming_profile else None)
        return True

    def cancel_turn(self) -> bool:
        if not self.can_cancel_turn:
            return False
        bridge = _ChatBridge(self._active_generation)
        bridge.resolved.connect(self._on_cancel_resolved)
        bridge.failed.connect(self._on_cancel_failed)
        self._cancel_bridge = bridge
        self._thread_pool_factory().start(_ChatRunnable(
            bridge, self._active_generation, "cancel", self._client, self._run_client,
            session_id=self._session_id, operation_id=self._turn_operation_id,
            openvino=self.has_openvino_chat,
        ))
        return True

    def run_gguf(self, artifact: LocalArtifact, prompt: str) -> bool:
        if self._shutting_down or self.is_busy or self.has_session:
            return False
        if not artifact.content_id or not prompt.strip():
            return False
        self._discard_run = False
        self._generation += 1
        self._active_generation = self._generation
        self._start(
            "run", model_id=artifact.model_id, prompt=prompt,
            filename=artifact.filename, quantization=artifact.quantization,
            artifact_id=artifact.artifact_id, content_id=artifact.content_id,
        )
        return True

    def close_session(self, *, confirm: bool = False) -> bool:
        """Close the session on Core, discarding any in-flight operation."""
        if self._active_operation == "close":
            return False
        if (self.has_observed_chat or self.has_openvino_chat) and self.is_busy:
            return False
        session_id = self._session_id
        if not session_id:
            if self._pending_open_guard is not None:
                self.invalidate()
                return False
            # No session to close and no operation started on its behalf:
            # the generation counter must stay untouched. Bumping
            # _active_generation here would mark a never-started operation
            # as active, leaving the service busy forever and silently
            # refusing every later open/turn. A real operation already in
            # flight (e.g. an open still running) is deliberately left
            # alone: its own generation keeps protecting its result.
            return False
        confirm = confirm or self.supports_cancel or self.has_observed_chat or self.has_openvino_chat
        if not confirm:
            self._session_id = None
            self._model_id = None
            self.generation_limits = None
        if self._shutting_down:
            # close() owns the Core-side deletion during shutdown; only the
            # local reference is dropped here.
            return False
        # Any operation still in flight is now stale.
        self._generation += 1
        self._active_generation = self._generation
        self._bridge = None
        self._start("close", session_id=session_id, keep_busy=confirm)
        return True

    def invalidate(self) -> None:
        """Invalidate pending work and asynchronously close all known sessions."""
        if self.is_running_gguf:
            # Keep the request in flight until its worker returns. Invalidating
            # the presentation must not turn into an implicit cancellation.
            self._discard_run = True
            return
        if (
            not self.is_busy
            and self._session_id is None
            and self._pending_open_guard is None
            and self._bridge is None
            and self._active_operation is None
        ):
            return
        was_busy = self.is_busy
        # A pending DELETE already owns the session, even if its reply is stale.
        session_id = None if self._active_operation == "close" else self._session_id
        self._session_id = None
        self._model_id = None
        self.generation_limits = None
        self.execution_evidence = None
        self.last_turn_metrics = None
        self.has_observed_chat = False
        self.has_openvino_chat = False
        self._turn_count = 0
        self.supports_cancel = False
        self.openvino_metrics_supported = False
        self._cancel_bridge = None
        self._cancel_outcome = None
        self._deferred_turn = None
        self._turn_operation_id = None
        self._generation += 1
        self._active_generation = 0
        self._bridge = None
        self._active_operation = None
        open_guard = self._pending_open_guard
        self._pending_open_guard = None
        if open_guard is not None:
            info = open_guard.invalidate()
            if info is not None:
                self._schedule_session_cleanup(info.session_id)
        if session_id:
            self._schedule_session_cleanup(session_id)
        if was_busy:
            self.busy_changed.emit(False)

    def close(self) -> None:
        """Stop accepting operations and release the session on Core."""
        if self._shutting_down:
            return
        self._shutting_down = True
        self.invalidate()
        self.closed.emit()

    @property
    def session_work_pending(self) -> bool:
        return self._session_work > 0

    def _submit_session_work(self, runnable: QRunnable) -> None:
        self._session_work += 1
        try:
            self._thread_pool_factory().start(_SessionWork(runnable, self._session_work_finished))
        except Exception:
            self._finish_session_work()
            raise

    def _finish_session_work(self) -> None:
        self._session_work -= 1
        if not self._session_work:
            self.session_work_drained.emit()

    def _schedule_session_cleanup(self, session_id: str) -> None:
        runnable = _SessionCleanupRunnable(self._client, session_id)
        try:
            self._submit_session_work(runnable)
        except Exception:  # noqa: BLE001 - never break lifecycle invalidation
            _logger.warning(
                "Could not schedule cleanup for an invalidated Chat session",
                exc_info=True,
            )

    # -- internals ---------------------------------------------------------

    def _start(
        self,
        operation: str,
        *,
        keep_busy: bool = True,
        open_guard: Optional[_OpenSessionGuard] = None,
        **kwargs: Any,
    ) -> None:
        self._active_operation = operation
        bridge = _ChatBridge(self._generation)
        bridge.resolved.connect(self._on_resolved)
        bridge.failed.connect(self._on_failed)
        bridge.delta.connect(self._on_provisional_delta)
        self._bridge = bridge
        runnable = _ChatRunnable(
            bridge,
            self._generation,
            operation,
            self._client,
            self._run_client,
            open_guard=open_guard,
            **kwargs,
        )
        if operation in ("open", "close"):
            self._submit_session_work(runnable)
        else:
            self._thread_pool_factory().start(runnable)
        if keep_busy:
            self.busy_changed.emit(True)

    def _on_provisional_delta(self, generation: int, text: str) -> None:
        if self._active_operation == "turn" and generation == self._active_generation and self._cancel_bridge is None:
            self.provisional_delta.emit(text)

    def _on_cancel_resolved(self, payload: tuple[int, str, object, object]) -> None:
        if payload[0] == self._active_generation and self._cancel_bridge is not None:
            self._cancel_outcome = True
            self._finish_cancel()

    def _on_cancel_failed(self, generation: int, error: object) -> None:
        if generation == self._active_generation and self._cancel_bridge is not None:
            self._cancel_outcome = error if isinstance(error, ChatClientError) else ChatClientError(str(error))
            self._finish_cancel()

    def _finish_cancel(self) -> None:
        outcome, pending_turn = self._cancel_outcome, self._deferred_turn
        if outcome is None or pending_turn is None:
            return
        self._cancel_bridge = None
        self._cancel_outcome = None
        self._deferred_turn = None
        generation = self._active_generation
        if self.has_openvino_chat or (
            isinstance(outcome, ChatClientError) and outcome.reason == "operation_not_active"
        ):
            kind, data = pending_turn
            if kind == "turn":
                self._on_resolved((generation, kind, data, None))
            else:
                self._on_failed(generation, data)
            return
        self.session_usable = False
        message = ("Generación detenida. La sesión GGUF se cerró." if outcome is True
                   else f"{outcome.user_message} Cierra la sesión para verificar la limpieza.")
        self._on_resolved((generation, "cancelled", message, None))

    def _on_resolved(self, payload: Any) -> None:
        try:
            generation, kind, data, _ = payload
        except (TypeError, ValueError):
            return
        if generation != self._active_generation:
            return  # stale result after invalidation
        if kind == "turn" and self._cancel_bridge is not None:
            self._deferred_turn = ("turn", data)
            self._finish_cancel()
            return
        if kind == "opened":
            self._pending_open_guard = None
        self._turn_operation_id = None
        self._active_generation = 0
        self._bridge = None
        self._active_operation = None
        self.busy_changed.emit(False)
        if kind == "opened":
            info: ChatSessionInfo = data
            self._session_id = info.session_id
            self._model_id = info.model_id
            self.supports_cancel = info.cancel_supported
            self.openvino_metrics_supported = info.openvino_metrics_supported
            self.generation_limits = info.generation_limits
            self._turn_count = info.turn_count
            self.execution_evidence = info.execution_evidence
            self.session_usable = True
            self.session_opened.emit(info.session_id, info.model_id)
        elif kind == "turn":
            result: ChatTurnResult = data
            self.last_turn_metrics = result.metrics
            self.last_finish_reason = result.finish_reason
            self._turn_count = result.turn_count
            self.turn_completed.emit(result.response, result.turn_count)
        elif kind == "run" and not self._discard_run:
            self.run_completed.emit(data)
        elif kind == "cancelled":
            self.turn_cancelled.emit(data)
        elif kind == "closed":
            self.execution_evidence = None
            self.last_turn_metrics = None
            self._session_id = None
            self.generation_limits = None
            self._model_id = None
            self.has_observed_chat = False
            self.has_openvino_chat = False
            self._turn_count = 0
            self.supports_cancel = False
            self.openvino_metrics_supported = False
            self.closed.emit()

    def _on_failed(self, generation: int, message: str | RunClientError | ChatClientError) -> None:
        if generation != self._active_generation:
            # The failure belongs to a superseded operation: dropping it
            # keeps a late error from being reported as the current one.
            return
        if self._active_operation == "turn" and self._cancel_bridge is not None:
            self._deferred_turn = ("error", message)
            self._finish_cancel()
            return
        if (
            self._active_operation == "turn" and self.has_openvino_chat
            and isinstance(message, ChatClientError) and message.reason == "openvino_turn_cancelled"
        ):
            self._on_resolved((generation, "cancelled", message.user_message, None))
            return
        if (
            self._active_operation == "turn" and (self.supports_cancel or self.has_openvino_chat)
            and (not isinstance(message, ChatClientError)
                 or message.reason not in {"context_exceeded", "busy", "invalid_token_limit",
                                           "output_limit", "no_visible_response"})
        ):
            self.session_usable = False
        was_run = self.is_running_gguf
        close_failed = self._active_operation == "close" and self.has_session
        if close_failed:
            self.session_usable = False
        if self._active_operation == "open" or (self._active_operation == "close" and not close_failed):
            self.has_observed_chat = False
            self.has_openvino_chat = False
        if self._active_operation == "open":
            self._pending_open_guard = None
        self._active_generation = 0
        self._bridge = None
        self._active_operation = None
        self._turn_operation_id = None
        self.busy_changed.emit(False)
        if close_failed:
            self.close_failed.emit(str(message))
        elif was_run:
            if not self._discard_run:
                error = message if isinstance(message, RunClientError) else RunClientError(message)
                self.run_failed.emit(error)
        else:
            self.failed.emit(str(message))
