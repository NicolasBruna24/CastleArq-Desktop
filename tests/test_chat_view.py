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

"""Tests for ChatView controls and its persistent Core session flow.

Most tests use a service double; the end-to-end session test uses the real
client and service with a controlled transport and thread pool.
"""

from __future__ import annotations

import json
from typing import Any, Optional

import pytest

from PySide6.QtCore import QObject, Signal

from castlearq_desktop.core.chat_client import CHAT_SESSIONS_PATH, CoreChatClient
from castlearq_desktop.core.download_service import (
    BackendDeclaration,
    LocalArtifact,
    StoreState,
)
from castlearq_desktop.core.chat_service import ChatService
from castlearq_desktop.ui.chat_view import ChatView

ARTIFACT = LocalArtifact(
    model_id="demo-model",
    filename="demo.gguf",
    backend="gguf",
    quantization="Q4_K_M",
    size_bytes=1024,
    state=StoreState.VERIFIED,
)
OPENVINO_ARTIFACT = LocalArtifact(
    model_id="openvino-model",
    filename="openvino-model.xml",
    backend="openvino",
    format="OpenVINO IR",
    artifact_id="physical-openvino",
    content_id="openvino-content",
    openvino_chat_devices=("CPU", "GPU"),
    chat_restore_supported=True,
    size_bytes=1024,
    state=StoreState.VERIFIED,
)


class FakeService(QObject):
    """Service double recording the requests the view makes."""

    session_opened = Signal(str, str)
    turn_completed = Signal(str, int)
    open_session_refused = Signal(str)
    failed = Signal(str)
    busy_changed = Signal(bool)

    def __init__(self) -> None:
        super().__init__()
        self.is_busy = False
        self.refuse_open = False
        self.refuse_send = False
        self.opened: list[tuple[str, str, Optional[str], Optional[str]]] = []
        self.turns: list[str] = []
        self.closed_sessions = 0
        self.invalidations = 0

    def open_session(
        self,
        model_id: str,
        *,
        filename: Optional[str] = None,
        quantization: Optional[str] = None,
        device: Optional[str] = None,
        artifact_id: Optional[str] = None,
        content_id: Optional[str] = None,
        openvino: bool = False,
    ) -> bool:
        self.openvino = openvino
        if self.refuse_open:
            return False
        self.opened.append(
            (model_id, filename or "", quantization, device, artifact_id, content_id)
        )
        return True

    def send_turn(self, prompt: str) -> bool:
        if self.refuse_send:
            return False
        self.turns.append(prompt)
        return True

    def close_session(self) -> bool:
        self.closed_sessions += 1
        return True

    def invalidate(self) -> None:
        self.invalidations += 1


@pytest.fixture
def qapp():
    from PySide6.QtWidgets import QApplication

    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def view(qapp):
    service = FakeService()
    widget = ChatView(service)  # type: ignore[arg-type]
    widget.set_chat_supported(True)
    widget.set_chat_device_supported(True)
    yield widget, service
    widget.deleteLater()


# -- selection --------------------------------------------------------------


def test_without_an_artifact_the_chat_cannot_be_started(view) -> None:
    widget, _ = view
    assert widget._start_button.isEnabled() is False
    assert widget._send_button.isEnabled() is False


def test_selecting_an_artifact_enables_starting_the_chat(view) -> None:
    widget, _ = view
    widget.set_artifact(ARTIFACT)
    assert widget._start_button.isEnabled() is True
    assert widget._send_button.isEnabled() is False


def test_chat_uses_only_explicit_backends_from_real_inventory(view) -> None:
    from pathlib import Path

    from castlearq_desktop.core.download_service import parse_artifacts

    widget, service = view
    fixture = (
        Path(__file__).parent
        / "fixtures"
        / "core_list_with_formats.json"
    )
    artifacts, error = parse_artifacts(fixture.read_text(encoding="utf-8"))

    assert error is None
    explicit_openvino = next(item for item in artifacts if item.backend == "openvino")
    widget.set_artifact(explicit_openvino)
    assert widget._start_button.isEnabled() is False
    assert not service.opened
    assert all(item.backend is None for item in artifacts if item.format == "GGUF")


def test_incompatible_artifact_explains_why_chat_cannot_start(view) -> None:
    widget, service = view
    artifact = LocalArtifact(
        model_id="other-model",
        filename="other.bin",
        backend="unsupported",
    )

    widget.set_artifact(artifact)

    assert widget._start_button.isEnabled() is False
    assert "no compatible" in widget._status.text().lower()
    widget._on_start()
    assert service.opened == []


def test_unknown_backend_explains_why_chat_cannot_start(view) -> None:
    widget, service = view
    widget.set_artifact(
        LocalArtifact(model_id="unknown-model", filename="unknown.bin")
    )

    assert widget._start_button.isEnabled() is False
    assert "desconocido" in widget._status.text().lower()
    widget._on_start()
    assert service.opened == []


def test_service_open_refusal_is_shown_without_marking_a_turn_failed(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)
    widget._on_start()
    widget._on_session_opened("session-1", "demo-model")
    widget._prompt.setPlainText("turno pendiente")
    widget._awaiting_turn = True
    message = "Ya hay una sesión activa."

    service.open_session_refused.emit(message)

    assert widget._status.text() == message
    assert widget._awaiting_turn is True
    assert "Error:" not in widget._history.toPlainText()


def test_closing_session_has_a_visible_transient_status(view) -> None:
    widget, _ = view
    widget.set_artifact(ARTIFACT)
    widget._on_session_opened("session-1", "demo-model")

    widget.close_session()

    assert "Cerrando" in widget._status.text()
    widget._on_busy_changed(False)
    assert "Artefacto para el chat" in widget._status.text()


def test_starting_the_chat_sends_the_logical_selectors_of_the_artifact(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)

    widget._on_start()

    assert service.opened == [("demo-model", "demo.gguf", "Q4_K_M", None, None, None)]


def test_null_backend_gguf_starts_chat_without_inventing_device(view) -> None:
    widget, service = view
    artifact = LocalArtifact(
        model_id="tinyllama-e2e",
        filename="tinyllama.gguf",
        backend=None,
        format="GGUF",
        quantization="Q4_K_M",
        state=StoreState.DOWNLOADED,
        backend_declaration=BackendDeclaration.EXPLICIT_NULL,
        format_declared_exact=True,
    )

    widget.set_artifact(artifact)

    assert widget._start_button.isEnabled() is True
    widget._on_start()

    assert artifact.backend is None
    assert service.opened == [
        ("tinyllama-e2e", "tinyllama.gguf", "Q4_K_M", None, None, None)
    ]


def test_openvino_shows_device_selector_and_starts_with_selected_device(view) -> None:
    widget, service = view
    widget.set_artifact(OPENVINO_ARTIFACT)
    widget._device_combo.setCurrentIndex(widget._device_combo.findData("GPU"))

    assert widget._device_label.isHidden() is False
    assert widget._device_combo.isHidden() is False
    assert widget._device_combo.isEnabled() is True

    widget._on_start()

    assert service.opened == [
        ("openvino-model", "openvino-model.xml", None, "GPU", "physical-openvino", "openvino-content")
    ]
    assert service.openvino
    assert "experimental" in widget._device_combo.currentText()


def test_openvino_device_is_fixed_until_session_closes(view) -> None:
    widget, _ = view
    widget.set_artifact(OPENVINO_ARTIFACT)
    widget._on_start()
    widget._on_session_opened("session-1", "openvino-model")

    assert widget._device_combo.isEnabled() is False

    widget.close_session()

    assert widget._device_combo.isEnabled() is True


def test_openvino_device_comes_from_artifact_inventory_even_on_new_core_versions(view) -> None:
    from dataclasses import replace

    widget, service = view
    widget.set_chat_device_supported(False)
    widget.set_artifact(replace(OPENVINO_ARTIFACT, openvino_chat_devices=("CPU",)))
    assert widget._device_combo.count() == 1
    assert widget._device_combo.currentData() == "CPU"
    widget._on_start()
    assert service.opened[-1] == (
        "openvino-model", "openvino-model.xml", None, "CPU", "physical-openvino", "openvino-content",
    )


def test_chat_capability_invalidation_disables_open_session_turns(view) -> None:
    widget, service = view
    widget._session_id = "old-session"
    service.has_session = True
    widget.set_chat_supported(False)
    assert widget._start_button.isEnabled() is False
    assert widget._send_button.isEnabled() is False
    assert widget._prompt.isEnabled() is False


def test_gguf_keeps_device_selector_hidden_and_does_not_send_a_device(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)

    assert widget._device_label.isHidden() is True
    assert widget._device_combo.isHidden() is True

    widget._on_start()

    assert service.opened == [("demo-model", "demo.gguf", "Q4_K_M", None, None, None)]


def test_starting_without_an_artifact_does_nothing(view) -> None:
    widget, service = view
    widget._on_start()
    assert service.opened == []


# -- duplicate starts --------------------------------------------------------


def test_start_is_disabled_while_a_session_is_open(view) -> None:
    widget, _ = view
    widget.set_artifact(ARTIFACT)
    widget._on_start()
    widget._on_session_opened("session-1", "demo-model")

    assert widget._start_button.isEnabled() is False


def test_start_is_enabled_again_after_closing_the_session(view) -> None:
    widget, _ = view
    widget.set_artifact(ARTIFACT)
    widget._on_start()
    widget._on_session_opened("session-1", "demo-model")

    widget.close_session()

    assert widget._start_button.isEnabled() is True


def test_a_refused_duplicate_start_keeps_history_and_status(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)
    widget._on_start()
    widget._on_session_opened("session-1", "demo-model")
    widget._prompt.setPlainText("hola")
    widget._on_send()
    widget._on_turn_completed("qué tal", 1)
    history_before = widget._history.toPlainText()
    status_before = widget._status.text()
    service.refuse_open = True
    service.opened.clear()

    # Only reachable programmatically: the button itself is disabled.
    widget._on_start()

    assert widget._history.toPlainText() == history_before
    assert "Tú: hola" in history_before
    assert "Asistente (1): qué tal" in history_before
    assert widget._status.text() == status_before
    assert service.opened == []
    assert widget._start_button.isEnabled() is False


# -- history ----------------------------------------------------------------


def test_a_completed_turn_is_shown_in_the_history(view) -> None:
    widget, _ = view
    widget._on_session_opened("session-1", "demo-model")
    widget._on_turn_completed("hola", 1)
    assert "hola" in widget._history.toPlainText()


def test_normal_response_is_shown_unchanged(view) -> None:
    widget, _ = view

    widget._on_turn_completed("Respuesta normal.", 1)

    assert "Asistente (1): Respuesta normal." in widget._history.toPlainText()


def test_think_blocks_are_removed_from_the_visible_response(view) -> None:
    widget, _ = view

    widget._on_turn_completed("<think>razonamiento</think>Respuesta final.", 1)

    visible_history = widget._history.toPlainText()
    assert "Respuesta final." in visible_history
    assert "razonamiento" not in visible_history


def test_the_user_prompt_is_shown_before_it_is_sent(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)
    widget._on_start()
    widget._on_session_opened("session-1", "demo-model")
    widget._prompt.setPlainText("¿qué tal?")

    widget._on_send()

    assert service.turns == ["¿qué tal?"]
    assert "¿qué tal?" in widget._history.toPlainText()
    assert widget._prompt.toPlainText() == ""


def test_an_empty_prompt_is_not_sent(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)
    widget._on_start()
    widget._on_session_opened("session-1", "demo-model")
    widget._prompt.setPlainText("   ")

    widget._on_send()

    assert service.turns == []


# -- control states ---------------------------------------------------------


def test_the_controls_are_disabled_while_the_service_is_busy(view) -> None:
    widget, _ = view
    widget.set_artifact(ARTIFACT)
    widget._on_session_opened("session-1", "demo-model")

    widget._on_busy_changed(True)

    assert widget._start_button.isEnabled() is False
    assert widget._send_button.isEnabled() is False
    assert widget._close_button.isEnabled() is False
    assert widget._prompt.isEnabled() is False


def test_the_controls_come_back_after_the_operation(view) -> None:
    widget, _ = view
    widget.set_artifact(ARTIFACT)
    widget._on_session_opened("session-1", "demo-model")
    widget._on_busy_changed(True)

    widget._on_busy_changed(False)

    assert widget._send_button.isEnabled() is True
    assert widget._close_button.isEnabled() is True
    assert widget._prompt.isEnabled() is True


