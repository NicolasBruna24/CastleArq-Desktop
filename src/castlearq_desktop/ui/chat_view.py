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

"""Chat view for Core sessions and independent GGUF requests."""

from __future__ import annotations

from collections.abc import Callable
from typing import Optional
import uuid

from PySide6.QtCore import QSignalBlocker, QTimer, Qt, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QComboBox, QGridLayout, QHBoxLayout, QScrollArea, QSpinBox,
    QStackedWidget, QVBoxLayout, QWidget,
)

from castlearq_desktop.ui.chat_transcript import ChatTranscript, Composer
from castlearq_desktop.ui.inventory_components import WorkspaceMessage
from castlearq_desktop.ui.shell import card, divider, line_icon
from castlearq_desktop.ui.styles import action_button, set_tone, text_label

from castlearq_desktop.core.chat_client import (
    LEGACY_CHAT_GENERATION_LIMITS,
    OBSERVED_CHAT_DEFAULT_TOKENS,
)
from castlearq_desktop.core.chat_service import ChatService
from castlearq_desktop.core.chat_stream import PILOT_CONTENT_ID, PILOT_CONTEXT
from castlearq_desktop.core.execution_info import ChatExecutionEvidence, GenerationMetrics
from castlearq_desktop.ui.chat_context import ContextComboBox
from castlearq_desktop.ui.chat_metrics import format_generation_metrics
from castlearq_desktop.core.run_client import RunClientError, RunResult
from castlearq_desktop.core.think_parser import split_think_output
from castlearq_desktop.storage.conversation_store import ConversationStore
from castlearq_desktop.ui.chat_history import ChatHistory
from castlearq_desktop.core.download_service import (
    LocalArtifact,
    is_chat_compatible_artifact,
)

__all__ = ["ChatView"]


def _artifact_backend(artifact: object) -> Optional[str]:
    value = getattr(artifact, "backend", None)
    return value if isinstance(value, str) else None


def _is_chat_compatible(artifact: object) -> bool:
    return is_chat_compatible_artifact(artifact)

_OPENING_TEXT = "Abriendo la sesión de chat en el Core…"
_GENERATING_TEXT = "Generando respuesta…"
_CLOSING_TEXT = "Cerrando la sesión de chat…"
_NO_ARTIFACT_TEXT = "Selecciona un artefacto local para iniciar el chat."
_START_TEXT = "Iniciar chat"
_SEND_TEXT = "Enviar"
_CLOSE_TEXT = "Cerrar chat"