def test_a_failure_shows_the_message_of_core(view) -> None:
    widget, _ = view
    widget._on_failed("El Core está ocupado")
    assert "ocupado" in widget._status.text()


# -- artifact changes -------------------------------------------------------


def test_changing_the_artifact_closes_the_open_session(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)
    widget._on_start()
    widget._on_session_opened("session-1", "demo-model")

    other = LocalArtifact(
        model_id="otro-model", filename="otro.gguf", backend="gguf", state=StoreState.VERIFIED
    )
    widget.set_artifact(other)

    assert service.closed_sessions == 1
    assert widget._send_button.isEnabled() is False
    assert widget._start_button.isEnabled() is True


def test_clearing_the_artifact_disables_the_chat(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)
    widget._on_start()
    widget._on_session_opened("session-1", "demo-model")

    widget.set_artifact(None)

    assert service.closed_sessions == 1
    assert widget._start_button.isEnabled() is False
    assert widget._send_button.isEnabled() is False


def test_selecting_an_artifact_without_a_session_closes_nothing(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)
    assert service.closed_sessions == 0


# -- closing ----------------------------------------------------------------


def test_closing_the_chat_clears_the_history(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)
    widget._on_start()
    widget._on_session_opened("session-1", "demo-model")
    widget._prompt.setPlainText("hola")
    widget._on_send()

    widget._on_close()

    assert service.closed_sessions == 1
    assert widget._history.toPlainText() == ""
    assert widget._send_button.isEnabled() is False


def test_closing_publishes_the_session_closed_signal(view) -> None:
    widget, _ = view
    closed: list[bool] = []
    widget.session_closed.connect(lambda: closed.append(True))
    widget._on_close()
    assert closed == [True]


def test_invalidating_drops_the_pending_results(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)
    widget._on_start()
    widget._on_session_opened("session-1", "demo-model")

    widget.invalidate()

    assert service.invalidations == 1
    assert widget._send_button.isEnabled() is False
    assert widget._history.toPlainText() == ""

def test_a_rejected_send_keeps_history_and_feedback(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)
    widget._on_start()
    widget._on_session_opened("session-1", "demo-model")
    widget._prompt.setPlainText("hola")
    widget._on_send()
    service.refuse_send = True
    widget._prompt.setPlainText("adios")
    history_before = widget._history.toPlainText()

    widget._on_send()

    assert "no fue aceptado" in widget._status.text()
    assert widget._history.toPlainText() == history_before
    assert "adios" not in widget._history.toPlainText()
    assert widget._prompt.toPlainText() == "adios"


def test_an_accepted_turn_that_fails_records_an_error_marker(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)
    widget._on_start()
    widget._on_session_opened("session-1", "demo-model")
    widget._prompt.setPlainText("hola")
    widget._on_send()

    history_before = widget._history.toPlainText()
    widget._on_failed("El Core está ocupado")

    assert "Error: El Core está ocupado" in widget._history.toPlainText()
    assert history_before in widget._history.toPlainText()
    assert "ocupado" in widget._status.text()


def test_a_completed_turn_clears_pending_state(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)
    widget._on_start()
    widget._on_session_opened("session-1", "demo-model")
    widget._prompt.setPlainText("hola")
    widget._on_send()

    widget._on_turn_completed("", 1)
    assert "Asistente (1)" not in widget._history.toPlainText()
    assert "texto visible" in widget._status.text()
    assert widget._prompt.toPlainText() == "hola"

    widget._prompt.setPlainText("otro")
    widget._on_send()
    widget._on_turn_completed("   ", 2)
    assert "Asistente (2)" not in widget._history.toPlainText()
    assert widget._prompt.toPlainText() == "otro"

    widget._prompt.setPlainText("normal")
    widget._on_send()
    widget._on_turn_completed("respuesta normal", 3)
    assert "respuesta normal" in widget._history.toPlainText()


def test_a_session_open_failure_is_not_attributed_to_a_turn(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)

    widget._on_failed("No hay una sesión de chat abierta.")

    assert "Error:" not in widget._history.toPlainText()




def test_a_failed_accepted_turn_restores_the_prompt(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)
    widget._on_start()
    widget._on_session_opened("session-1", "demo-model")
    widget._prompt.setPlainText("hola")
    widget._on_send()

    widget._on_failed("El Core está ocupado")

    assert widget._prompt.toPlainText() == "hola"
    assert "Error: El Core está ocupado" in widget._history.toPlainText()


def test_a_failed_accepted_turn_preserves_new_user_text(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)
    widget._on_start()
    widget._on_session_opened("session-1", "demo-model")
    widget._prompt.setPlainText("hola")
    widget._on_send()

    widget._prompt.setPlainText("texto nuevo")
    widget._on_failed("El Core está ocupado")

    assert widget._prompt.toPlainText() == "texto nuevo"


def test_a_completed_turn_does_not_restore_later(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)
    widget._on_start()
    widget._on_session_opened("session-1", "demo-model")
    widget._prompt.setPlainText("hola")
    widget._on_send()

    widget._on_turn_completed("respuesta", 1)
    widget._on_failed("fallo tardío")

    assert widget._prompt.toPlainText() == ""



def test_a_completed_turn_clears_pending_state(view) -> None:
    widget, service = view
    widget.set_artifact(ARTIFACT)
    widget._on_start()
    widget._on_session_opened("session-1", "demo-model")
    widget._prompt.setPlainText("hola")
    widget._on_send()

    widget._on_turn_completed("respuesta", 1)
    history_before = widget._history.toPlainText()
    widget._on_failed("fallo tardío")

    assert widget._history.toPlainText() == history_before
    assert "fallo tardío" not in widget._history.toPlainText()


class _ControlledPool:
    def __init__(self) -> None:
        self._runnables: list[Any] = []

    def start(self, runnable: Any) -> None:
        self._runnables.append(runnable)

    def release(self) -> None:
        self._runnables.pop(0).run()


class _PersistentSessionTransport:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, Optional[dict[str, Any]]]] = []
        self._turn_count = 0

    def __call__(
        self,
        method: str,
        path: str,
        body: Optional[bytes] = None,
        timeout: float = 30.0,
    ) -> tuple[int, Optional[bytes]]:
        payload = json.loads(body.decode("utf-8")) if body else None
        self.calls.append((method, path, payload))
        if method == "POST" and path == CHAT_SESSIONS_PATH:
            response = {"session_id": "openvino-session", "model_id": payload["model_id"]}
            if payload.get("mode") == "openvino":
                response.update(
                    mode="openvino", backend="openvino", status="ready", cancel_supported=False,
                    artifact_id=payload["artifact_id"], content_id=payload["content_id"],
                    device=payload["device"],
                    generation_limits={"min_tokens": 1, "default_max_tokens": 32, "max_tokens": 128, "scope": "legacy_contract"},
                )
            return 201, json.dumps(response).encode("utf-8")
        if method == "POST" and path.endswith("/turns"):
            self._turn_count += 1
            response = {
                "session_id": "openvino-session",
                "response": f"respuesta-{self._turn_count}",
                "turn_count": self._turn_count,
            }
            return 200, json.dumps(response).encode("utf-8")
        if method == "DELETE":
            return 204, None
        raise AssertionError(f"Unexpected request: {method} {path}")


@pytest.mark.parametrize(
    ("artifact", "device", "session_payload"),
    [
        (
            ARTIFACT,
            "CPU",
            {
                "model_id": "demo-model",
                "filename": "demo.gguf",
                "quantization": "Q4_K_M",
            },
        ),
        (
            OPENVINO_ARTIFACT,
            "GPU",
            {
                "model_id": "openvino-model",
                "filename": "openvino-model.xml",
                "device": "GPU",
                "mode": "openvino",
                "artifact_id": "physical-openvino",
                "content_id": "openvino-content",
            },
        ),
    ],
)
def test_chat_uses_one_persistent_session_for_two_turns_and_close(
    qapp, artifact, device, session_payload
) -> None:
    transport = _PersistentSessionTransport()
    client = CoreChatClient("http://127.0.0.1:8000", transport=transport)
    pool = _ControlledPool()
    service = ChatService(client=client, thread_pool_factory=lambda: pool)
    widget = ChatView(service)
    widget.set_chat_supported(True)
    widget.set_chat_device_supported(True)
    widget.set_artifact(artifact)
    widget._device_combo.setCurrentIndex(widget._device_combo.findData(device))

    widget._on_start()
    pool.release()
    assert widget._session_id == "openvino-session"

    limits = {}
    if artifact.backend == "openvino":
        assert widget._context_combo.isHidden() and widget._stop_button.isHidden()
        assert widget._token_limit.maximum() == 128
        widget._token_limit.setValue(24)
        limits = {"max_tokens": 24}
    for prompt in ("primer turno", "segundo turno"):
        widget._prompt.setPlainText(prompt)
        widget._on_send()
        pool.release()

    visible_history = widget._history.toPlainText()
    widget.close_session()
    pool.release()

    assert transport.calls == [
        (
            "POST",
            CHAT_SESSIONS_PATH,
            session_payload,
        ),
        (
            "POST",
            f"{CHAT_SESSIONS_PATH}/openvino-session/turns",
            {"prompt": "primer turno", **limits},
        ),
        (
            "POST",
            f"{CHAT_SESSIONS_PATH}/openvino-session/turns",
            {"prompt": "segundo turno", **limits},
        ),
        ("DELETE", f"{CHAT_SESSIONS_PATH}/openvino-session", None),
    ]
    assert "primer turno" in visible_history
    assert "respuesta-1" in visible_history
    assert "segundo turno" in visible_history
    assert "respuesta-2" in visible_history
    assert widget._session_id is None


def test_selected_gguf_run_renders_output_without_creating_a_session(qapp):
    from dataclasses import replace
    from castlearq_desktop.core.run_client import CoreRunClient

    requests = []

    def run(method, path, raw, timeout):
        requests.append((method, path, json.loads(raw), timeout))
        return 200, json.dumps({
            "model_id": "demo-model", "output": "<b>Listo.</b>",
            "execution": {"elapsed_seconds": 2.5},
            "runtime_metrics": {"source": "llama_server_json", "generated_tokens": 12},
        }).encode()

    pool = _ControlledPool()
    service = ChatService(run_client=CoreRunClient(transport=run), thread_pool_factory=lambda: pool)
    widget = ChatView(service)
    widget.set_chat_supported(True)
    artifact = replace(ARTIFACT, format="GGUF", artifact_id="artifact", content_id="a" * 64)
    widget.set_artifact(artifact)
    widget.set_gguf_run_target("b" * 64)
    assert widget._start_button.isEnabled()
    assert widget._run_button.isHidden()
    widget.set_gguf_run_target(artifact.content_id)

    widget._prompt.setPlainText("primera")
    widget._run_button.click()
    assert widget._status.text() == "Ejecutando GGUF en Core…"
    assert not widget._run_button.isEnabled()
    assert not widget._start_button.isEnabled()
    assert requests == []
    assert not service.run_gguf(artifact, "concurrente")
    pool.release()
    assert widget._run_button.isEnabled()
    assert "<b>Listo.</b>" in widget._history.toPlainText()
    assert "Tokens generados: 12" in widget._turn_metrics.text()
    assert "Tiempo total de ejecución (Core): 2.5 s" in widget._turn_metrics.text()
    assert "Decodificación: No disponible" in widget._turn_metrics.text()
    assert not service.has_session

    widget._prompt.setPlainText("segunda")
    widget._run_button.click()
    pool.release()
    assert len(requests) == 2
    assert requests[0] == ("POST", "/v1/run", {
        "model_id": "demo-model", "prompt": "primera", "artifact_id": "artifact",
        "content_id": "a" * 64, "filename": "demo.gguf", "quantization": "Q4_K_M",
        "backend": "CPU", "max_tokens": 32, "timeout": 45.0,
    }, 135.0)
    assert requests[1][2]["prompt"] == "segunda"
    assert "primera" in widget._history.toPlainText()
    widget.set_artifact(OPENVINO_ARTIFACT)
    assert widget._run_button.isHidden()
    assert widget._start_button.isEnabled()


@pytest.mark.parametrize("status, code", [(403, "ADMISSION_INSUFFICIENT_EVIDENCE"), (503, "EXECUTION_FAILED")])
def test_external_run_shows_the_structured_core_failure_and_restores_the_prompt(qapp, status, code):
    from dataclasses import replace
    from castlearq_desktop.core.run_client import CoreRunClient

    def fail(*args):
        return status, json.dumps({"error": "detalle de Core", "error_code": code}).encode()

    pool = _ControlledPool()
    service = ChatService(run_client=CoreRunClient(transport=fail), thread_pool_factory=lambda: pool)
    widget = ChatView(service)
    widget.set_gguf_run_target(None, external=True)
    widget.set_artifact(replace(ARTIFACT, format="GGUF", content_id="b" * 64))
    widget._prompt.setPlainText("intento")
    widget._run_button.click()
    pool.release()
    assert code in widget._status.text()
    assert "detalle de Core" in widget._history.toPlainText()
    assert widget._prompt.toPlainText() == "intento"


@pytest.mark.parametrize("incomplete_capability", [False, True])
def test_observed_chat_uses_the_existing_worker_and_chat_routes_for_two_turns(qapp, incomplete_capability):
    from dataclasses import replace

    from castlearq_desktop.core.artifacts_client import parse_artifacts_response

    raw_artifact = {"model_id": ARTIFACT.model_id, "filename": ARTIFACT.filename}
    if incomplete_capability:
        raw_artifact["chat_context"] = {"default_tokens": 1024, "profiles": {"CPU": [2048]}}
    (entry,) = parse_artifacts_response([raw_artifact])
    assert entry.chat_context is None

    calls = []

    def transport(method, path, raw, timeout):
        data = json.loads(raw) if raw else None
        calls.append((method, path, data))
        result = {
            1: (201, {"model_id": ARTIFACT.model_id, "session_id": "session", "mode": "observed_gguf"}),
            2: (200, {"response": "Entendido.", "turn_count": 1}),
            3: (200, {"response": "CASTILLO", "turn_count": 2}),
            4: (204, None),
        }[len(calls)]
        return result[0], json.dumps(result[1]).encode() if result[1] else None

    pool = _ControlledPool()
    service = ChatService(client=CoreChatClient(transport=transport), thread_pool_factory=lambda: pool)
    widget = ChatView(service)
    widget.set_chat_supported(True)
    artifact = replace(ARTIFACT, format="GGUF", artifact_id="physical", content_id="a"*64,
                       chat_context=entry.chat_context)
    widget.set_artifact(artifact)
    widget.set_gguf_run_target(artifact.content_id)
    assert widget._context_combo.isHidden()
    assert widget._run_button.isEnabled()
    widget._persistent_gguf_button.click()
    assert not calls
    pool.release()
    assert service.has_observed_chat
    assert service.has_session

    for prompt in ("Recuerda CASTILLO", "¿Qué palabra?"):
        widget._prompt.setPlainText(prompt)
        widget._send_button.click()
        assert not widget._send_button.isEnabled()
        assert not widget._close_button.isEnabled()
        assert not service.send_turn("otro")
        pool.release()

    assert "Entendido." in widget._history.toPlainText()
    assert "Asistente (2): CASTILLO" in widget._history.toPlainText()
    widget._close_button.click()
    pool.release()
    assert not service.has_observed_chat
    assert not service.has_session
    assert widget._run_button.isEnabled()
    assert calls == [
        ("POST", "/v1/chat/sessions", {
            "model_id": ARTIFACT.model_id, "mode": "observed_gguf", "device": "CPU",
            "content_id": "a"*64, "artifact_id": "physical", "filename": ARTIFACT.filename,
            "quantization": ARTIFACT.quantization,
        }),
        ("POST", "/v1/chat/sessions/session/turns", {"prompt": "Recuerda CASTILLO"}),
        ("POST", "/v1/chat/sessions/session/turns", {"prompt": "¿Qué palabra?"}),
        ("DELETE", "/v1/chat/sessions/session", None),
    ]


@pytest.mark.parametrize("cancel_first, confirm", [(True, True), (False, True), (False, False)])
def test_cancelled_turn_preserves_visual_prompt_and_never_publishes_late_reply(qapp, tmp_path, cancel_first, confirm):
    from dataclasses import replace
    from castlearq_desktop.storage.conversation_store import ConversationStore

    operation = None
    requests = []
    def transport(method, path, raw, timeout):
        nonlocal operation
        body = json.loads(raw) if raw else None
        requests.append((method, path, body))
        if path == CHAT_SESSIONS_PATH:
            return 201, b'{"session_id":"sid","model_id":"demo-model","mode":"observed_gguf","cancel_supported":true}'
        if path.endswith("/turns"):
            assert body["operation_id"] == operation
            assert body["max_tokens"] == 512
            return 200, json.dumps({"operation_id": operation, "response": "respuesta tardía", "turn_count": 1}).encode()
        if path.endswith("/cancel"):
            assert body == {"operation_id": operation}
            if confirm:
                return 200, json.dumps({"operation_id": operation, "status": "cancelled", "session_status": "closed"}).encode()
            return 503, b'{"error_code":"CHAT_CANCEL_UNCONFIRMED"}'
        if method == "DELETE":
            return 204, None
        raise AssertionError(path)

    pool = _ControlledPool()
    service = ChatService(client=CoreChatClient(transport=transport), thread_pool_factory=lambda: pool)
    store = ConversationStore(str(tmp_path / "cancel.sqlite3"))
    view = ChatView(service, store)
    view.set_chat_supported(True)
    view.set_artifact(replace(ARTIFACT, format="GGUF", content_id="a"*64))
    view.set_gguf_run_target("a"*64)
    assert view._stop_button.isHidden()
    view._persistent_gguf_button.click()
    pool.release()
    assert not view._stop_button.isEnabled()
    view._token_limit.setValue(512)
    view._prompt.setPlainText("mensaje a cancelar")
    view._send_button.click()
    operation = service._turn_operation_id
    assert operation and view._stop_button.isEnabled()
    assert not view._token_limit.isEnabled()
    view._stop_button.click()
    assert not view._stop_button.isEnabled()
    assert not service.cancel_turn()
    assert not service.send_turn("otro")
    assert "Deteniendo generación" in view._status.text()
    if cancel_first:
        pool._runnables.pop(1).run()
    else:
        pool.release()
    assert service.is_busy
    assert "respuesta tardía" not in view._history.toPlainText()
    pool.release()
    assert not service.is_busy
    assert not view._send_button.isEnabled()
    assert "mensaje a cancelar" in view._history.toPlainText()
    assert "respuesta tardía" not in view._history.toPlainText()
    assert view._messages == []
    assert not view.history_panel.pending
    assert store.list_conversations() == []
    assert ("Generación detenida" if confirm else "no pudo confirmar") in view._status.text()
    view._close_button.click()
    pool.release()
    assert not service.has_session
    assert view._persistent_gguf_button.isEnabled()
    assert view._token_limit.isEnabled() and view._token_limit.value() == 512


def test_vulkan_chat_uses_announced_device_only_when_selected(qapp, tmp_path):
    from dataclasses import replace
    from castlearq_desktop.core.artifacts_client import VulkanChatDevice
    from castlearq_desktop.storage.conversation_store import ConversationStore

    calls = []
    answers = iter(("Entendido.", "CASTILLO."))
    def transport(method, path, raw, timeout):
        body = json.loads(raw) if raw else None
        calls.append((method, path, body))
        if path == CHAT_SESSIONS_PATH:
            assert body["device"] == "Vulkan0"
            return 201, b'{"session_id":"sid","mode":"observed_gguf","device":"Vulkan0","cancel_supported":true}'
        if method == "DELETE":
            return 204, None
        assert path.endswith("/turns")
        assert body["max_tokens"] == 32
        assert body["operation_id"]
        count = len([call for call in calls if call[1].endswith("/turns")])
        return 200, json.dumps({
            "operation_id": body["operation_id"], "response": next(answers), "turn_count": count,
        }).encode()

    pool = _ControlledPool()
    service = ChatService(client=CoreChatClient(transport=transport), thread_pool_factory=lambda: pool)
    store = ConversationStore(str(tmp_path / "vulkan.sqlite3"))
    view = ChatView(service, store)
    view.set_chat_supported(True)
    view.set_gguf_run_target("a"*64)
    artifact = replace(ARTIFACT, format="GGUF", content_id="a"*64)
    view.set_artifact(artifact)
    assert view._device_combo.isHidden()
    view.set_artifact(replace(artifact, chat_vulkan=VulkanChatDevice("Vulkan0", "GPU registrada")))
    assert view._device_combo.currentData() == "CPU"
    assert not view._device_combo.isHidden()
    view._device_combo.setCurrentIndex(1)
    assert "Vulkan0" in view._device_combo.currentText()
    assert view._run_button.isHidden()
    view._persistent_gguf_button.click()
    assert not view._device_combo.isEnabled()
    pool.release()
    for prompt, expected in (("Recuerda CASTILLO.", "Entendido."), ("¿Qué palabra?", "CASTILLO.")):
        view._prompt.setPlainText(prompt)
        view._send_button.click()
        assert not view._send_button.isEnabled()
        assert view._stop_button.isEnabled()
        pool.release()
        assert expected in view._history.toPlainText()
    _wait_for_history(qapp, view.history_panel)
    assert store.list_conversations()[0]["message_count"] == 4
    view._close_button.click()
    pool.release()
    assert not service.has_session


@pytest.mark.parametrize("device", ["CPU", "Vulkan0"])
@pytest.mark.parametrize("announced", [False, True])
def test_generation_token_limit_is_editable_before_open_and_per_turn(qapp, device, announced):
    from dataclasses import replace
    from PySide6.QtTest import QTest
    from castlearq_desktop.core.artifacts_client import VulkanChatDevice

    calls = []
    changed_limit = 768 if announced else 384
    replies = iter([
        (200, "Entendido."),
        (422, None),
        (200, "CASTILLO."),
    ])

    def transport(method, path, raw, timeout):
        body = json.loads(raw) if raw else None
        calls.append((method, path, body))
        if path == CHAT_SESSIONS_PATH:
            assert body["device"] == device
            session = {
                "session_id": "tokens-session", "mode": "observed_gguf",
                "device": device, "cancel_supported": True,
            }
            if announced:
                session["generation_limits"] = {
                    "min_tokens": 1, "default_max_tokens": 32, "max_tokens": 1022,
                    "scope": "session_context_ceiling", "context_tokens": 1024,
                }
            return 201, json.dumps(session).encode()
        if method == "DELETE":
            return 204, None
        assert path == f"{CHAT_SESSIONS_PATH}/tokens-session/turns"
        status, content = next(replies)
        if status == 422:
            return status, b'{"error_code":"CHAT_CONTEXT_EXCEEDED"}'
        return 200, json.dumps({
            "operation_id": body["operation_id"], "response": content,
            "turn_count": 1 if content == "Entendido." else 2,
        }).encode()

    pool = _ControlledPool()
    service = ChatService(client=CoreChatClient(transport=transport), thread_pool_factory=lambda: pool)
    view = ChatView(service)
    assert view._token_limit.isHidden()
    view.set_chat_supported(True)
    view.set_artifact(replace(
        ARTIFACT, format="GGUF", content_id="a" * 64,
        chat_vulkan=VulkanChatDevice("Vulkan0", "GPU de prueba") if device == "Vulkan0" else None,
    ))
    view.set_gguf_run_target("a" * 64)
    if device == "Vulkan0":
        view._device_combo.setCurrentIndex(1)
    spin = view._token_limit
    assert not spin.isHidden() and spin.isEnabled()
    assert spin.accessibleName() == "Máximo de tokens"
    assert (spin.minimum(), spin.value(), spin.maximum()) == (1, 32, 512)
    editor = spin.lineEdit()
    editor.selectAll()
    QTest.keyClicks(editor, "1")
    assert spin.value() == 1
    spin.stepUp()
    assert spin.value() == 2
    editor.selectAll()
    QTest.keyClicks(editor, "512")
    assert spin.value() == 512
    view._persistent_gguf_button.click()
    assert not spin.isEnabled()
    pool.release()
    assert spin.isEnabled() and spin.value() == 512
    assert spin.maximum() == (1022 if announced else 512)

    view._prompt.setPlainText("Recuerda CASTILLO.")
    view._send_button.click()
    assert not spin.isEnabled()
    pool.release()
    assert spin.isEnabled()
    assert "Entendido." in view._history.toPlainText()
    assert calls[-1][2]["max_tokens"] == 512

    editor.selectAll()
    QTest.keyClicks(editor, "2048")
    assert not view._token_error.isHidden()
    assert not view._send_button.isEnabled()
    view._prompt.setPlainText("No se debe enviar.")
    view._on_send()
    assert not service.is_busy
    assert len(calls) == 2

    editor.selectAll()
    QTest.keyClicks(editor, str(changed_limit))
    assert spin.value() == changed_limit and view._token_error.isHidden()
    view._prompt.setPlainText("¿Qué palabra?")
    view._send_button.click()
    assert not spin.isEnabled()
    pool.release()
    assert spin.isEnabled() and spin.value() == changed_limit
    assert "La conversación supera el contexto" in view._status.text()
    assert "Entendido." in view._history.toPlainText()
    assert service.session_id == "tokens-session"

    assert view._prompt.toPlainText() == "¿Qué palabra?"
    view._send_button.click()
    pool.release()
    assert "Entendido." in view._history.toPlainText()
    assert "Asistente (2): CASTILLO." in view._history.toPlainText()
    assert service.session_id == "tokens-session"
    assert [body["max_tokens"] for _, path, body in calls if path.endswith("/turns")] == [512, changed_limit, changed_limit]
    assert sum(path == CHAT_SESSIONS_PATH for _, path, _ in calls) == 1
    view._close_button.click()
    pool.release()
    assert not service.has_session
    assert spin.isEnabled() and spin.maximum() == 512
    if announced:
        assert not view._token_error.isHidden()
        assert not view._persistent_gguf_button.isEnabled()
        editor.selectAll()
        QTest.keyClicks(editor, "384")
        assert view._persistent_gguf_button.isEnabled()
    else:
        assert spin.value() == changed_limit