class ChatView(QWidget):
    """Section that starts a Core chat session and shows its turns."""

    session_closed = Signal()
    change_model_requested = Signal()
    discover_requested = Signal()
    start_core_requested = Signal()

    def __init__(
        self,
        service: ChatService,
        store: Optional[ConversationStore] = None,
        parent: Optional[QWidget] = None,
        *,
        prefer_large_gguf_chat: bool = False,
        general_gguf_profile: bool = False,
        streaming_profile: bool = False,
        preferences=None,
    ) -> None:
        super().__init__(parent)
        self._service = service
        self._prefer_large_gguf_chat = prefer_large_gguf_chat
        self._general_gguf_profile = general_gguf_profile
        self._streaming_profile = streaming_profile
        self._token_changed_before_open = False
        self._preferences = preferences
        self._draft_pending = False
        self._artifact: Optional[LocalArtifact] = None
        self._chat_supported = False
        self._chat_device_supported = False
        self._observed_content_id: Optional[str] = None
        self._external_run = False
        self._run_prompt: Optional[str] = None
        self._session_id: Optional[str] = None
        self._requested_device: str | None = None
        self._conversation_id: Optional[str] = None
        self._messages: list[dict] = []
        self._conversation_metadata_fields: dict | None = None
        self._pending_restore: tuple[dict, list[dict], LocalArtifact] | None = None
        self._turn_tokens: int | None = None
        self._after_close: Callable | None = None
        self._awaiting_turn: bool = False
        self._confirming_close = False
        self._last_prompt: Optional[str] = None

        self._inventory: tuple[LocalArtifact, ...] | None = None
        self._core_connected = False
        self._preview = None
        self._status_kind = ""
        self._compact_columns = None
        self._build_workspace(store)

        self._service.session_opened.connect(self._on_session_opened)
        self._service.turn_completed.connect(self._on_turn_completed)
        if self._streaming_profile:
            self._service.provisional_delta.connect(self._on_provisional_delta)
        if hasattr(self._service, "turn_cancelled"):
            self._service.turn_cancelled.connect(self._on_turn_cancelled)
            self._service.closed.connect(self._on_controlled_close)
            self._service.close_failed.connect(self._on_controlled_close_failed)
        if hasattr(self._service, "run_completed"):
            self._service.run_completed.connect(self._on_run_completed)
            self._service.run_failed.connect(self._on_run_failed)
        if hasattr(self._service, "open_session_refused"):
            self._service.open_session_refused.connect(
                self._on_open_session_refused
            )
        self._service.failed.connect(self._on_failed)
        self._service.busy_changed.connect(self._on_busy_changed)

        self._context_combo.currentTextChanged.connect(self._on_context_selection_changed)
        self._token_limit.lineEdit().textChanged.connect(self._on_token_text_changed)
        self._token_limit.lineEdit().inputRejected.connect(self._on_token_input_rejected)
        self._update_controls()

    def set_general_gguf_profile(self, enabled: bool) -> None:
        """Reflect a runtime change of the public GGUF profile.

Only the UI enablement flag is updated; offers and sessions continue to be
driven exclusively by what Core publishes through ``GET /v1/artifacts``.
        """
        self._general_gguf_profile = bool(enabled)

    def _build_workspace(self, store):
        self._workspace_scroll = QScrollArea()
        scroll = self._workspace_scroll
        scroll.setWidgetResizable(True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._canvas = QWidget()
        scroll.setWidget(self._canvas)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(scroll)
        page = QVBoxLayout(self._canvas)
        page.setContentsMargins(32, 25, 32, 18)
        page.setSpacing(12)
        heading = QHBoxLayout()
        title = QVBoxLayout()
        title.setSpacing(3)
        title.addWidget(text_label("ESTACIÓN LOCAL", "eyebrow"))
        title.addWidget(text_label("Chat local", "title"))
        title.addWidget(text_label("Conversa con modelos locales admitidos por Core.", "muted", wrap=True))
        heading.addLayout(title, 1)
        selection = QVBoxLayout()
        label = text_label("Modelo local", "caption")
        selection.addWidget(label)
        self._model_selector = QComboBox()
        self._model_selector.setPlaceholderText("Seleccionar modelo local")
        self._model_selector.setAccessibleName("Modelo local")
        self._model_selector.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self._model_selector.setMinimumContentsLength(17)
        self._model_selector.setMaximumWidth(310)
        self._model_selector.currentIndexChanged.connect(self._choose_model)
        label.setBuddy(self._model_selector)
        selection.addWidget(self._model_selector)
        heading.addLayout(selection)
        runtime = QVBoxLayout()
        runtime.addWidget(text_label("Runtime", "caption"))
        self._runtime_badge = text_label("Sin conexión", "badge")
        runtime.addWidget(self._runtime_badge)
        heading.addLayout(runtime)
        page.addLayout(heading)

        self._body = QGridLayout()
        self._body.setSpacing(14)
        page.addLayout(self._body, 1)
        self.history_panel = ChatHistory(store, self) if store is not None else None
        self._history_host = None
        if self.history_panel is not None:
            panel = self.history_panel
            self._history_host = QScrollArea()
            self._history_host.setWidgetResizable(True)
            self._history_host.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
            self._history_host.setFixedWidth(208)
            self._history_host.setWidget(panel)
            panel.open_requested.connect(self._open_saved_conversation)
            panel.resume_requested.connect(self._resume_saved_conversation)
            panel.delete_requested.connect(self._delete_saved_conversation)
            panel.new_requested.connect(self._new_conversation)
            panel.write_failed.connect(lambda message: self._set_status(message, "error"))
            panel.preview_changed.connect(self._show_preview)
        self._conversation_card = card()
        self._conversation_card.setMinimumHeight(365)
        conversation = QVBoxLayout(self._conversation_card)
        conversation.setContentsMargins(14, 11, 14, 10)
        conversation.setSpacing(8)
        actions = QHBoxLayout()
        self._conversation_title = text_label("Nueva conversación", "section", wrap=True)
        actions.addWidget(self._conversation_title, 1)
        self._history_button = action_button("Historial", "link")
        self._history_button.setVisible(self.history_panel is not None)
        self._history_button.clicked.connect(self._focus_history)
        actions.addWidget(self._history_button)
        self._settings_button = action_button("Configuración")
        self._settings_button.setCheckable(True)
        self._settings_button.setAccessibleName("Configuración de generación")
        self._settings_button.toggled.connect(self._toggle_settings)
        actions.addWidget(self._settings_button)
        conversation.addLayout(actions)
        conversation.addWidget(divider())

        self._conversation_stack = QStackedWidget()
        self._empty = WorkspaceMessage("chat")
        self._empty.panel.layout().setContentsMargins(13, 12, 13, 12)
        self._empty.button.clicked.connect(self.discover_requested)
        self._empty_secondary = action_button("Ir a Inicio", "link")
        self._empty_secondary.clicked.connect(self.start_core_requested)
        self._empty.panel.layout().insertWidget(5, self._empty_secondary, 0, Qt.AlignmentFlag.AlignHCenter)
        self._conversation_stack.addWidget(self._empty.panel)
        self._history = ChatTranscript()
        self._history.document().contentsChanged.connect(self._sync_conversation)
        self._conversation_stack.addWidget(self._history)
        if self.history_panel is not None:
            self._conversation_stack.addWidget(self.history_panel.transcript)
        conversation.addWidget(self._conversation_stack, 1)

        self._provisional_label = text_label("Respuesta provisional", "eyebrow")
        self._provisional = ChatTranscript()
        self._provisional.setAccessibleName("Respuesta provisional")
        self._provisional.setMaximumHeight(126)
        self._provisional_label.hide()
        self._provisional.hide()
        conversation.addWidget(self._provisional_label)
        conversation.addWidget(self._provisional)
        self._status = text_label(_NO_ARTIFACT_TEXT, "caption", wrap=True)
        self._status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        conversation.addWidget(self._status)

        self._compose_controls = QWidget()
        controls = QHBoxLayout(self._compose_controls)
        controls.setContentsMargins(0, 0, 0, 0)
        self._start_button = action_button(_START_TEXT)
        self._start_button.clicked.connect(self._on_start)
        self._persistent_gguf_button = action_button("Iniciar GGUF persistente")
        self._persistent_gguf_button.clicked.connect(self._on_start_observed)
        self._close_button = action_button(_CLOSE_TEXT, "link")
        self._close_button.clicked.connect(self._on_close)
        self._change_model_button = action_button("Biblioteca", "link")
        self._change_model_button.clicked.connect(self.change_model_requested)
        for button in (self._start_button, self._persistent_gguf_button, self._close_button, self._change_model_button):
            controls.addWidget(button)
        controls.addStretch()
        self._copy_button = action_button("Copiar última respuesta", "link")
        self._copy_button.clicked.connect(self._copy_response)
        self._history.response_available.connect(lambda _: self._sync_conversation())
        controls.addWidget(self._copy_button)
        conversation.addWidget(self._compose_controls)

        self._composer = QWidget()
        composer = QHBoxLayout(self._composer)
        composer.setContentsMargins(0, 0, 0, 0)
        self._prompt = Composer()
        self._prompt.submit_requested.connect(self._submit_if_available)
        composer.addWidget(self._prompt, 1)
        self._send_button = action_button(_SEND_TEXT, "primary")
        self._send_button.clicked.connect(self._on_send)
        self._stop_button = action_button("Detener")
        self._stop_button.clicked.connect(self._on_stop)
        self._run_button = action_button("Ejecutar GGUF en CPU")
        self._run_button.clicked.connect(self._on_run)
        for button in (self._send_button, self._stop_button, self._run_button):
            composer.addWidget(button)
        conversation.addWidget(self._composer)
        self._composer_help = text_label("Intro para enviar · Mayús + Intro para una nueva línea", "caption", wrap=True)
        conversation.addWidget(self._composer_help)
        self._run_hint = text_label("Cada ejecución GGUF procesa solo el mensaje actual.", "caption", wrap=True)
        conversation.addWidget(self._run_hint)

        self._settings_panel = card()
        config = QVBoxLayout(self._settings_panel)
        config.setContentsMargins(13, 12, 13, 12)
        config.addWidget(text_label("Configuración de generación", "value", wrap=True))
        self._settings_close = action_button("Cerrar configuración", "link")
        self._settings_close.clicked.connect(lambda: self._settings_button.setChecked(False))
        config.addWidget(self._settings_close, 0, Qt.AlignmentFlag.AlignLeft)
        config.addWidget(text_label("Formato del artefacto", "caption"))
        self._backend = text_label("Sin modelo", wrap=True)
        config.addWidget(self._backend)
        self._device_label = text_label("Dispositivo seleccionado", "caption")
        self._device_combo = QComboBox()
        self._device_combo.setPlaceholderText("Selecciona un dispositivo")
        self._device_combo.setAccessibleName("Dispositivo de Chat")
        self._device_combo.currentIndexChanged.connect(self._on_context_selection_changed)
        self._device_label.setBuddy(self._device_combo)
        config.addWidget(self._device_label)
        config.addWidget(self._device_combo)

        self._context_label = text_label("Ventana de contexto", "caption")
        self._context_combo = ContextComboBox()
        self._context_combo.setAccessibleName("Ventana de contexto")
        self._context_label.setBuddy(self._context_combo)
        self._context_status = text_label(role="caption", wrap=True)
        self._context_choice = None
        self._has_context_choices = False
        for widget in (self._context_label, self._context_combo, self._context_status):
            config.addWidget(widget)

        self._token_label = text_label("Máximo de tokens de salida", "caption", wrap=True)
        self._token_limit = QSpinBox()
        self._token_label.setBuddy(self._token_limit)
        self._token_limit.setAccessibleName("Máximo de tokens")
        self._token_limit.setToolTip("Límite de longitud de la respuesta. También depende del contexto disponible.")
        self._token_limit.setRange(LEGACY_CHAT_GENERATION_LIMITS.min_tokens, LEGACY_CHAT_GENERATION_LIMITS.max_tokens)
        self._token_limit.setValue(OBSERVED_CHAT_DEFAULT_TOKENS)
        self._token_error = text_label(role="caption", wrap=True)
        set_tone(self._token_error, "error")
        self._token_input_rejected = False
        for widget in (self._token_label, self._token_limit, self._token_error):
            config.addWidget(widget)
        config.addWidget(divider())
        self._execution_info = text_label(role="caption", wrap=True)
        self._turn_metrics = text_label(role="caption", wrap=True)
        self._turn_metrics.setToolTip("Métricas observadas por Core durante la generación.")
        for label in (self._execution_info, self._turn_metrics):
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            label.hide()
            config.addWidget(label)
        config.addStretch()
        self._settings_panel.hide()
        self._arrange_columns(1100)
        page.addWidget(divider())
        page.addWidget(text_label("Las conversaciones se procesan en este equipo.", "caption"))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange_columns(event.size().width())

    def showEvent(self, event):
        super().showEvent(event)
        if self.history_panel is not None and self._history_host.isVisible() and not self.history_panel.pending:
            self.history_panel.refresh()

    def _arrange_columns(self, width):
        compact = width < 1000
        if compact != self._compact_columns:
            self._compact_columns = compact
            for widget in (self._conversation_card, self._settings_panel, self._history_host):
                if widget is not None:
                    self._body.removeWidget(widget)
            if self._history_host is not None:
                self._history_host.setFixedWidth(190 if compact else 208)
                self._body.addWidget(self._history_host, 0, 0, 2, 1)
            self._body.addWidget(self._conversation_card, 0, 1)
            self._body.addWidget(self._settings_panel, 1 if compact else 0, 1 if compact else 2)
            self._settings_panel.setMaximumWidth(16777215 if compact else 260)
            self._settings_panel.setMinimumWidth(0 if compact else 238)
            self._settings_close.setVisible(compact)
            self._provisional.setFixedHeight(68 if compact else 92)
            self._body.setColumnStretch(1, 1)
            self._body.setRowStretch(0, 1)
        self._canvas.setMinimumHeight(760 if compact and self._settings_button.isChecked() else 560)

    def _toggle_settings(self, opened):
        self._settings_panel.setVisible(opened)
        self._arrange_columns(self.width())
        if self._compact_columns:
            target = self._settings_close if opened else self._settings_button
            target.setFocus()
            QTimer.singleShot(0, lambda: self._workspace_scroll.ensureWidgetVisible(target))

    def _focus_history(self):
        self._toggle_history(True)
        self.history_panel.entries.setFocus()

    def _submit_if_available(self):
        if self._send_button.isEnabled():
            self._on_send()
        elif self._run_button.isVisible() and self._run_button.isEnabled():
            self._on_run()

    def _copy_response(self):
        transcript = self.history_panel.transcript if self._preview else self._history
        transcript.copy_response()

    def _show_preview(self, row):
        self._preview = row
        self._sync_conversation()

    def _sync_conversation(self):
        if self._preview is not None:
            panel = self.history_panel
            self._conversation_stack.setCurrentWidget(panel.transcript)
            self._conversation_title.setText(self._preview.get("title") or self._preview.get("model_id") or "Historial")
            self._copy_button.setVisible(panel.transcript.can_copy_response)
        else:
            empty = self._history.document().isEmpty() and not self._awaiting_turn
            self._conversation_stack.setCurrentWidget(self._empty.panel if empty else self._history)
            title = "Conversación activa" if self._session_id else "Nueva conversación"
            self._conversation_title.setText(title)
            self._copy_button.setVisible(self._history.can_copy_response)
        editing = self._preview is None or self._session_id is not None
        self._composer.setVisible(editing)
        self._composer_help.setVisible(editing)

    # -- external state -----------------------------------------------------

    def set_inventory(self, artifacts):
        self._inventory = None if artifacts is None else tuple(artifacts)
        self._sync_model_selector()

    def set_core_connection(self, ready):
        self._core_connected = ready
        self._refresh_runtime_presentation()

    @staticmethod
    def _identity(artifact):
        if artifact is None:
            return None
        return (artifact.model_id, artifact.artifact_id, artifact.content_id, artifact.filename, artifact.quantization)

    def _sync_model_selector(self):
        offers = [artifact for artifact in (self._inventory or ()) if _is_chat_compatible(artifact)
                  and (not self._streaming_profile or (
                      artifact.content_id == PILOT_CONTENT_ID and artifact.chat_vulkan is not None
                      and artifact.chat_vulkan.identifier == "Vulkan0"
                  ))]
        existing = [self._model_selector.itemData(i) for i in range(self._model_selector.count())]
        with QSignalBlocker(self._model_selector):
            if existing != offers:
                self._model_selector.clear()
                for artifact in offers:
                    label = artifact.filename
                    if artifact.quantization and artifact.quantization.casefold() != "unknown":
                        label += " · " + artifact.quantization
                    if sum(other.filename == artifact.filename and other.quantization == artifact.quantization
                           for other in offers) > 1:
                        label += " · " + (artifact.artifact_id or artifact.content_id or artifact.model_id)[:9]
                    self._model_selector.addItem(label, artifact)
                    self._model_selector.setItemData(self._model_selector.count() - 1, artifact.model_id,
                                                     Qt.ItemDataRole.ToolTipRole)
            identity = self._identity(self._artifact)
            self._model_selector.setCurrentIndex(next(
                (index for index, item in enumerate(offers) if self._identity(item) == identity), -1,
            ))
        self._model_selector.setEnabled(bool(offers) and self._chat_supported
                                        and not self._service.is_busy and not self.has_session)
        self._refresh_runtime_presentation()

    def _choose_model(self, index):
        artifact = self._model_selector.itemData(index)
        if artifact is not None and self._model_selector.isEnabled() and _is_chat_compatible(artifact):
            self.set_artifact(artifact)

    def _set_status(self, text, kind=""):
        self._status.setText(text)
        self._status_kind = kind
        self._refresh_runtime_presentation()

    def _refresh_runtime_presentation(self):
        artifact = self._artifact
        ready = self._core_connected or self._chat_supported
        running = self._awaiting_turn or self._run_prompt is not None
        compatible = artifact is not None and _is_chat_compatible(artifact)
        self._backend.setText((artifact.format or "No informado") if artifact is not None else "Sin modelo")
        if self._status_kind == "stopping":
            prompt_hint = "Esperando confirmación de Core…"
        elif running:
            prompt_hint = "Esperando la respuesta…"
        elif self._prompt.isEnabled():
            prompt_hint = "Escribe tu mensaje…"
        elif self._session_id:
            prompt_hint = "La sesión todavía no acepta mensajes…"
        else:
            prompt_hint = "Inicia una sesión para escribir…" if compatible else "Selecciona un modelo local…"
        self._prompt.setPlaceholderText(prompt_hint)
        self._empty_secondary.setVisible(not ready)
        self._empty.button.hide()
        if not ready:
            badge, tone = "Core desconectado", "neutral"
            title, note = "Core está desconectado", "Inicia Core para consultar los modelos y abrir una sesión. El historial local sigue disponible."
        elif self._status_kind == "error":
            badge, tone = "Error", "error"
            title, note = "No se pudo completar la operación", "Consulta el mensaje de Core y revisa el modelo o el dispositivo antes de volver a intentar."
        elif self._status_kind == "stopping":
            badge, tone = "Saneando", "warning"
            title, note = "Cancelación solicitada", "Espera la confirmación de Core."
        elif self._status_kind == "closing":
            badge, tone = "Cerrando", "warning"
            title, note = "Cerrando la sesión", "Espera la confirmación de Core."
        elif running:
            badge, tone = "Generando", "info"
            title, note = "Generando respuesta", "Core está procesando el turno."
        elif self._service.is_busy and not self._session_id:
            badge, tone = "Preparando", "warning"
            title, note = "Preparando el runtime", "Core está abriendo la sesión."
        elif self._session_id and not getattr(self._service, "session_usable", True):
            badge, tone = "Requiere cierre", "warning"
            title, note = "Sesión no disponible", "Cierra la sesión para iniciar otra."
        elif self._session_id:
            badge, tone = "Sesión abierta", "success"
            title, note = "¿En qué puedo ayudarte?", "Escribe tu primer mensaje."
        elif not self._chat_supported:
            badge, tone = "Chat no admitido", "warning"
            title, note = "Chat no está disponible", "Core está conectado, pero este perfil no anuncia Chat."
        elif artifact is not None and not compatible:
            badge, tone = "Modelo no admitido", "warning"
            title, note = "Modelo no admitido para Chat", "Elige otro artefacto compatible en el selector o en Biblioteca."
        elif artifact is not None and artifact.gguf_chat is not None:
            badge, tone = "Evaluación pendiente", "neutral"
            title, note = "Modelo seleccionado", "Core evaluará el artefacto al abrir la sesión."
        elif self._general_gguf_profile and artifact is not None and _artifact_backend(artifact) == "gguf":
            badge, tone = "Sin oferta GGUF", "warning"
            title, note = "Core no ofrece chat para este artefacto", "Actualiza el inventario o selecciona otro GGUF."
        elif compatible:
            badge, tone = "Sin sesión", "neutral"
            title, note = "Modelo seleccionado", "Inicia una sesión para conversar. Los ajustes admitidos están en Configuración."
        elif self._inventory is not None and self._model_selector.count() == 0:
            badge, tone = "Sin modelo", "neutral"
            title = "Biblioteca vacía" if not self._inventory else "No hay modelos admitidos para Chat"
            note = "Explora Model Hub para adquirir un GGUF individual."
            self._empty.button.show()
        else:
            badge, tone = "Sin modelo", "neutral"
            title, note = "Selecciona un modelo local", "Elige un artefacto del inventario. Si aún no se ha consultado, abre Biblioteca."
        self._runtime_badge.setText(badge)
        set_tone(self._runtime_badge, tone)
        set_tone(self._status, tone)
        browse = not self._empty.button.isHidden()
        self._empty.update(title, note, browse=browse, tone="neutral")
        self._sync_conversation()

    @property
    def has_session(self) -> bool:
        """Whether a Core chat session is currently open.

        Delegates to the service: the session lives in Core and the service
        is its single source of truth (no session state is duplicated here).
        """
        return bool(getattr(self._service, "has_session", False))

    def set_artifact(
        self, artifact: Optional[LocalArtifact], *, previous_offer: Optional[LocalArtifact] = None,
    ) -> None:
        """Select an artifact, or reconcile an inventory update for the current selection."""
        if previous_offer is not None and self._artifact != previous_offer:
            return
        # Same artifact: do not close/reopen session unnecessarily.
        if artifact is not None and self._artifact is not None:
            if (
                self._artifact.model_id == artifact.model_id
                and self._artifact.filename == artifact.filename
                and self._artifact.quantization == artifact.quantization
                and (self._artifact.artifact_id or None)
                == (artifact.artifact_id or None)
                and (self._artifact.content_id or None)
                == (artifact.content_id or None)
                and _artifact_backend(self._artifact) == _artifact_backend(artifact)
                and self._artifact.backend_declaration == artifact.backend_declaration
                and self._artifact.format == artifact.format
            ):
                if self._artifact != artifact:
                    self._artifact = artifact
                    self._update_controls()
                return
        if previous_offer is not None and self.has_session:
            return
        if self._service.is_busy and (
            getattr(self._service, "has_observed_chat", False)
            or getattr(self._service, "has_openvino_chat", False)
        ):
            return
        if artifact is None and self._artifact is None:
            return
        self._artifact = artifact
        self._draft_pending = False
        self._token_changed_before_open = False
        self._run_prompt = None
        self._execution_info.hide()
        self._turn_metrics.hide()

        self._awaiting_turn = False
        self._confirming_close = False
        self._last_prompt = None
        if self._session_id is not None:
            # An open session belongs to the previous artifact: it is closed
            # on Core so no runtime outlives the change.
            self.close_session()
        if artifact is None:
            self._set_status(_NO_ARTIFACT_TEXT)
        elif artifact.execution_available is False:
            self._set_status("Core bloquea la ejecución de este artefacto.")
        elif not _is_chat_compatible(artifact):
            backend = _artifact_backend(artifact)
            if backend is None:
                self._set_status(
                    "Backend desconocido. No se puede iniciar Chat."
                )
            else:
                message = (
                    "Core no anuncia Chat OpenVINO para este artefacto."
                    if backend == "openvino" else f"Backend no compatible con Chat: {backend}."
                )
                self._set_status(message)
        else:
            self._set_status(
                f"Artefacto para el chat: {artifact.filename} ({artifact.model_id})"
            )
        self._update_controls()

    def set_chat_device_supported(self, supported: bool) -> None:
        """Set whether the confirmed Core version accepts Chat's device field."""
        self._chat_device_supported = supported is True
        self._update_controls()

    def set_chat_supported(self, supported: bool) -> None:
        """Set whether the confirmed Core version exposes the Chat routes."""
        self._chat_supported = supported is True
        if self.history_panel is not None:
            self.history_panel.set_core_ready(self._chat_supported)
        self._update_controls()

    def set_gguf_run_target(self, content_id: Optional[str], *, external: bool = False) -> None:
        self._observed_content_id = content_id
        self._external_run = external
        self._update_controls()

    def _can_run_gguf(self) -> bool:
        artifact = self._artifact
        if self._general_gguf_profile or (artifact is not None and artifact.gguf_chat is not None):
            return bool(
                artifact is not None and artifact.gguf_chat is not None and artifact.artifact_id
                and artifact.content_id and artifact.is_present and artifact.split is None
                and _artifact_backend(artifact) == "gguf" and _is_chat_compatible(artifact)
            )
        return bool(
            artifact is not None and artifact.format == "GGUF"
            and artifact.is_present and artifact.content_id
            and _is_chat_compatible(artifact)
            and (self._external_run or artifact.content_id == self._observed_content_id)
            and (not self._streaming_profile or (
                artifact.content_id == PILOT_CONTENT_ID and artifact.chat_vulkan is not None
                and artifact.chat_vulkan.identifier == "Vulkan0"
            ))
        )

    # -- actions ------------------------------------------------------------

    def _on_start(self) -> None:
        """Open a real chat session on Core for the selected artifact."""
        self._begin_session()

    def _update_token_range(self, has_session: bool) -> None:
        announced = getattr(self._service, "generation_limits", None) if has_session else None
        limits = announced or LEGACY_CHAT_GENERATION_LIMITS
        offer = self._artifact.gguf_chat if self._artifact is not None else None
        lower, upper = limits.min_tokens, limits.max_tokens
        if not has_session and offer is not None and offer.max_tokens is not None:
            upper = offer.max_tokens
        spin = self._token_limit
        if (spin.minimum(), spin.maximum()) != (lower, upper):
            previous = spin.value()
            with QSignalBlocker(spin), QSignalBlocker(spin.lineEdit()):
                spin.setRange(lower, upper)
            if not lower <= previous <= upper:
                self._token_input_rejected = True
        self._token_error.setText(f"Introduce un entero entre {lower} y {upper}.")

    def _token_input_valid(self) -> bool:
        return not self._token_input_rejected and self._token_limit.hasAcceptableInput()

    def _on_token_text_changed(self, _text: str) -> None:
        if self._session_id is None:
            self._token_changed_before_open = True
        self._token_input_rejected = False
        self._update_controls()

    def _on_token_input_rejected(self) -> None:
        self._token_input_rejected = True
        self._update_controls()

    def _gguf_preference_key(self, field: str) -> str | None:
        artifact = self._artifact
        offer = artifact.gguf_chat if artifact is not None else None
        if self._preferences is None or offer is None or not artifact.content_id:
            return None
        return f"chat/gguf/{artifact.content_id}/{offer.device.device_fingerprint}/{field}"

    def _gguf_preference(self, field: str) -> int | None:
        key = self._gguf_preference_key(field)
        try:
            return self._preferences.value(key, type=int) if key and self._preferences.contains(key) else None
        except (ValueError, TypeError):
            return None

    def _remember_gguf(self, field: str, value: int) -> None:
        if key := self._gguf_preference_key(field):
            self._preferences.setValue(key, value)

    def _on_context_selection_changed(self) -> None:
        self._update_presession_budget()
        self._update_controls()

    def _update_presession_budget(self) -> None:
        offer = self._artifact.gguf_chat if self._artifact is not None else None
        if offer is None or self._session_id is not None or self._token_changed_before_open:
            return
        self._update_token_range(False)
        saved = self._gguf_preference("max_tokens")
        default = offer.default_max_tokens if self._context_combo.selected_context() == offer.default_context_tokens else None
        self._restore_token_setting(saved, default=default)

    def _on_start_observed(self) -> None:
        if self._can_run_gguf() and self._token_input_valid():
            self._begin_session(observed_gguf=True)

    def _begin_session(self, *, observed_gguf: bool = False) -> None:
        artifact = self._artifact
        if artifact is None:
            self._set_status(_NO_ARTIFACT_TEXT)
            return
        if not _is_chat_compatible(artifact):
            backend = _artifact_backend(artifact)
            if backend is None:
                self._set_status("Backend desconocido. No se puede iniciar Chat.")
            else:
                self._set_status("Backend no compatible. No se puede iniciar Chat.")
            self._update_controls()
            return
        openvino = _artifact_backend(artifact) == "openvino"
        vulkan = artifact.observed_vulkan_device
        device = self._device_combo.currentData() if openvino else (
            (self._device_combo.currentData() or "CPU") if observed_gguf else None
        )
        if openvino and device not in artifact.openvino_chat_devices:
            self._set_status("El dispositivo OpenVINO seleccionado no está disponible.")
            return
        fingerprint = vulkan.device_fingerprint if observed_gguf and device != "CPU" and vulkan else None
        context_size = self._context_combo.selected_context() if observed_gguf else None
        if self._streaming_profile and (device != "Vulkan0" or context_size != PILOT_CONTEXT):
            self._set_status("El perfil SSE requiere Vulkan0 y 16384 tokens de contexto.")
            return
        if observed_gguf and self._has_context_choices and context_size is None:
            self._update_controls()
            return
        accepted = self._service.open_session(
            artifact.model_id,
            filename=artifact.filename,
            quantization=artifact.quantization,
            device=device,
            artifact_id=getattr(artifact, "artifact_id", None),
            content_id=getattr(artifact, "content_id", None),
            **({"observed_gguf": True} if observed_gguf else {}),
            **({"openvino": True} if openvino else {}),
            **({"context_size": context_size} if context_size is not None else {}),
            **({"device_fingerprint": fingerprint} if fingerprint is not None else {}),
        )
        if not accepted:
            self._update_controls()
            return
        self._conversation_metadata_fields = None
        if self.history_panel is not None:
            self._conversation_metadata_fields = self._conversation_metadata(artifact, device or "CPU", fingerprint)
        if self.history_panel is not None:
            self.history_panel.entries.setCurrentItem(None)
            self.history_panel.clear_preview()
        self._requested_device = device
        self._execution_info.hide()
        self._turn_metrics.hide()
        self._history.clear()
        self._set_status("Core está evaluando y preparando el modelo…"
                         if artifact.gguf_chat is not None else _OPENING_TEXT)
        self._update_controls()

    @staticmethod
    def _conversation_metadata(artifact: LocalArtifact, device: str, fingerprint: str | None) -> dict:
        return {
            "model_id": artifact.model_id,
            "artifact_filename": artifact.filename,
            "artifact_id": artifact.artifact_id,
            "content_id": artifact.content_id,
            "backend": _artifact_backend(artifact) or "gguf",
            "device": device,
            "quantization": artifact.quantization,
            "device_fingerprint": fingerprint,
        }

    def _on_send(self) -> None:
        """Send the prompt of the current session."""
        prompt = self._prompt.toPlainText().strip()
        supports_max_tokens = (
            getattr(self._service, "supports_cancel", False)
            or getattr(self._service, "has_openvino_chat", False)
        )
        if not prompt or (supports_max_tokens and not self._token_input_valid()):
            return
        tokens = self._token_limit.value() if supports_max_tokens else None
        accepted = (self._service.send_turn(prompt, max_tokens=tokens)
                    if supports_max_tokens else self._service.send_turn(prompt))
        if not accepted:
            # Rejected (busy, no session, empty): nothing was sent, so the
            # conversation stays untouched and the input is preserved.
            self._set_status("El turno no fue aceptado.", "error")
            self._prompt.setPlainText(prompt)
            self._update_controls()
            return
        self._preview = None
        self._awaiting_turn = True
        self._last_prompt = prompt
        self._draft_pending = False
        if tokens is not None:
            self._remember_gguf("max_tokens", tokens)
        self._turn_tokens = tokens
        self._prompt.clear()
        self._history.add_message("Tú", prompt, "user")
        self._turn_metrics.hide()
        self._set_status(_GENERATING_TEXT)

    def _on_provisional_delta(self, text: str) -> None:
        if not self._awaiting_turn:
            return
        self._provisional_label.show()
        self._provisional.show()
        cursor = self._provisional.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        cursor.insertText(text)
        self._provisional.setTextCursor(cursor)
        self._provisional.ensureCursorVisible()
        self._set_status("Generando respuesta provisional…")

    def _clear_provisional(self) -> None:
        self._provisional.clear()
        self._provisional.hide()
        self._provisional_label.hide()

    def _on_stop(self) -> None:
        if self._service.cancel_turn():
            self._clear_provisional()
            self._set_status("Deteniendo generación…", "stopping")
            self._update_controls()

    def _on_turn_cancelled(self, message: str) -> None:
        self._clear_provisional()
        self._turn_metrics.hide()
        self._awaiting_turn = False
        self._recover_prompt()
        self._history.add_message("", message, "notice")
        self._set_status(message)
        self._update_controls()

    def _on_run(self) -> None:
        prompt = self._prompt.toPlainText().strip()
        artifact = self._artifact
        if not prompt or artifact is None or not self._can_run_gguf():
            return
        if not self._service.run_gguf(artifact, prompt):
            return
        self._run_prompt = prompt
        self._turn_metrics.hide()
        self._show_execution_info(artifact.model_id, "CPU")
        self._prompt.clear()
        self._history.add_message(f"Tú ({artifact.model_id})", prompt, "user")
        self._set_status("Ejecutando GGUF en Core…")

    def _on_run_completed(self, result: RunResult) -> None:
        self._run_prompt = None
        self._history.add_message(f"Asistente ({result.model_id})", result.output, "assistant")
        self._set_status("Ejecución completada.")
        engine = "llama.cpp" if result.metrics is not None else None
        self._show_execution_info(result.model_id, "CPU", engine=engine)
        self._show_turn_metrics(result.metrics, elapsed_seconds=result.elapsed_seconds)

    def _on_run_failed(self, error: RunClientError) -> None:
        self._turn_metrics.hide()
        message = error.user_message
        if error.error_code:
            message += f" [{error.error_code}]"
        if error.admission and error.admission.get("verdict"):
            message += f" · {error.admission['verdict']}"
        self._history.add_message("Error", message, "notice")
        if self._run_prompt and not self._prompt.toPlainText().strip():
            self._prompt.setPlainText(self._run_prompt)
        self._run_prompt = None
        self._set_status(message, "error")

    def _on_close(self) -> None:
        """Close the session on Core and drop the visible history."""
        self.close_session()

    def close_session(self) -> None:
        """Close the Core session (if any) and reset the view."""
        confirmed = (
            self._conversation_metadata_fields is not None
            or getattr(self._service, "has_observed_chat", False)
            or getattr(self._service, "has_openvino_chat", False)
        )
        if confirmed or getattr(self._service, "supports_cancel", False):
            if not self._service.is_busy:
                self._confirming_close = True
                options = {"confirm": True} if confirmed else {}
                if self._service.close_session(**options):
                    self._set_status(_CLOSING_TEXT, "closing")
                else:
                    self._confirming_close = False
            return
        closing = self._service.close_session()
        self._reset_chat_after_close(closing)

    def _on_controlled_close(self) -> None:
        if self._confirming_close:
            self._confirming_close = False
            self._reset_chat_after_close(False)

    def _on_controlled_close_failed(self, message: str) -> None:
        if self._after_close is not None and self.history_panel is not None:
            self.history_panel.entries.setCurrentItem(None)
        self._after_close = None
        self._confirming_close = False
        self._set_status(message)
        self._update_controls()

    def _reset_chat_after_close(self, closing: bool) -> None:
        action, self._after_close = self._after_close, None
        self._clear_conversation()
        self._session_id = None
        self._awaiting_turn = False
        self._last_prompt = None
        self._history.clear()
        if not self._draft_pending:
            self._prompt.clear()
        self._prompt.setEnabled(False)
        artifact = self._artifact
        if artifact is not None and artifact.gguf_chat is not None:
            self._token_changed_before_open = False
            self._update_presession_budget()
        if closing:
            self._set_status(_CLOSING_TEXT, "closing")
        elif artifact is None:
            self._set_status(_NO_ARTIFACT_TEXT)
        else:
            self._set_status(
                f"Artefacto para el chat: {artifact.filename} ({artifact.model_id})"
            )
        self._update_controls()
        self.session_closed.emit()
        if action is not None:
            action()

    def _clear_conversation(self) -> None:
        self._clear_provisional()
        self._requested_device = None
        self._execution_info.hide()
        self._turn_metrics.hide()
        self._conversation_id = None
        self._conversation_metadata_fields = None
        self._messages = []
        if self.history_panel is not None:
            self.history_panel.set_active(None)

    def _toggle_history(self, visible: bool) -> None:
        self._history_host.setVisible(visible)
        if visible:
            self.history_panel.refresh()

    def _after_session_close(self, action: Callable) -> None:
        if self._service.is_busy or self._awaiting_turn:
            self._set_status("Espera a que termine el turno o detenlo para cambiar de conversación.")
            return
        if self._session_id is None:
            action()
            return
        self._after_close = action
        self.close_session()
        if not self._confirming_close:
            self._after_close = None

    def _open_saved_conversation(self, row: dict) -> None:
        panel = self.history_panel
        if row["id"] == self._conversation_id:
            panel.show_conversation(row)
        else:
            self._after_session_close(lambda: panel.show_conversation(row))

    def _resume_saved_conversation(
        self, row: dict, messages: list[dict], artifact: LocalArtifact, context_size: int | None = None,
    ) -> None:
        if not self._chat_supported or self._service.is_busy or self._session_id is not None:
            return
        if (
            not _is_chat_compatible(artifact) or not (artifact.chat_restore_supported or artifact.gguf_chat)
            or (artifact.model_id, artifact.artifact_id, artifact.content_id)
            != (row["model_id"], row["artifact_id"], row["content_id"])
        ):
            self.history_panel.set_resume_progress(False, "No se pudo confirmar el artefacto original.")
            return
        openvino = row["backend"] == "openvino"
        if openvino != (_artifact_backend(artifact) == "openvino"):
            self.history_panel.set_resume_progress(False, "El artefacto original no coincide con el motor guardado.")
            return
        if openvino:
            if not _is_chat_compatible(artifact) or _artifact_backend(artifact) != "openvino":
                self.history_panel.set_resume_progress(False, "Core no confirma el artefacto OpenVINO original.")
                return
            if row["device"] not in artifact.openvino_chat_devices:
                self.history_panel.set_resume_progress(False, "El dispositivo OpenVINO original no está disponible.")
                return
            device = row["device"]
            fingerprint = None
        else:
            if artifact.gguf_chat is not None and row["device"] != artifact.gguf_chat.device.identifier:
                self.history_panel.set_resume_progress(False, "El dispositivo original no está disponible en esta oferta.")
                return
            vulkan = artifact.observed_vulkan_device if row["device"] != "CPU" else None
            if row["device"] != "CPU" and (
                vulkan is None or not vulkan.device_fingerprint or vulkan.device_fingerprint != row["device_fingerprint"]
            ):
                self.history_panel.set_resume_progress(False, "El dispositivo Vulkan original no está disponible.")
                return
            device = vulkan.identifier if vulkan is not None else "CPU"
            fingerprint = vulkan.device_fingerprint if vulkan is not None else None
        history = tuple({"role": message["role"], "content": message["content"]} for message in messages)
        if not self._service.open_session(
            artifact.model_id, filename=artifact.filename, quantization=artifact.quantization,
            device=device, artifact_id=artifact.artifact_id, content_id=artifact.content_id,
            initial_history=history,
            **({"openvino": True} if openvino else {"observed_gguf": True, "device_fingerprint": fingerprint}),
            **({"context_size": context_size} if not openvino and context_size is not None else {}),
        ):
            self.history_panel.set_resume_progress(False, "No se pudo iniciar la continuación.")
            return
        self._pending_restore = (row, messages, artifact)
        self._requested_device = device
        self._execution_info.hide()
        self._turn_metrics.hide()
        self.history_panel.set_resume_progress(True)
        self._set_status("Preparando la continuación…")
        self._update_controls()

    def _delete_saved_conversation(self, cid: str) -> None:
        panel = self.history_panel
        if cid == self._conversation_id:
            self._after_session_close(lambda: panel.delete(cid))
        else:
            panel.delete(cid)

    def _new_conversation(self) -> None:
        def reset() -> None:
            self._execution_info.hide()
            self._turn_metrics.hide()
            self._history.clear()
            self._prompt.clear()
            if self.history_panel is not None:
                self.history_panel.entries.setCurrentItem(None)
                self.history_panel.clear_preview()
            self._set_artifact_status()

        self._after_session_close(reset)

    def invalidate(self) -> None:
        """Drop pending results (window close / Core shutdown)."""
        self._after_close = None
        self._pending_restore = None
        if self._preview is not None and self.history_panel is not None:
            self.history_panel.clear_preview()
        if self.history_panel is not None:
            self.history_panel.set_resume_progress(False)
        self._service.invalidate()
        self._clear_conversation()
        self._run_prompt = None
        self._session_id = None
        self._awaiting_turn = False
        self._last_prompt = None
        self._history.clear()
        self._prompt.setEnabled(False)
        self._update_controls()

    # -- service callbacks --------------------------------------------------

    def _on_session_opened(self, session_id: str, model_id: str) -> None:
        self._session_id = session_id
        self._preview = None
        restore, self._pending_restore = self._pending_restore, None
        openvino = getattr(self._service, "has_openvino_chat", False)
        if restore is None:
            self._conversation_id = str(uuid.uuid4())
            self._messages = []
            self._set_status(f"Sesión de chat abierta en el Core ({model_id}).")
            if openvino:
                self._update_token_range(True)
                self._restore_token_setting(None)
            elif self._artifact is not None and self._artifact.gguf_chat is not None:
                requested_budget = self._token_limit.value() if self._token_changed_before_open else self._gguf_preference("max_tokens")
                self._update_token_range(True)
                self._restore_token_setting(requested_budget)
                if effective := self._effective_context():
                    self._remember_gguf("context", effective)
            elif (self._prefer_large_gguf_chat and self._artifact is not None
                  and self._artifact.gguf_chat is None and getattr(self._service, "has_observed_chat", False)):
                self._update_token_range(True)
                limits = self._service.generation_limits
                if limits is not None and limits.context_tokens is not None and not self._token_changed_before_open:
                    self._restore_token_setting(max(limits.min_tokens, min(1024, limits.max_tokens)))
        else:
            row, messages, artifact = restore
            self._artifact = artifact
            vulkan = artifact.observed_vulkan_device if not openvino and row["device"] != "CPU" else None
            device = self._requested_device
            fingerprint = vulkan.device_fingerprint if vulkan is not None else None
            self._conversation_metadata_fields = self._conversation_metadata(artifact, device, fingerprint)
            self._conversation_metadata_fields["restored_message_count"] = len(messages)
            self._conversation_id = row["id"]
            self._messages = list(messages)
            if not self._draft_pending:
                self._prompt.clear()
            self._history.clear()
            labels = {"user": "Tú", "assistant": "Asistente"}
            for message in messages:
                role = message["role"]
                self._history.add_message(labels[role], message["content"], role)
            self._set_status(f"Conversación restaurada en una nueva sesión ({model_id}).")
            self.history_panel.set_resume_progress(False)
            self._update_controls()
            self._device_combo.setCurrentIndex(self._device_combo.findData(device))
            self._restore_token_setting(row["max_tokens"])
        self._token_changed_before_open = False
        if self.history_panel is not None and self._conversation_metadata_fields is not None:
            self.history_panel.set_active(self._conversation_id)
        evidence = getattr(self._service, "execution_evidence", None)
        self._show_execution_info(
            model_id, self._requested_device, evidence, engine="OpenVINO GenAI" if openvino else None,
        )
        self._update_controls()

    def _show_execution_info(
        self, model: str, requested: str | None, evidence: ChatExecutionEvidence | None = None,
        *, engine: str | None = None,
    ) -> None:
        unknown = "No disponible"
        if evidence is not None:
            engine = evidence.engine
            requested = requested or evidence.requested_device
        observed = evidence.observed_device if evidence is not None else None
        if observed and evidence.pci_bdf:
            observed = f"{observed} (PCI {evidence.pci_bdf})"
        items = [f"Modelo: {model}"]
        if self._artifact is not None and self._artifact.format:
            items.append(f"Formato: {self._artifact.format}")
        items.append(f"Runtime: {engine or unknown}")
        if evidence is not None and evidence.acceleration:
            items.append(f"Backend: {evidence.acceleration}")
        items.extend((f"Dispositivo seleccionado: {requested or unknown}", f"Dispositivo observado: {observed or unknown}"))
        if evidence is not None and evidence.acceleration == "Vulkan":
            if evidence.offloaded_layers is not None:
                items.append(f"GPU: {evidence.offloaded_layers}/{evidence.total_layers} capas")
            else:
                items.append(f"Offload GPU: {unknown}")
        self._execution_info.setText(" · ".join(items))
        self._execution_info.show()

    def _show_turn_metrics(self, metrics: GenerationMetrics | None, *, elapsed_seconds: float | None = None) -> None:
        summary = format_generation_metrics(metrics)
        if elapsed_seconds is not None:
            summary += f" · Tiempo total de ejecución (Core): {elapsed_seconds:.3g} s"
        self._turn_metrics.setText(summary)
        self._turn_metrics.show()

    def _restore_token_setting(self, saved: int | None, *, default: int | None = None) -> None:
        limits = getattr(self._service, "generation_limits", None) or LEGACY_CHAT_GENERATION_LIMITS
        value = saved if saved is not None else (default if default is not None else limits.default_max_tokens)
        spin = self._token_limit
        if spin.minimum() <= value <= spin.maximum():
            with QSignalBlocker(spin), QSignalBlocker(spin.lineEdit()):
                spin.setValue(value)
            self._token_input_rejected = False
        else:
            self._token_input_rejected = True
            self._set_status(f"El máximo guardado de {value} tokens está fuera del rango de esta sesión. Elige un nuevo valor.")

    def _on_turn_completed(self, response: str, turn_count: int) -> None:
        self._clear_provisional()
        # Older Core versions may report a blank turn as successful.
        assistant_text = split_think_output(response).final_text
        if not assistant_text.strip() or assistant_text.lstrip().startswith("<think>"):
            self._on_failed("El runtime terminó sin devolver texto visible.")
            return
        prompt = self._last_prompt
        if self._conversation_metadata_fields is not None and prompt is None:
            return
        metrics = getattr(self._service, "last_turn_metrics", None)
        self._awaiting_turn = False
        self._last_prompt = None
        if prompt is not None and self.history_panel is not None and self._conversation_metadata_fields is not None:
            # Keep the confirmed content even when the live view hides reasoning.
            assistant = {"role": "assistant", "content": response}
            context_size = self._effective_context()
            if context_size is not None:
                assistant["context_size"] = context_size
            if metrics is not None:
                assistant["runtime_metrics"] = metrics.to_payload()
            self._messages.extend((
                {"role": "user", "content": prompt, "max_tokens": self._turn_tokens},
                assistant,
            ))
            metadata = {**self._conversation_metadata_fields, "max_tokens": self._turn_tokens}
            self.history_panel.save(self._conversation_id, tuple(self._messages), metadata)

        openvino = getattr(self._service, "has_openvino_chat", False)
        if self._session_id is not None and (metrics is not None or not openvino):
            self._show_turn_metrics(metrics)
        elif self._session_id is not None and getattr(self._service, "openvino_metrics_supported", False):
            self._turn_metrics.setText("Métricas OpenVINO GenAI: No disponible")
            self._turn_metrics.show()
        self._history.add_message(f"Asistente ({turn_count})", assistant_text, "assistant")
        if getattr(self._service, "last_finish_reason", None) == "length":
            self._set_status("Respuesta recibida. Se alcanzó el máximo de tokens de salida.")
        else:
            self._set_status(f"Respuesta recibida ({turn_count} turno(s)).")

    def _on_failed(self, message: str) -> None:
        self._clear_provisional()
        self._turn_metrics.hide()
        if self._pending_restore is not None:
            self._pending_restore = None
            self.history_panel.set_resume_progress(False, message)
        if self._awaiting_turn:
            # The accepted turn did not complete: record the failure in the
            # conversation without touching earlier messages.
            self._awaiting_turn = False
            self._history.add_message("Error", message, "notice")
            self._recover_prompt()
        self._set_status(message, "error")
        self._update_controls()

    def _recover_prompt(self) -> None:
        if self._last_prompt is not None:
            if not self._prompt.toPlainText().strip():
                self._prompt.setPlainText(self._last_prompt)
            self._draft_pending = True
        self._last_prompt = None

    def _on_open_session_refused(self, message: str) -> None:
        self._set_status(message, "error")
        self._update_controls()

    def _on_busy_changed(self, busy: bool) -> None:
        self._update_controls(busy=busy)
        if not busy and self._status.text() == _CLOSING_TEXT:
            self._set_artifact_status()

    # -- internals ----------------------------------------------------------

    def _set_artifact_status(self) -> None:
        artifact = self._artifact
        if artifact is None:
            self._set_status(_NO_ARTIFACT_TEXT)
        else:
            self._set_status(
                f"Artefacto para el chat: {artifact.filename} ({artifact.model_id})"
            )

    def _effective_context(self) -> int | None:
        limits = getattr(self._service, "generation_limits", None)
        return limits.context_tokens if limits is not None else None

    def _update_context_controls(self, busy: bool, has_session: bool, observed_open: bool) -> None:
        artifact = self._artifact if observed_open and self._chat_supported else None
        device = self._device_combo.currentData() or "CPU"
        capability = artifact.chat_context if artifact is not None else None
        offer = artifact.gguf_chat if artifact is not None else None
        choice = (artifact.content_id if artifact is not None else None, device, capability, offer)
        if choice != self._context_choice and not has_session:
            self._context_choice = choice
            preferred = None
            if self._prefer_large_gguf_chat and capability is not None:
                policy = capability.flexible.get(device)
                target = PILOT_CONTEXT if self._streaming_profile else 8192
                allowed = policy.allows(target) if policy is not None else target in capability.profiles.get(device, ())
                if allowed:
                    preferred = target
            if offer is not None:
                preferred = offer.default_context_tokens
            self._has_context_choices = (
                self._context_combo.set_requested_default(offer.default_context_tokens)
                if offer is not None and capability is None else
                self._context_combo.set_choices(
                    capability, device, preferred,
                    announced_default=offer.default_context_tokens if offer is not None else None,
                )
            )
            saved = self._gguf_preference("context")
            if saved is not None and self._context_combo.accepts(saved):
                with QSignalBlocker(self._context_combo):
                    if self._context_combo.isEditable():
                        self._context_combo.setEditText(str(saved))
                    else:
                        self._context_combo.setCurrentIndex(self._context_combo.findData(saved))
            self._update_presession_budget()
        effective = self._effective_context() if has_session else None
        selectable = artifact is not None and self._has_context_choices and not has_session
        self._context_label.setVisible(artifact is not None or (has_session and getattr(self._service, "has_observed_chat", False)))
        self._context_combo.setVisible(selectable)
        self._context_combo.setEnabled(selectable and not busy and not self._streaming_profile)
        text = ""
        if effective is not None:
            text = f"{effective} tokens (contexto efectivo)"
        elif selectable:
            text = self._context_combo.context_hint()
        elif artifact is not None and not selectable:
            text = "Predeterminado de Core (1024 tokens; pendiente de confirmación)"
        elif has_session and getattr(self._service, "has_observed_chat", False):
            text = "Contexto efectivo desconocido"
        if self._artifact is not None and _artifact_backend(self._artifact) == "openvino":
            text = "Core no ofrece un selector de contexto para OpenVINO."
        self._context_status.setText(text)
        self._context_status.setVisible(bool(text))

    def _ensure_stop_visible(self):
        if self._stop_button.isVisible() and self._stop_button.isEnabled():
            self._workspace_scroll.ensureWidgetVisible(self._stop_button)

    def _update_controls(self, busy: Optional[bool] = None) -> None:
        """Refresh the enabled state of the chat controls."""
        if busy is None:
            busy = self._service.is_busy
        has_session = self._session_id is not None
        compatible = (
            self._chat_supported and self._artifact is not None
            and _is_chat_compatible(self._artifact)
        )
        is_openvino = self._artifact is not None and _artifact_backend(self._artifact) == "openvino"
        openvino_devices = self._artifact.openvino_chat_devices if is_openvino and compatible else ()
        offer = self._artifact.gguf_chat if self._artifact is not None else None
        vulkan = self._artifact.observed_vulkan_device if self._can_run_gguf() and self._chat_supported else None
        choices = [] if self._streaming_profile or offer is not None else [("CPU", "CPU")]
        if is_openvino:
            choices = [
                ("GPU OpenVINO (experimental)" if device == "GPU" else device, device)
                for device in openvino_devices
            ]
        elif vulkan is not None:
            choices.append((f"{vulkan.name} / {vulkan.identifier}", vulkan.identifier))
        existing = [(self._device_combo.itemText(i), self._device_combo.itemData(i))
                    for i in range(self._device_combo.count())]
        if existing != choices:
            selected_device = self._device_combo.currentData()
            had_openvino_offer = is_openvino and not self._device_combo.isHidden()
            with QSignalBlocker(self._device_combo):
                self._device_combo.clear()
                for label, identifier in choices:
                    self._device_combo.addItem(label, identifier)
                previous_index = self._device_combo.findData(selected_device)
                if previous_index >= 0 or had_openvino_offer:
                    self._device_combo.setCurrentIndex(previous_index)
                elif choices:
                    self._device_combo.setCurrentIndex(0)
        vulkan_selected = vulkan is not None and self._device_combo.currentData() == vulkan.identifier
        self._device_label.setVisible(bool(openvino_devices) or vulkan is not None)
        self._device_combo.setVisible(bool(openvino_devices) or vulkan is not None)
        self._device_combo.setEnabled(not busy and not has_session)
        self._start_button.setEnabled(
            not busy and not has_session and compatible and not vulkan_selected
            and (not is_openvino or self._device_combo.currentData() in openvino_devices)
        )
        usable = getattr(self._service, "session_usable", True)
        controlled = has_session and getattr(self._service, "supports_cancel", False)
        cancelling = self._status_kind == "stopping" and busy
        can_stop = controlled and getattr(self._service, "can_cancel_turn", False)
        self._stop_button.setVisible(can_stop or cancelling)
        self._stop_button.setEnabled(can_stop)
        if can_stop and self._compact_columns:
            QTimer.singleShot(0, self._ensure_stop_visible)
        observed_open = self._can_run_gguf() and not has_session
        self._update_context_controls(busy, has_session, observed_open)
        token_controlled = controlled or (has_session and getattr(self._service, "has_openvino_chat", False))
        show_token_limit = token_controlled or (observed_open and self._chat_supported)
        self._update_token_range(has_session)
        valid_token_limit = self._token_input_valid()
        self._token_label.setVisible(show_token_limit)
        self._token_limit.setVisible(show_token_limit)
        self._token_limit.setEnabled(show_token_limit and not busy and (not has_session or usable))
        self._token_error.setVisible(show_token_limit and not valid_token_limit)
        self._send_button.setEnabled(
            not busy and has_session and usable and self._chat_supported and (not token_controlled or valid_token_limit)
        )
        self._send_button.setVisible(not (can_stop or cancelling))
        self._start_button.setVisible(
            not has_session and not self._streaming_profile
            and (is_openvino or not (offer is not None or self._general_gguf_profile))
        )
        self._close_button.setVisible(has_session)
        self._close_button.setEnabled(not busy and has_session)
        independent_run = observed_open and not vulkan_selected
        self._run_button.setVisible(independent_run)
        self._persistent_gguf_button.setVisible(observed_open)
        valid_context = not self._has_context_choices or self._context_combo.selected_context() is not None
        self._persistent_gguf_button.setEnabled(observed_open and not busy and valid_token_limit and valid_context)
        self._run_hint.setVisible(independent_run)
        self._run_button.setEnabled(independent_run and not busy)
        self._prompt.setEnabled(not busy and ((has_session and usable and self._chat_supported) or independent_run))
        if self.history_panel is not None:
            self.history_panel.set_session_open(has_session)
            self.history_panel.setEnabled(not busy)
        self._sync_model_selector()