def _wait_for_history(qapp, panel):
    from PySide6.QtTest import QTest

    for _ in range(250):
        qapp.processEvents()
        if not panel.pending:
            return
        QTest.qWait(10)
    pytest.fail("History worker did not finish")


@pytest.mark.parametrize("device", ["CPU", "Vulkan0"])
def test_persisted_chat_reopens_offline_after_window_close(qapp, tmp_path, monkeypatch, device):
    from dataclasses import replace
    from threading import Event

    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QMessageBox
    from castlearq_desktop.core.artifacts_client import VulkanChatDevice
    from castlearq_desktop.ui.main_window import MainWindow

    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    calls = []
    response = 'Código:\n```python\n  print("<ñ>")\n```'

    def transport(method, path, raw, timeout):
        body = json.loads(raw) if raw else None
        calls.append((method, path, body))
        if path == CHAT_SESSIONS_PATH:
            assert body["device"] == device
            return 201, json.dumps({
                "session_id": "ephemeral", "mode": "observed_gguf", "device": device,
                "cancel_supported": True, "model_id": ARTIFACT.model_id,
            }).encode()
        if method == "DELETE":
            return 204, None
        assert path.endswith("/turns")
        assert body["max_tokens"] == 96
        return 200, json.dumps({
            "operation_id": body["operation_id"], "response": response, "turn_count": 1,
        }).encode()

    first = MainWindow()
    chat = first._chat_view
    first._stacked.setCurrentWidget(chat)
    first.show()
    pool = _ControlledPool()
    first._chat_service._client = CoreChatClient(transport=transport)
    first._chat_service._thread_pool_factory = lambda: pool
    artifact = replace(
        ARTIFACT, format="GGUF", artifact_id="physical", content_id="a" * 64,
        chat_vulkan=VulkanChatDevice("Vulkan0", "Intel Arc Pro B70"),
    )
    chat.set_chat_supported(True)
    chat.set_artifact(artifact)
    chat.set_gguf_run_target(artifact.content_id)
    chat._device_combo.setCurrentIndex(chat._device_combo.findData(device))
    chat._token_limit.setValue(96)
    chat._history_button.click()
    panel = chat.history_panel
    _wait_for_history(qapp, panel)
    assert panel.isVisible()
    chat._persistent_gguf_button.click()
    pool.release()

    chat._prompt.setPlainText("Conversación que se conserva")
    chat._send_button.click()
    assert not panel.isEnabled()
    pool.release()
    _wait_for_history(qapp, panel)
    assert "(activa)" in panel.entries.item(0).text()
    panel.new_requested.emit()
    assert first._chat_service.has_session
    pool.release()
    assert not first._chat_service.has_session

    chat._persistent_gguf_button.click()
    pool.release()
    chat._prompt.setPlainText("¿Vulkan?\n  Explícalo")
    chat._send_button.click()
    assert not panel.isEnabled()
    allow_save = Event()
    real_save = panel._store.save_conversation

    def held_save(*args, **kwargs):
        if not allow_save.wait(5):
            raise OSError("test timed out")
        real_save(*args, **kwargs)

    monkeypatch.setattr(panel._store, "save_conversation", held_save)
    pool.release()
    try:
        assert panel.pending
        assert not first.close()
        pool.release()
        qapp.processEvents()
        assert first.isVisible()
        assert first._waiting_for_history
    finally:
        allow_save.set()
    _wait_for_history(qapp, panel)
    qapp.processEvents()
    assert not first.isVisible()

    second = MainWindow()
    offline_chat = second._chat_view
    second._stacked.setCurrentWidget(offline_chat)
    second.show()

    def unexpected_http(*_args):
        pytest.fail("Opening local history must not request Core")

    second._chat_service._client = CoreChatClient(transport=unexpected_http)
    offline_chat._history_button.click()
    panel = offline_chat.history_panel
    _wait_for_history(qapp, panel)
    assert panel.entries.count() == 2
    row = next(
        panel.entries.item(i) for i in range(2)
        if panel.entries.item(i).text().startswith("¿Vulkan?")
    )
    panel.entries.setCurrentItem(row)
    _wait_for_history(qapp, panel)
    assert "¿Vulkan? Explícalo" in panel.details.text()
    assert ARTIFACT.model_id in panel.details.text()
    assert f"{device} ·" in panel.details.text()
    assert "96 tokens" in panel.details.text()
    assert "Contexto desconocido" in panel.details.text()
    assert "Core está desconectado" in panel.resume_status.text()
    assert "¿Vulkan?\n  Explícalo" in panel.transcript.toPlainText()
    assert response in panel.transcript.toPlainText()
    assert row.data(Qt.ItemDataRole.UserRole)["artifact_id"] == "physical"
    assert offline_chat._artifact is None
    second._on_artifacts_finished([])
    _wait_for_history(qapp, panel)
    assert "El artefacto original no está disponible" in panel.resume_status.text()
    assert response in panel.transcript.toPlainText()
    assert calls[-1][0] == "DELETE"

    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.No)
    panel.delete_button.click()
    assert panel.entries.count() == 2
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)
    panel.delete_button.click()
    _wait_for_history(qapp, panel)
    assert panel.entries.count() == 1
    panel.entries.setCurrentRow(0)
    _wait_for_history(qapp, panel)
    assert "Conversación que se conserva" in panel.transcript.toPlainText()
    assert "¿Vulkan?" not in panel.transcript.toPlainText()
    second.close()


def test_history_waits_for_confirmed_close_before_deleting_active(qapp, tmp_path, monkeypatch):
    from dataclasses import replace

    from PySide6.QtWidgets import QMessageBox
    from castlearq_desktop.storage.conversation_store import ConversationStore

    close_results = iter([(503, b'{"error_code":"CHAT_CLOSE_UNCONFIRMED"}'), (204, None)])
    def transport(method, path, raw, timeout):
        if method == "DELETE":
            return next(close_results)
        if path == CHAT_SESSIONS_PATH:
            return 201, b'{"session_id":"sid","mode":"observed_gguf","cancel_supported":true}'
        body = json.loads(raw)
        return 200, json.dumps({
            "operation_id": body["operation_id"], "response": "Respuesta", "turn_count": 1,
        }).encode()

    pool = _ControlledPool()
    service = ChatService(client=CoreChatClient(transport=transport), thread_pool_factory=lambda: pool)
    store = ConversationStore(str(tmp_path / "history.sqlite3"))
    chat = ChatView(service, store)
    chat.show()
    chat.set_chat_supported(True)
    chat.set_artifact(replace(ARTIFACT, format="GGUF", content_id="a" * 64))
    chat.set_gguf_run_target("a" * 64)
    chat._history_button.click()
    chat._persistent_gguf_button.click()
    pool.release()
    chat._prompt.setPlainText("Texto")
    chat._send_button.click()
    pool.release()
    panel = chat.history_panel
    _wait_for_history(qapp, panel)
    monkeypatch.setattr(QMessageBox, "question", lambda *_: QMessageBox.StandardButton.Yes)

    for expected_count in (1, 0):
        panel.entries.setCurrentRow(0)
        _wait_for_history(qapp, panel)
        panel.delete_button.click()
        assert len(store.list_conversations()) == 1
        assert service.has_session
        pool.release()
        _wait_for_history(qapp, panel)
        assert len(store.list_conversations()) == expected_count
    assert not service.has_session
    chat.close()


def test_rejected_turn_and_failed_write_preserve_previous_turns(qapp, tmp_path):
    from dataclasses import replace
    import sqlite3

    from castlearq_desktop.storage.conversation_store import ConversationStore

    def transport(method, path, raw, timeout):
        if path == CHAT_SESSIONS_PATH:
            return 201, b'{"session_id":"sid","mode":"observed_gguf","cancel_supported":true}'
        if method == "DELETE":
            return 204, None
        body = json.loads(raw)
        if body["prompt"] == "Demasiado contexto":
            return 422, b'{"error_code":"CHAT_CONTEXT_EXCEEDED"}'
        return 200, json.dumps({
            "operation_id": body["operation_id"],
            "response": f"Respuesta para {body['prompt']}",
            "turn_count": 1 if body["prompt"] == "Primero" else 2,
        }).encode()

    pool = _ControlledPool()
    service = ChatService(client=CoreChatClient(transport=transport), thread_pool_factory=lambda: pool)
    path = tmp_path / "history.sqlite3"
    store = ConversationStore(str(path))
    chat = ChatView(service, store)
    chat.show()
    chat.set_chat_supported(True)
    chat.set_artifact(replace(ARTIFACT, format="GGUF", content_id="a" * 64))
    chat.set_gguf_run_target("a" * 64)
    chat._history_button.click()
    chat._persistent_gguf_button.click()
    pool.release()
    panel = chat.history_panel

    def send(prompt):
        chat._prompt.setPlainText(prompt)
        chat._send_button.click()
        pool.release()
        _wait_for_history(qapp, panel)

    send("Primero")
    cid = store.list_conversations()[0]["id"]
    original = store.load_conversation(cid)
    assert len(original) == 2
    send("Demasiado contexto")
    assert store.load_conversation(cid) == original
    assert chat._prompt.toPlainText() == "Demasiado contexto"

    with sqlite3.connect(path) as connection:
        connection.execute("""
            CREATE TRIGGER fail_assistant BEFORE INSERT ON messages WHEN NEW.turn_index = 3
            BEGIN SELECT RAISE(ABORT, 'forced'); END
        """)
    send("Segundo")
    assert panel.has_unsaved
    assert panel.retry_button.isVisible()
    assert "No se pudo guardar" in panel.notice.text()
    assert store.load_conversation(cid) == original
    with sqlite3.connect(path) as connection:
        connection.execute("DROP TRIGGER fail_assistant")
    panel.retry_button.click()
    _wait_for_history(qapp, panel)
    assert not panel.has_unsaved
    assert store.load_conversation(cid) == original + [
        {"role": "user", "content": "Segundo"},
        {"role": "assistant", "content": "Respuesta para Segundo"},
    ]
    chat._close_button.click()
    pool.release()
    chat.close()


@pytest.mark.parametrize("device", ["CPU", "Vulkan0"])
def test_resume_reopened_conversation_appends_to_original_id(qapp, tmp_path, device):
    from dataclasses import replace

    from PySide6.QtCore import Qt

    from castlearq_desktop.core.artifacts_client import VulkanChatDevice
    from castlearq_desktop.storage.conversation_store import ConversationStore

    fingerprint = "f" * 64
    vulkan = device != "CPU"
    current_device = "Vulkan3" if vulkan else device
    path = str(tmp_path / "resume.sqlite3")
    store = ConversationStore(path)
    artifact = replace(
        ARTIFACT, format="GGUF", artifact_id="physical", content_id="a" * 64,
        chat_restore_supported=True,
        chat_vulkan=VulkanChatDevice("Vulkan3", "Arc Pro", fingerprint) if vulkan else None,
    )
    old = [
        {"role": "user", "content": "Recuerda Ñ.\n  Literal", "max_tokens": 64},
        {"role": "assistant", "content": "Entendido.\n`Ñ`"},
    ]
    store.save_conversation(
        "local-conversation", old, model_id=artifact.model_id, artifact_filename=artifact.filename,
        artifact_id=artifact.artifact_id, content_id=artifact.content_id, backend="gguf",
        device=device, device_fingerprint=fingerprint if vulkan else None, max_tokens=96,
    )
    before = store.list_conversations()[0]
    transport_calls = []
    attempts = 0
    opened = 0
    measured = {"generated_tokens": 5, "generation_time_seconds": .25,
                "generation_tokens_per_second": 16.0, "source": "llama_server_json"}

    def transport(method, url, raw, timeout):
        nonlocal attempts, opened
        body = json.loads(raw) if raw else None
        transport_calls.append((method, url, body))
        if url == CHAT_SESSIONS_PATH:
            opened += 1
            assert body["device"] == current_device
            assert body["model_id"] == artifact.model_id
            assert body["artifact_id"] == artifact.artifact_id
            assert body["content_id"] == artifact.content_id
            assert body.get("device_fingerprint") == (fingerprint if vulkan else None)
            sent = [{"role": message["role"], "content": message["content"]} for message in old]
            if opened == 2:
                sent.extend([
                    {"role": "user", "content": "¿Qué letra?"},
                    {"role": "assistant", "content": "Ñ."},
                ])
            assert body["initial_history"] == sent
            return 201, json.dumps({
                "session_id": f"new-session-{opened}", "model_id": artifact.model_id, "mode": "observed_gguf",
                "restored_turn_count": opened, "device": current_device, "cancel_supported": True,
                **({"device_fingerprint": fingerprint} if vulkan else {}),
            }).encode()
        if method == "DELETE":
            return 204, None
        if url.endswith("/cancel"):
            return 200, json.dumps({
                "operation_id": body["operation_id"], "status": "cancelled", "session_status": "closed",
            }).encode()
        attempts += 1
        if attempts == 1:
            return 422, b'{"error_code":"CHAT_CONTEXT_EXCEEDED"}'
        return 200, json.dumps({
            "operation_id": body["operation_id"], "response": "Ñ.", "turn_count": 2,
            "runtime_metrics": measured,
        }).encode()

    pool = _ControlledPool()
    service = ChatService(client=CoreChatClient(transport=transport), thread_pool_factory=lambda: pool)
    chat = ChatView(service, ConversationStore(path))
    chat.show()
    chat._history_button.click()
    panel = chat.history_panel
    _wait_for_history(qapp, panel)
    panel.entries.setCurrentRow(0)
    _wait_for_history(qapp, panel)
    assert "Recuerda Ñ." in panel.transcript.toPlainText()
    assert not panel.resume_button.isEnabled()
    assert not transport_calls
    chat.set_chat_supported(True)
    panel.set_available_artifacts([])
    assert "El artefacto original no está disponible" in panel.resume_status.text()
    assert not panel.resume_button.isEnabled()
    if vulkan:
        panel.set_available_artifacts([replace(artifact, chat_vulkan=VulkanChatDevice(
            device, "Mismo nombre", "b" * 64,
        ))])
        assert "El dispositivo Vulkan original no está disponible" in panel.resume_status.text()
        assert not panel.resume_button.isEnabled()
    panel.set_available_artifacts([replace(artifact, chat_restore_supported=False)])
    assert "Core no anuncia la restauración" in panel.resume_status.text()
    assert not panel.resume_button.isEnabled()
    panel.set_available_artifacts([artifact])
    chat.set_gguf_run_target(artifact.content_id)
    assert panel.resume_button.isEnabled()
    panel.resume_button.click()
    assert "Preparando" in panel.resume_status.text()
    pool.release()
    assert [method for method, _, _ in transport_calls] == ["POST"]
    assert service.has_session
    assert chat._conversation_id == "local-conversation"
    assert chat._token_limit.value() == 96
    assert chat._device_combo.currentData() == (current_device if vulkan else "CPU")
    assert "Sesión activa" in panel.resume_status.text()

    chat._prompt.setPlainText("¿Qué letra?")
    chat._send_button.click()
    pool.release()
    assert "contexto" in chat._status.text()
    assert store.list_conversations()[0]["message_count"] == 2
    chat._token_limit.setValue(64)
    chat._send_button.click()
    pool.release()
    _wait_for_history(qapp, panel)
    (after,) = store.list_conversations()
    assert after["id"] == before["id"]
    assert after["created_at"] == before["created_at"]
    assert after["device"] == current_device
    assert after["message_count"] == 4
    assert after["max_tokens"] == 64
    assert store.load_conversation("local-conversation", include_generation_settings=True) == [
        old[0], old[1] | {"max_tokens": None},
        {"role": "user", "content": "¿Qué letra?", "max_tokens": 64},
        {"role": "assistant", "content": "Ñ.", "max_tokens": None, "runtime_metrics": measured},
    ]
    chat._close_button.click()
    pool.release()
    assert not service.has_session
    assert panel.resume_button.isEnabled()
    chat.close()

    store.save_conversation("other", [{"role": "user", "content": "Otro historial"}])
    new_service = ChatService(client=CoreChatClient(transport=transport), thread_pool_factory=lambda: pool)
    reopened = ChatView(new_service, ConversationStore(path))
    reopened.show()
    reopened.set_chat_supported(True)
    reopened.set_gguf_run_target(artifact.content_id)
    reopened._history_button.click()
    panel = reopened.history_panel
    panel.set_available_artifacts([artifact])
    _wait_for_history(qapp, panel)
    items = {
        panel.entries.item(i).data(Qt.ItemDataRole.UserRole)["id"]: panel.entries.item(i)
        for i in range(panel.entries.count())
    }
    panel.entries.setCurrentItem(items["local-conversation"])
    _wait_for_history(qapp, panel)
    assert "Tokens generados: 5" in panel.saved_metrics.text()
    panel.resume_button.click()
    pool.release()
    assert new_service.has_session and opened == 2
    assert reopened._turn_metrics.isHidden()

    reopened._prompt.setPlainText("Se cancela")
    reopened._send_button.click()
    assert not panel.isEnabled()
    reopened._stop_button.click()
    pool._runnables.pop(1).run()
    pool.release()
    assert "Se cancela" not in panel.transcript.toPlainText()
    assert reopened._turn_metrics.isHidden()
    assert len(store.load_conversation("local-conversation")) == 4

    panel.entries.setCurrentItem(items["other"])
    assert new_service.has_session
    assert "Otro historial" not in panel.transcript.toPlainText()
    pool.release()
    _wait_for_history(qapp, panel)
    assert not new_service.has_session
    assert "Otro historial" in panel.transcript.toPlainText()
    assert panel.saved_metrics.isHidden()
    assert len(store.load_conversation("local-conversation")) == 4
    reopened.close()


def test_resume_missing_confirmation_cleans_up_new_session(qapp, tmp_path):
    from dataclasses import replace

    from castlearq_desktop.storage.conversation_store import ConversationStore

    path = str(tmp_path / "resume-unconfirmed.sqlite3")
    store = ConversationStore(path)
    old = [{"role": "user", "content": "Antes"}, {"role": "assistant", "content": "Sí"}]
    artifact = replace(ARTIFACT, format="GGUF", artifact_id="id", content_id="a" * 64, chat_restore_supported=True)
    store.save_conversation(
        "local", old, model_id=artifact.model_id, artifact_id=artifact.artifact_id, content_id=artifact.content_id,
        backend="gguf", device="CPU",
    )
    calls = []

    def transport(method, url, raw, timeout):
        calls.append((method, url))
        if method == "POST":
            return 201, b'{"session_id":"unconfirmed","mode":"observed_gguf","cancel_supported":true,"device":"CPU"}'
        return 204, None

    pool = _ControlledPool()
    service = ChatService(client=CoreChatClient(transport=transport), thread_pool_factory=lambda: pool)
    chat = ChatView(service, store)
    chat.show()
    chat.set_chat_supported(True)
    panel = chat.history_panel
    panel.set_available_artifacts([artifact])
    chat._history_button.click()
    _wait_for_history(qapp, panel)
    panel.entries.setCurrentRow(0)
    _wait_for_history(qapp, panel)
    panel.resume_button.click()
    pool.release()
    assert calls == [("POST", CHAT_SESSIONS_PATH), ("DELETE", CHAT_SESSIONS_PATH + "/unconfirmed")]
    assert not service.has_session
    assert "Core no confirmó la restauración" in panel.resume_status.text()
    assert not chat._send_button.isEnabled()
    assert store.load_conversation("local") == old
    chat.close()


def test_legacy_vulkan_transcript_requires_original_pci_fingerprint(qapp, tmp_path):
    from dataclasses import replace

    from castlearq_desktop.core.artifacts_client import VulkanChatDevice
    from castlearq_desktop.storage.conversation_store import ConversationStore

    store = ConversationStore(str(tmp_path / "legacy-vulkan.sqlite3"))
    artifact = replace(
        ARTIFACT, format="GGUF", artifact_id="id", content_id="a" * 64, chat_restore_supported=True,
        chat_vulkan=VulkanChatDevice("Vulkan0", "Arc Pro", "f" * 64),
    )
    old = [{"role": "user", "content": "Antes"}, {"role": "assistant", "content": "Sí"}]
    store.save_conversation(
        "local", old, model_id=artifact.model_id, artifact_id=artifact.artifact_id, content_id=artifact.content_id,
        backend="gguf", device="Vulkan0",
    )
    pool = _ControlledPool()
    chat = ChatView(ChatService(thread_pool_factory=lambda: pool), store)
    chat.show()
    chat.set_chat_supported(True)
    panel = chat.history_panel
    panel.set_available_artifacts([artifact])
    chat._history_button.click()
    _wait_for_history(qapp, panel)
    panel.entries.setCurrentRow(0)
    _wait_for_history(qapp, panel)
    assert "Falta la identidad PCI original" in panel.resume_status.text()
    assert "Antes" in panel.transcript.toPlainText()
    assert not panel.resume_button.isEnabled()
    assert not pool._runnables
    chat.close()


@pytest.mark.parametrize("case", ["cpu", "vulkan", "vulkan-no-offload", "vulkan-selection", "legacy"])
def test_chat_presents_only_measured_execution_information(qapp, case):
    from dataclasses import replace

    from castlearq_desktop.core.artifacts_client import VulkanChatDevice

    vulkan = case.startswith("vulkan")
    device = "Vulkan0" if vulkan else "CPU"
    if case in ("cpu", "vulkan", "vulkan-no-offload"):
        evidence = {
            "engine": "llama.cpp", "requested_device": device, "acceleration": "Vulkan" if vulkan else "CPU",
            "source": "runtime_load_observation",
            "device": {"identifier": device, "name": "Intel Arc Pro B70" if vulkan else "CPU"},
        }
        if vulkan:
            evidence["physical_identity"] = {"status": "verified", "pci_bdf": "0000:03:00.0"}
            if case == "vulkan":
                evidence["offload"] = {"status": "full", "layers_offloaded": 29, "layers_total": 29}
    else:
        evidence = None

    turns = 0
    def transport(method, path, raw, timeout):
        nonlocal turns
        body = json.loads(raw) if raw else None
        if path == CHAT_SESSIONS_PATH:
            return 201, json.dumps({
                "session_id": "sid", "mode": "observed_gguf", "model_id": ARTIFACT.model_id,
                "device": device, "cancel_supported": True, "execution_evidence": evidence,
            }).encode()
        if method == "DELETE":
            return 204, None
        turns += 1
        if turns == 2:
            return 422, b'{"error_code":"CHAT_CONTEXT_EXCEEDED"}'
        data = {"response": "Respuesta", "turn_count": turns, "operation_id": body["operation_id"]}
        if evidence is not None:
            data["runtime_metrics"] = {
                "source": "llama_server_json", "generated_tokens": 5, "generation_time_seconds": .250,
                "generation_tokens_per_second": 16,
            }
        elif vulkan:
            data["generated_tokens"] = 7
        return 200, json.dumps(data).encode()

    pool = _ControlledPool()
    service = ChatService(client=CoreChatClient(transport=transport), thread_pool_factory=lambda: pool)
    view = ChatView(service)
    view.set_chat_supported(True)
    view.set_artifact(replace(
        ARTIFACT, format="GGUF", content_id="a" * 64,
        chat_vulkan=VulkanChatDevice("Vulkan0", "Arc") if vulkan else None,
    ))
    view.set_gguf_run_target("a" * 64)
    view._device_combo.setCurrentIndex(view._device_combo.findData(device))
    view._persistent_gguf_button.click()
    assert view._turn_metrics.isHidden()
    pool.release()

    execution = view._execution_info.text()
    assert f"Modelo: {ARTIFACT.model_id}" in execution
    assert f"Dispositivo seleccionado: {device}" in execution
    if evidence is not None:
        assert "Runtime: llama.cpp" in execution
    if case == "vulkan":
        assert "Intel Arc Pro B70 (PCI 0000:03:00.0)" in execution
        assert "GPU: 29/29 capas" in execution
    else:
        assert "29/29" not in execution
    if case == "vulkan-no-offload":
        assert "Intel Arc Pro B70 (PCI 0000:03:00.0)" in execution
        assert "Offload GPU: No disponible" in execution
    if evidence is None:
        assert "Dispositivo observado: No disponible" in execution

    view._prompt.setPlainText("Primer turno")
    view._send_button.click()
    assert view._turn_metrics.isHidden()
    pool.release()
    metrics = view._turn_metrics.text()
    if evidence is not None:
        assert "Tokens generados: 5" in metrics
        assert "Tiempo de generación: 0.25 s" in metrics
        assert "Decodificación: 16 tokens/s" in metrics
    else:
        assert "Decodificación: No disponible" in metrics
        assert "Tiempo de generación: No disponible" in metrics
        assert ("Tokens generados: 7" if vulkan else "Tokens generados: No disponible") in metrics

    view._prompt.setPlainText("Otro turno")
    view._send_button.click()
    assert view._turn_metrics.isHidden()
    pool.release()
    assert "contexto" in view._status.text()
    assert view._turn_metrics.isHidden()
    view._close_button.click()
    pool.release()
    assert view._execution_info.isHidden()


@pytest.mark.parametrize("invalid", [0, -1, True, float("inf"), float("nan"), "0.25"])
def test_invalid_generation_durations_do_not_break_chat_response(invalid):
    def transport(method, path, raw, timeout):
        return 200, json.dumps({
            "response": "Respuesta válida", "turn_count": 1, "runtime_metrics": {
                "source": "llama_server_json", "generated_tokens": 5, "generation_time_seconds": invalid,
                "generation_tokens_per_second": 16,
            },
        }).encode()

    result = CoreChatClient(transport=transport).send_turn("sid", "prueba")
    assert result.response == "Respuesta válida"
    assert result.metrics.generated_tokens == 5
    assert result.metrics.generation_time_seconds is None
    assert result.metrics.generation_tokens_per_second is None


@pytest.mark.parametrize("device", ["CPU", "Vulkan0"])
@pytest.mark.parametrize(("initial_context", "resume_context", "flexible"), [
    (1024, 2048, False), (2048, 2048, False), (2048, 1024, False),
    (1024, 8192, True), (2048, 12288, True), (8192, 4096, True), (3072, 3328, True),
])
def test_context_choice_reopens_with_original_history_and_new_confirmed_slot(
    qapp, tmp_path, device, initial_context, resume_context, flexible,
):
    from dataclasses import replace

    from PySide6.QtTest import QTest
    from castlearq_desktop.core.artifacts_client import ChatContextProfiles, FlexibleChatContext, VulkanChatDevice
    from castlearq_desktop.storage.conversation_store import ConversationStore

    store = ConversationStore(str(tmp_path / "history.sqlite3"))
    requests = []
    sessions = 0

    def transport(method, path, raw, timeout):
        nonlocal sessions
        body = json.loads(raw) if raw else None
        requests.append((method, path, body))
        if method == "DELETE":
            return 204, None
        if path == CHAT_SESSIONS_PATH:
            sessions += 1
            chosen = body["context_size"]
            assert chosen == (initial_context if sessions == 1 else resume_context)
            assert body["device"] == device
            assert body["artifact_id"] == "physical"
            response = {
                "session_id": f"session-{sessions}", "mode": "observed_gguf", "model_id": ARTIFACT.model_id,
                "device": device, "cancel_supported": True, "context_size": chosen,
                "generation_limits": {"min_tokens": 1, "default_max_tokens": 32, "max_tokens": 1022,
                                      "scope": "session_context_ceiling", "context_tokens": chosen},
            }
            if sessions == 2:
                response["restored_turn_count"] = 1
            if device != "CPU":
                response["device_fingerprint"] = "f" * 64
            return 201, json.dumps(response).encode()
        assert body["max_tokens"] == 32
        response = {
            "operation_id": body["operation_id"], "response": "Respuesta", "turn_count": sessions,
            "runtime_metrics": {"source": "llama_server_json", "generated_tokens": sessions},
        }
        return 200, json.dumps(response).encode()

    pool = _ControlledPool()
    service = ChatService(client=CoreChatClient(transport=transport), thread_pool_factory=lambda: pool)
    view = ChatView(service, store)
    view.show()
    view.set_chat_supported(True)
    artifact = replace(
        ARTIFACT, format="GGUF", artifact_id="physical", content_id="a" * 64, chat_restore_supported=True,
        chat_vulkan=VulkanChatDevice("Vulkan0", "Arc", "f" * 64) if device != "CPU" else None,
        chat_context=ChatContextProfiles(
            1024, {device: (1024, 2048)}, {device: (4096,)},
            {device: FlexibleChatContext(1024, 16384, 256, (1024, 2048, 4096, 8192, 12288, 16384))}
            if flexible else {},
        ),
    )
    view.set_artifact(artifact)
    view.set_gguf_run_target(artifact.content_id)
    view._device_combo.setCurrentIndex(view._device_combo.findData(device))
    view._settings_button.setChecked(True)
    assert view._context_combo.isVisible()
    assert view._context_combo.currentData() == 1024
    assert view._token_limit.value() == 32
    combo = view._context_combo
    assert combo.isEditable() == flexible
    assert [combo.itemData(i) for i in range(combo.count()) if combo.model().item(i).isEnabled()] == (
        [1024, 2048, 4096, 8192, 12288, 16384] if flexible else [1024, 2048]
    )
    if flexible:
        assert "1024–16384 tokens, paso de 256" in view._context_status.text()
        for invalid in ("", "0", "1025", "16640", "-1024", "a", "1.25", "99999999999999999"):
            combo.setEditText(invalid)
            assert not view._persistent_gguf_button.isEnabled()
            view._on_start_observed()
            assert not requests
        combo.lineEdit().selectAll()
        QTest.keyClicks(combo.lineEdit(), str(initial_context))
        assert combo.selected_context() == initial_context
    else:
        combo.setCurrentIndex(combo.findData(initial_context))
    assert view._persistent_gguf_button.isEnabled()
    view._persistent_gguf_button.click()
    assert not view._context_combo.isEnabled()
    pool.release()
    assert f"{initial_context} tokens (contexto efectivo)" in view._context_status.text()
    view._prompt.setPlainText("Primera entrada")
    view._send_button.click()
    pool.release()
    panel = view.history_panel
    _wait_for_history(qapp, panel)
    (original,) = store.list_conversations()
    assert original["context_size"] == initial_context
    view._close_button.click()
    pool.release()
    assert not service.has_session

    panel.set_available_artifacts([artifact])
    view._history_button.click()
    _wait_for_history(qapp, panel)
    panel.entries.setCurrentRow(0)
    _wait_for_history(qapp, panel)
    assert panel.context_combo.selected_context() == initial_context
    if flexible:
        panel.context_combo.setEditText("16640")
        assert not panel.resume_button.isEnabled()
        suggested = panel.context_combo.findData(resume_context)
        if suggested >= 0:
            panel.context_combo.setCurrentIndex(suggested)
        else:
            panel.context_combo.setEditText(str(resume_context))
    else:
        panel.context_combo.setCurrentIndex(panel.context_combo.findData(resume_context))
    assert panel.resume_button.isEnabled()
    panel.resume_button.click()
    pool.release()
    assert f"{resume_context} tokens (contexto efectivo)" in view._context_status.text()
    assert service.session_id == "session-2"
    assert not panel.context_combo.isEnabled()
    assert requests[-1][2]["initial_history"] == [
        {"role": "user", "content": "Primera entrada"}, {"role": "assistant", "content": "Respuesta"},
    ]
    assert store.list_conversations()[0]["context_size"] == initial_context
    view._prompt.setPlainText("Segunda entrada")
    view._send_button.click()
    pool.release()
    _wait_for_history(qapp, panel)
    (updated,) = store.list_conversations()
    assert updated["id"] == original["id"]
    assert updated["context_size"] == resume_context and updated["message_count"] == 4
    assert f"Último contexto confirmado: {resume_context} tokens" in panel.details.text()
    messages = store.load_conversation(original["id"], include_generation_settings=True)
    assert [item["context_size"] for item in messages if item["role"] == "assistant"] == [initial_context, resume_context]
    assert [item["runtime_metrics"]["generated_tokens"] for item in messages if item["role"] == "assistant"] == [1, 2]
    view._close_button.click()
    pool.release()
    view.close()


@pytest.mark.parametrize("flexible", [False, True])
def test_rejected_downgrade_preserves_history(qapp, tmp_path, flexible):
    from dataclasses import replace

    from castlearq_desktop.core.artifacts_client import ChatContextProfiles, FlexibleChatContext
    from castlearq_desktop.storage.conversation_store import ConversationStore

    store = ConversationStore(str(tmp_path / "history.sqlite3"))
    known = replace(ARTIFACT, format="GGUF", content_id="a" * 64, artifact_id="physical",
                    chat_restore_supported=True, chat_context=ChatContextProfiles(1024, {"CPU": (1024,)}, {}))
    initial_context, reduced_context = (8192, 4096) if flexible else (2048, 1024)
    history = [
        {"role": "user", "content": "Texto anterior"},
        {"role": "assistant", "content": "Respuesta anterior", "context_size": initial_context,
         "runtime_metrics": {"source": "llama_server_json", "generated_tokens": 12}},
    ]
    store.save_conversation("original", history, ARTIFACT.model_id, ARTIFACT.filename,
                            artifact_id=known.artifact_id, content_id=known.content_id, backend="gguf", device="CPU")
    persisted = store.load_conversation("original", include_generation_settings=True)
    requests = []

    def transport(method, url, raw, timeout):
        requests.append(json.loads(raw))
        return 422, b'{"error_code":"CHAT_CONTEXT_EXCEEDED"}'

    pool = _ControlledPool()
    service = ChatService(client=CoreChatClient(transport=transport), thread_pool_factory=lambda: pool)
    view = ChatView(service, store)
    view.show()
    view.set_chat_supported(True)
    panel = view.history_panel
    panel.set_available_artifacts([replace(known, chat_context=None)])
    view._history_button.click()
    _wait_for_history(qapp, panel)
    panel.entries.setCurrentRow(0)
    _wait_for_history(qapp, panel)
    assert f"{initial_context} tokens" in panel.details.text()
    assert not panel.resume_button.isEnabled()
    panel.set_available_artifacts([known])
    assert panel.context_combo.currentData() is None
    assert not panel.resume_button.isEnabled()
    panel.set_available_artifacts([
        replace(known, chat_context=ChatContextProfiles(
            1024, {"CPU": (1024, 2048)}, {"CPU": (4096,)},
            {"CPU": FlexibleChatContext(1024, 16384, 256, (1024, 4096, 8192))} if flexible else {},
        )),
    ])
    assert panel.context_combo.selected_context() == initial_context
    assert panel.resume_button.isEnabled()
    assert not requests
    panel.context_combo.setCurrentIndex(panel.context_combo.findData(reduced_context))
    panel.resume_button.click()
    pool.release()
    assert requests[0]["context_size"] == reduced_context
    assert requests[0]["initial_history"] == [
        {"role": "user", "content": "Texto anterior"}, {"role": "assistant", "content": "Respuesta anterior"},
    ]
    assert "El historial supera la ventana de contexto seleccionada" in panel.resume_status.text()
    assert not service.has_session
    assert "Respuesta anterior" in panel.transcript.toPlainText()
    (saved,) = store.list_conversations()
    assert saved["id"] == "original" and saved["context_size"] == initial_context and saved["message_count"] == 2
    assert store.load_conversation("original", include_generation_settings=True) == persisted
    assert panel.resume_button.isEnabled()
    view.close()


def test_openvino_history_reopens_offline_then_restores_without_duplicate_turns(qapp, tmp_path):
    from dataclasses import replace

    from castlearq_desktop.storage.conversation_store import ConversationStore

    artifact = replace(OPENVINO_ARTIFACT, openvino_chat_devices=("CPU",))
    store = ConversationStore(str(tmp_path / "conversations.sqlite3"))
    pool = _ControlledPool()
    calls = []
    opened = 0
    deny_restore = False
    malformed_turn = False
    turns = 0
    session = None

    def transport(method, path, raw, timeout):
        nonlocal opened, turns, session
        body = json.loads(raw) if raw else None
        calls.append((method, path, body))
        if method == "DELETE":
            assert path == f"{CHAT_SESSIONS_PATH}/{session}"
            return 204, None
        if path == CHAT_SESSIONS_PATH:
            assert body["mode"] == "openvino" and body["device"] == "CPU"
            assert body["artifact_id"] == artifact.artifact_id and body["content_id"] == artifact.content_id
            assert "context_size" not in body and "device_fingerprint" not in body
            if deny_restore:
                return 403, b'{"error_code":"ADMISSION_INSUFFICIENT_EVIDENCE"}'
            opened += 1
            session = f"openvino-{opened}"
            turns = len(body.get("initial_history", [])) // 2
            return 201, json.dumps({
                "session_id": session, "mode": "openvino", "backend": "openvino", "status": "ready",
                "model_id": body["model_id"], "device": body["device"], "cancel_supported": False,
                "artifact_id": body["artifact_id"], "content_id": body["content_id"],
                "restored_turn_count": turns,
                "generation_limits": {"min_tokens": 1, "default_max_tokens": 32,
                                      "max_tokens": 128, "scope": "legacy_contract"},
            }).encode()
        assert path == f"{CHAT_SESSIONS_PATH}/{session}/turns"
        assert body["max_tokens"] == 24 and "operation_id" not in body
        if not malformed_turn:
            turns += 1
        return 200, json.dumps({
            "session_id": session, "turn_count": turns, "response": f"Respuesta {turns}",
        }).encode()

    def view():
        service = ChatService(client=CoreChatClient(transport=transport), thread_pool_factory=lambda: pool)
        chat = ChatView(service, store)
        chat.show()
        return chat, service, chat.history_panel

    def send(chat, prompt):
        chat._prompt.setPlainText(prompt)
        chat._send_button.click()
        assert not chat._send_button.isEnabled()
        pool.release()
        _wait_for_history(qapp, chat.history_panel)

    chat, service, panel = view()
    chat.set_chat_supported(True)
    chat.set_artifact(artifact)
    chat._start_button.click()
    pool.release()
    assert service.has_openvino_chat and not service.supports_cancel
    assert chat._context_combo.isHidden() and chat._stop_button.isHidden()
    chat._token_limit.setValue(24)
    send(chat, "Primero")
    send(chat, "Segundo")
    assert chat._turn_metrics.isHidden()
    cid = chat._conversation_id
    first_session = chat._session_id
    original = store.load_conversation(cid, include_generation_settings=True)
    assert [message["content"] for message in original] == ["Primero", "Respuesta 1", "Segundo", "Respuesta 2"]
    assert original[0]["max_tokens"] == original[2]["max_tokens"] == 24
    row = store.list_conversations()[0]
    assert row["backend"] == "openvino" and row["artifact_id"] == artifact.artifact_id
    assert row["content_id"] == artifact.content_id and row["device"] == "CPU"
    chat._close_button.click()
    pool.release()
    assert not service.has_session
    chat.close()

    chat, service, panel = view()
    calls_before = len(calls)
    chat._history_button.click()
    _wait_for_history(qapp, panel)
    panel.entries.setCurrentRow(0)
    _wait_for_history(qapp, panel)
    assert "Respuesta 2" in panel.transcript.toPlainText()
    assert panel._selection[0]["id"] == cid
    assert not panel.resume_button.isEnabled() and len(calls) == calls_before

    chat.set_chat_supported(True)
    other = replace(artifact, artifact_id="other", content_id="other-content")
    panel.set_available_artifacts([other])
    assert not panel.resume_button.isEnabled()
    panel.set_available_artifacts([replace(artifact, openvino_chat_devices=("GPU",)), other])
    assert not panel.resume_button.isEnabled()
    panel.set_available_artifacts([artifact, other])
    assert panel.resume_button.isEnabled() and panel.context_combo.isHidden()
    deny_restore = True
    panel.resume_button.click()
    pool.release()
    assert not service.has_session and "autorizar" in panel.resume_status.text()
    assert store.load_conversation(cid, include_generation_settings=True) == original

    deny_restore = False
    panel.resume_button.click()
    pool.release()
    assert chat._session_id != first_session and chat._conversation_id == cid
    assert chat._token_limit.value() == 24
    assert calls[-1][2]["initial_history"] == [
        {key: message[key] for key in ("role", "content")} for message in original
    ]
    assert store.load_conversation(cid, include_generation_settings=True) == original
    send(chat, "Tercero")
    saved = store.load_conversation(cid, include_generation_settings=True)
    assert len(saved) == 6 and saved[:4] == original and saved[5]["content"] == "Respuesta 3"
    assert len(store.list_conversations()) == 1

    malformed_turn = True
    send(chat, "Respuesta repetida")
    assert not service.session_usable
    assert store.load_conversation(cid, include_generation_settings=True) == saved
    chat._close_button.click()
    pool.release()
    chat.close()


@pytest.mark.parametrize("outcome", ["cancelled", "completed", "control_error", "gpu"])
def test_openvino_stop_preserves_confirmed_turns_and_uses_terminal_response(qapp, tmp_path, outcome):
    from dataclasses import replace
    from castlearq_desktop.storage.conversation_store import ConversationStore

    device = "GPU" if outcome == "gpu" else "CPU"
    artifact = replace(OPENVINO_ARTIFACT, openvino_chat_devices=(device,))
    store = ConversationStore(str(tmp_path / "cancel.sqlite3"))
    pool = _ControlledPool()
    calls = []

    def transport(method, path, raw, timeout):
        body = json.loads(raw) if raw else {}
        calls.append((method, path, body))
        if path == CHAT_SESSIONS_PATH:
            response = {
                "session_id": "sid", "mode": "openvino", "backend": "openvino", "status": "ready",
                "model_id": artifact.model_id, "device": device, "cancel_supported": device == "CPU",
                "artifact_id": artifact.artifact_id, "content_id": artifact.content_id,
                "generation_limits": {"min_tokens": 1, "default_max_tokens": 32,
                                      "max_tokens": 128, "scope": "legacy_contract"},
            }
            return 201, json.dumps(response).encode()
        if path.endswith("/cancel"):
            if outcome == "control_error":
                return 503, b'{"error_code":"CHAT_CANCEL_UNCONFIRMED"}'
            return 202, json.dumps({
                **body, "status": "pending", "session_status": "canceling",
            }).encode()
        if method == "DELETE":
            return 204, None
        assert path.endswith("/turns")
        assert ("operation_id" in body) == (device == "CPU")
        response = {"session_id": "sid", "operation_id": body.get("operation_id")}
        if body["prompt"] == "Primero":
            return 200, json.dumps({**response, "response": "Confirmado", "turn_count": 1}).encode()
        if outcome in ("cancelled", "control_error"):
            return 409, json.dumps({
                **response, "turn_count": 1, "error_code": "CHAT_TURN_INTERRUPTED", "session_status": "ready",
            }).encode()
        return 200, json.dumps({**response, "response": "Terminó primero", "turn_count": 2}).encode()

    service = ChatService(client=CoreChatClient(transport=transport), thread_pool_factory=lambda: pool)
    view = ChatView(service, store)
    view.show()
    view.set_chat_supported(True)
    view.set_artifact(artifact)
    view._start_button.click()
    pool.release()
    assert service.supports_cancel is (device == "CPU")
    assert not view._stop_button.isEnabled()
    view._prompt.setPlainText("Primero")
    view._send_button.click()
    pool.release()
    _wait_for_history(qapp, view.history_panel)
    uuid = view._conversation_id
    confirmed = store.load_conversation(uuid)
    assert len(confirmed) == 2
    view._prompt.setPlainText("Segundo")
    view._send_button.click()
    if device == "CPU":
        assert view._stop_button.isEnabled()
        view._stop_button.click()
        assert "Deteniendo" in view._status.text()
        assert not view._stop_button.isEnabled()
        pool._runnables.pop(1).run()
        assert service.is_busy
    else:
        assert view._stop_button.isHidden() and not service.cancel_turn()
    pool.release()
    _wait_for_history(qapp, view.history_panel)
    assert service.session_usable and view._send_button.isEnabled()
    saved = store.load_conversation(uuid)
    if outcome in ("cancelled", "control_error"):
        assert saved == confirmed and "Generación cancelada" in view._status.text()
    else:
        assert len(saved) == 4 and saved[:2] == confirmed and saved[3]["content"] == "Terminó primero"
    assert len(store.list_conversations()) == 1
    view._close_button.click()
    pool.release()
    view.close()


def test_openvino_metrics_round_trip_across_cancel_and_restore(qapp, tmp_path):
    from dataclasses import replace
    from castlearq_desktop.storage.conversation_store import ConversationStore

    artifact = replace(OPENVINO_ARTIFACT, openvino_chat_devices=("CPU",))
    store = ConversationStore(str(tmp_path / "metrics.sqlite3"))
    pool = _ControlledPool()
    opened = 0
    turn_count = 0
    session = None
    restores = []

    def transport(method, path, raw, timeout):
        nonlocal opened, turn_count, session
        body = json.loads(raw) if raw else {}
        if path == CHAT_SESSIONS_PATH:
            opened += 1
            session = f"metrics-{opened}"
            history = body.get("initial_history", [])
            restores.append(history)
            turn_count = len(history) // 2
            data = {
                "session_id": session, "mode": "openvino", "backend": "openvino", "status": "ready",
                "model_id": artifact.model_id, "device": "CPU", "cancel_supported": True,
                "runtime_metrics_supported": True, "restored_turn_count": turn_count,
                "artifact_id": artifact.artifact_id, "content_id": artifact.content_id,
                "generation_limits": {"min_tokens": 1, "default_max_tokens": 32,
                                      "max_tokens": 128, "scope": "legacy_contract"},
            }
            return 201, json.dumps(data).encode()
        if method == "DELETE":
            return 204, None
        if path.endswith("/cancel"):
            return 202, json.dumps({**body, "status": "pending", "session_status": "canceling"}).encode()
        reply = {"session_id": session, "operation_id": body["operation_id"]}
        if body["prompt"] == "Cancelar":
            return 409, json.dumps({
                **reply, "turn_count": turn_count, "error_code": "CHAT_TURN_INTERRUPTED", "session_status": "ready",
            }).encode()
        turn_count += 1
        metrics = {
            "source": "openvino_genai", "requested_device": "CPU", "scope": "turn",
            "input_tokens": 17 * turn_count, "generated_tokens": 1 if turn_count == 2 else 4,
            "ttft_seconds": .05, "generation_time_seconds": .3, "request_time_seconds": .4,
            "generation_tokens_per_second": None if turn_count == 2 else 12,
        }
        return 200, json.dumps({
            **reply, "response": "Respuesta", "turn_count": turn_count, "runtime_metrics": metrics,
        }).encode()

    def view(online):
        service = ChatService(client=CoreChatClient(transport=transport), thread_pool_factory=lambda: pool)
        widget = ChatView(service, store)
        widget.show()
        widget.set_chat_supported(online)
        return widget, service

    def send(widget, prompt):
        widget._prompt.setPlainText(prompt)
        widget._send_button.click()
        pool.release()
        _wait_for_history(qapp, widget.history_panel)

    widget, service = view(True)
    widget.set_artifact(artifact)
    widget._start_button.click()
    pool.release()
    assert service.openvino_metrics_supported
    send(widget, "Primero")
    assert "50 ms" in widget._turn_metrics.text() and "12 tokens/s" in widget._turn_metrics.text()
    uuid = widget._conversation_id
    saved = store.load_conversation(uuid, include_generation_settings=True)
    assert saved[1]["runtime_metrics"]["input_tokens"] == 17

    widget._prompt.setPlainText("Cancelar")
    widget._send_button.click()
    widget._stop_button.click()
    pool._runnables.pop(1).run()
    pool.release()
    assert "Generación cancelada" in widget._status.text()
    assert not widget._turn_metrics.isVisible()
    assert store.load_conversation(uuid, include_generation_settings=True) == saved

    send(widget, "Segundo")
    assert "Tokens de entrada (SDK): 34" in widget._turn_metrics.text()
    assert "Decodificación: No disponible" in widget._turn_metrics.text()
    saved = store.load_conversation(uuid, include_generation_settings=True)
    assert saved[3]["runtime_metrics"]["generation_tokens_per_second"] is None
    widget._close_button.click()
    pool.release()
    widget.close()

    widget, service = view(False)
    panel = widget.history_panel
    widget._history_button.click()
    _wait_for_history(qapp, panel)
    panel.entries.setCurrentRow(0)
    _wait_for_history(qapp, panel)
    assert "OpenVINO GenAI" in panel.saved_metrics.text()
    assert "12 tokens/s" in panel.transcript.toPlainText()
    assert not panel.resume_button.isEnabled()
    widget.set_chat_supported(True)
    panel.set_available_artifacts([artifact])
    panel.resume_button.click()
    pool.release()
    assert widget._conversation_id == uuid and service.session_id == "metrics-2"
    assert restores[-1] == [{k: m[k] for k in ("role", "content")} for m in saved]
    send(widget, "Tercero")
    continued = store.load_conversation(uuid, include_generation_settings=True)
    assert len(continued) == 6 and continued[:4] == saved
    assert continued[5]["runtime_metrics"]["input_tokens"] == 51
    assert len(store.list_conversations()) == 1
    widget._close_button.click()
    pool.release()
    widget.close()


def test_history_runnable_wrapper_expires_when_qt_deletes_worker(qapp, tmp_path, monkeypatch):
    from shiboken6 import isValid
    from PySide6.QtWidgets import QWidget
    from castlearq_desktop.storage.conversation_store import ConversationStore
    from castlearq_desktop.ui.chat_history import ChatHistory

    parent = QWidget()
    panel = ChatHistory(ConversationStore(str(tmp_path / "conversation.sqlite3")), parent)
    pool = panel._pool
    captured = []

    class RecordingPool:
        def start(self, runnable):
            captured.append(runnable)
            pool.start(runnable)

    monkeypatch.setattr(panel, "_pool", RecordingPool())
    panel.refresh()
    assert pool.waitForDone(2000)
    _wait_for_history(qapp, panel)
    assert len(captured) == 1
    assert not isValid(captured[0])


@pytest.mark.parametrize("render_stage", ["prompt", "response"])
def test_confirmed_turn_is_saved_once_even_if_transcript_update_fails(
    qapp, tmp_path, monkeypatch, render_stage,
):
    from castlearq_desktop.storage.conversation_store import ConversationStore

    store = ConversationStore(str(tmp_path / "conversation.sqlite3"))
    service = FakeService()
    view = ChatView(service, store=store)
    view._session_id = "core-session"
    view._conversation_id = "local-conversation"
    view._conversation_metadata_fields = {"model_id": ARTIFACT.model_id}
    view._prompt.setPlainText("Turno confirmado")

    def fail_render(*_args, **_kwargs):
        raise AttributeError("simulated Qt wrapper mismatch")

    if render_stage == "response":
        view._on_send()
    with monkeypatch.context() as patches:
        patches.setattr(view._history, "add_message", fail_render)
        with pytest.raises(AttributeError, match="Qt wrapper mismatch"):
            if render_stage == "prompt":
                view._on_send()
            else:
                view._on_turn_completed("Respuesta", 1)

    assert service.turns == ["Turno confirmado"]
    if render_stage == "prompt":
        view._on_turn_completed("Respuesta", 1)
    displayed = view._history.toPlainText()
    view._on_turn_completed("Respuesta", 1)
    _wait_for_history(qapp, view.history_panel)
    saved = store.load_conversation("local-conversation")
    assert [(message["role"], message["content"]) for message in saved] == [
        ("user", "Turno confirmado"), ("assistant", "Respuesta"),
    ]
    assert view._history.toPlainText() == displayed


def test_general_gguf_offer_uses_the_exact_artifact_and_allows_retry(qapp):
    from dataclasses import replace
    from castlearq_desktop.core.artifacts_client import ChatContextProfiles, FlexibleChatContext, parse_artifacts_response

    offer = dict(mode="observed_gguf", status="evaluation_pending", backend="Vulkan",
                 device=dict(identifier="Vulkan2", name="GPU", device_fingerprint="b" * 64),
                 default_context_tokens=1024)
    invalid_offer = offer | {"device": {"identifier": "Vulkan2", "name": "GPU"}}
    good, invalid = parse_artifacts_response([
        {"model_id": "one", "filename": "one.gguf", "gguf_chat": offer},
        {"model_id": "two", "filename": "two.gguf", "gguf_chat": invalid_offer},
    ])
    assert good.gguf_chat.device.device_fingerprint == "b" * 64
    assert invalid.gguf_chat is None

    requests = []

    def transport(method, path, raw, timeout):
        data = json.loads(raw) if raw else None
        requests.append((method, path, data))
        if method == "DELETE":
            return 204, None
        if len(requests) == 1:
            return 422, b'{"error_code":"CHAT_CONTEXT_NOT_SUPPORTED"}'
        return 201, json.dumps({
            "model_id": data["model_id"], "session_id": "active",
            "mode": "observed_gguf", "context_size": data["context_size"],
            "device": data["device"], "device_fingerprint": data["device_fingerprint"],
            "cancel_supported": True,
            "generation_limits": {"min_tokens": 1, "max_tokens": 1022, "default_max_tokens": 32,
                                  "context_tokens": data["context_size"], "scope": "session_context_ceiling"},
        }).encode()

    pool = _ControlledPool()
    service = ChatService(client=CoreChatClient(transport=transport), thread_pool_factory=lambda: pool)
    widget = ChatView(service, general_gguf_profile=True)
    widget.set_chat_supported(True)
    capability = ChatContextProfiles(1024, {"Vulkan2": (1024,)}, {},
                                     {"Vulkan2": FlexibleChatContext(1024, 8192, 256, (4096, 8192))})
    first = replace(ARTIFACT, artifact_id="e" * 64, content_id="a" * 64, format="GGUF",
                    gguf_chat=good.gguf_chat, chat_context=capability)
    second = replace(first, model_id="other", filename="other.gguf", artifact_id="f" * 64, content_id="c" * 64)
    widget.set_inventory([first, second])
    widget._model_selector.setCurrentIndex(0)
    assert widget._device_combo.count() == 1 and widget._device_combo.currentData() == "Vulkan2"
    assert widget._run_button.isHidden() and widget._start_button.isHidden()
    widget._context_combo.setEditText("1024")
    widget._persistent_gguf_button.click()
    assert not requests
    pool.release()
    assert "ventana" in widget._status.text()
    assert not service.has_session

    widget._model_selector.setCurrentIndex(1)
    widget._context_combo.setEditText("4096")
    widget._persistent_gguf_button.click()
    pool.release()
    selected = requests[-1][2]
    assert selected == {
        "model_id": second.model_id, "artifact_id": second.artifact_id, "content_id": second.content_id,
        "filename": second.filename, "quantization": second.quantization,
        "mode": "observed_gguf", "device": "Vulkan2", "device_fingerprint": "b" * 64, "context_size": 4096,
    }
    assert service.has_session and not widget._model_selector.isEnabled()
    widget._token_limit.setValue(768)
    widget._close_button.click()
    pool.release()
    assert not service.has_session
    assert widget._token_limit.value() == 32
    widget._context_combo.setEditText("8192")
    assert widget._persistent_gguf_button.isEnabled()
    widget._persistent_gguf_button.click()
    pool.release()
    assert requests[-1][2]["context_size"] == 8192
    assert service.has_session
    widget._close_button.click()
    pool.release()


def test_general_profile_uses_core_defaults_and_preserves_preferences(qapp, tmp_path):
    from dataclasses import replace
    from PySide6.QtCore import QSettings
    from castlearq_desktop.core.artifacts_client import (
        ChatContextProfiles, FlexibleChatContext, GGUFChatOffer, VulkanChatDevice,
    )

    device = VulkanChatDevice("Vulkan0", "Intel Arc Pro B70", "f" * 64)
    profile = ChatContextProfiles(
        1024, {"Vulkan0": (1024, 2048)}, {},
        {"Vulkan0": FlexibleChatContext(1024, 16384, 256, (1024, 8192, 16384))},
    )
    artifact = replace(ARTIFACT, format="GGUF", content_id="a" * 64, artifact_id="a" * 64,
                       gguf_chat=GGUFChatOffer(device, 16384, 768, 1022), chat_context=profile)
    settings = QSettings(str(tmp_path / "preferences.ini"), QSettings.Format.IniFormat)
    calls = []

    def transport(method, path, raw, timeout):
        body = json.loads(raw) if raw else {}
        calls.append((method, path, body))
        if method == "DELETE":
            return 204, None
        if path == CHAT_SESSIONS_PATH:
            context = body["context_size"]
            return 201, json.dumps({
                "session_id": "sid", "mode": "observed_gguf", "model_id": artifact.model_id,
                "device": "Vulkan0", "device_fingerprint": body["device_fingerprint"],
                "cancel_supported": True, "context_size": context,
                "generation_limits": {"min_tokens": 1, "max_tokens": 1022,
                    "default_max_tokens": 768 if context == 16384 else 32, "context_tokens": context,
                    "scope": "session_context_ceiling"},
            }).encode()
        count = sum(path.endswith("/turns") for _, path, _ in calls)
        if count == 2:
            return 422, b'{"error_code":"CHAT_OUTPUT_LIMIT"}'
        if count == 3:
            return 422, b'{"error_code":"CHAT_NO_VISIBLE_RESPONSE"}'
        return 200, json.dumps({"operation_id": body["operation_id"], "text": "ignored",
                               "response": "Respuesta confirmada", "finish_reason": "length",
                               "turn_count": 1}).encode()

    pool = _ControlledPool()
    service = ChatService(client=CoreChatClient(transport=transport), thread_pool_factory=lambda: pool)
    from castlearq_desktop.storage.conversation_store import ConversationStore

    store = ConversationStore(str(tmp_path / "chat.sqlite3"))
    view = ChatView(service, store=store, general_gguf_profile=True, preferences=settings)
    view.set_chat_supported(True)
    view.set_artifact(artifact)
    assert view._context_combo.selected_context() == 16384
    assert "Predeterminado 16384" in view._context_combo.context_hint()
    assert view._backend.text() == "GGUF"
    assert view._token_limit.value() == 768
    view._context_combo.setEditText("16243")
    view._persistent_gguf_button.click()
    assert not calls and not view._persistent_gguf_button.isEnabled()
    view._context_combo.setEditText("16384")
    view._persistent_gguf_button.click()
    pool.release()
    assert view._effective_context() == 16384 and view._token_limit.value() == 768
    view._prompt.setPlainText("Primero")
    view._send_button.click()
    pool.release()
    assert "máximo de tokens" in view._status.text()
    assert "Respuesta confirmada" in view._history.toPlainText()
    for problem in ("agotó", "sin devolver texto visible"):
        view._token_limit.setValue(384)
        view._prompt.setPlainText("Pendiente")
        view._send_button.click()
        pool.release()
        assert problem in view._status.text()
        assert service.session_usable and view._prompt.toPlainText() == "Pendiente"
        assert len(view._messages) == 2
    view.close_session()
    pool.release()
    assert calls[-1][0] == "DELETE"
    assert view._prompt.toPlainText() == "Pendiente"
    view._context_combo.setEditText("8192")
    view._persistent_gguf_button.click()
    pool.release()
    assert view._effective_context() == 8192 and view._token_limit.value() == 384
    assert calls[-1][2]["context_size"] == 8192
    assert [body["max_tokens"] for _, path, body in calls if path.endswith("/turns")] == [768, 384, 384]
    view.close_session()
    pool.release()
    reopened = ChatView(service, general_gguf_profile=True, preferences=settings)
    reopened.set_chat_supported(True)
    reopened.set_artifact(artifact)
    assert reopened._context_combo.selected_context() == 8192 and reopened._token_limit.value() == 384
